"""Stage 6 — live re-validation, confirm & export, Zero-Data-Retention purge.

* `apply_edits` + `revalidate`: human edits are coerced to the schema type,
  logged to `corrections`, and Stage 4 re-runs deterministically (no AI) —
  typically a few milliseconds.
* `confirm_run`: refuses while any `severity=error` rule fails; otherwise
  builds the JSON/CSV export, marks EXPORTED and — on zero-retention queues —
  purges immediately.
* `purge_run`: zero-overwrites + unlinks the original file, rendered pages and
  stored exports, clears document payloads from the database and writes an
  HMAC-SHA256 signed Deletion Receipt into `audit_logs`.
"""
from __future__ import annotations

import copy
import csv
import hashlib
import hmac
import io
import json
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import PurePath
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..config import get_settings
from ..models import Correction, DocumentRun, Queue
from ..storage import LocalStorageAdapter, StorageAdapter, export_key, run_prefix
from .normalize import coerce_value, value_to_text
from .router import blocking_messages, compute_status, validate_run
from .rules_engine import EvaluationResult, failed

EDITABLE_STATUSES = {"NEEDS_REVIEW", "APPROVED"}


class ExportError(ValueError):
    status_code = 400


class ConfirmBlocked(ExportError):
    def __init__(self, messages: list[str]) -> None:
        super().__init__("unresolved errors: " + "; ".join(messages))
        self.messages = messages


class InvalidState(ExportError):
    status_code = 409


# ---------------------------------------------------------------------------
# Live re-validation
# ---------------------------------------------------------------------------
def apply_edits(db: Session, run: DocumentRun, queue: Queue, edits: dict[str, Any]) -> list[str]:
    """Apply human edits. `edits` maps field -> {value, page?, bbox?} (FieldEdit dicts)."""
    schema = {f["name"]: f for f in queue.schema_json}
    unknown = [n for n in edits if n not in schema]
    if unknown:
        raise ExportError(f"unknown field(s): {', '.join(unknown)}")
    extracted = copy.deepcopy(run.extracted_json or {})
    now = datetime.now(timezone.utc).isoformat()
    changed: list[str] = []
    for name, edit in edits.items():
        spec = schema[name]
        new_value = coerce_value(edit.get("value"), spec.get("type", "string"))
        cur = extracted.get(name) or {"value": None, "original_value": None, "confidence": None,
                                      "evidence_quote": None, "page": None, "bbox": None, "source": "missing"}
        bbox = edit.get("bbox")
        same_value = value_to_text(new_value) == value_to_text(cur.get("value"))
        if same_value and not bbox:
            continue
        cur.update({"value": new_value, "source": "human", "confidence": 1.0, "edited_at": now})
        if bbox and len(bbox) == 4 and all(isinstance(x, (int, float)) for x in bbox):
            cur["bbox"] = [round(max(0.0, min(1.0, float(x))), 5) for x in bbox]
            cur["page"] = edit.get("page") or cur.get("page")
        extracted[name] = cur
        changed.append(name)

        original_text = value_to_text(cur.get("original_value"))
        new_text = value_to_text(new_value)
        existing = db.scalar(select(Correction).where(Correction.run_id == run.id, Correction.field_name == name))
        if original_text == new_text:
            if existing is not None:
                db.delete(existing)
        elif existing is None:
            db.add(Correction(id=uuid.uuid4(), run_id=run.id, queue_id=queue.id, field_name=name,
                              original_value=original_text, corrected_value=new_text))
        else:
            existing.corrected_value = new_text
    if changed:
        run.extracted_json = extracted
        write_audit(db, "FIELD_EDITED", run_id=run.id, queue_id=queue.id, details={"fields": changed})
    return changed


@dataclass
class RevalidateResult:
    evaluation: EvaluationResult
    projected_status: str
    blocking: list[str]
    latency_ms: float


def revalidate(db: Session, run: DocumentRun, queue: Queue, edits: dict[str, Any]) -> RevalidateResult:
    if run.status not in EDITABLE_STATUSES:
        raise InvalidState(f"run is {run.status}; only documents in review can be edited")
    started = time.perf_counter()
    apply_edits(db, run, queue, edits)
    evaluation = validate_run(db, run, queue)
    run.rule_results_json = evaluation.results
    run.lookup_matches_json = evaluation.lookups
    latency = (time.perf_counter() - started) * 1000
    return RevalidateResult(evaluation, compute_status(evaluation.results),
                            blocking_messages(evaluation.results), latency)


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------
def build_export(run: DocumentRun, queue: Queue, exported_at: datetime) -> dict[str, Any]:
    extracted = run.extracted_json or {}
    results = run.rule_results_json or []
    return {
        "run_id": str(run.id),
        "queue": {"id": str(queue.id), "name": queue.name},
        "document": {"filename": run.filename, "sha256": run.sha256_hash,
                     "pages": len(run.page_images_json or [])},
        "exported_at": exported_at.isoformat(),
        "fields": {f["name"]: (extracted.get(f["name"]) or {}).get("value") for f in queue.schema_json},
        "fields_detail": [
            {"name": f["name"], "label": f.get("label"), "section": f.get("section"), "type": f.get("type"),
             "value": (extracted.get(f["name"]) or {}).get("value"),
             "confidence": (extracted.get(f["name"]) or {}).get("confidence"),
             "source": (extracted.get(f["name"]) or {}).get("source"),
             "page": (extracted.get(f["name"]) or {}).get("page"),
             "bbox": (extracted.get(f["name"]) or {}).get("bbox")}
            for f in queue.schema_json
        ],
        "master_data": {
            rid: {"dataset": m.get("dataset_name"), "match_type": m.get("match_type"), "score": m.get("score"),
                  "matched_key": m.get("matched_key"), "row": m.get("row")}
            for rid, m in (run.lookup_matches_json or {}).items()
        },
        "validation": {
            "errors": sum(1 for r in failed(results) if r.get("severity") == "error"),
            "warnings": sum(1 for r in failed(results) if r.get("severity") == "warning"),
            "results": [{"rule_id": r.get("rule_id"), "passed": r.get("passed"), "skipped": r.get("skipped"),
                         "severity": r.get("severity"), "message": r.get("message")} for r in results],
        },
    }


def export_to_csv(export: dict[str, Any], queue: Queue) -> str:
    out = io.StringIO()
    names = [f["name"] for f in queue.schema_json]
    writer = csv.writer(out)
    writer.writerow(["run_id", "filename", "exported_at", *names])
    writer.writerow([export["run_id"], export["document"]["filename"], export["exported_at"],
                     *[value_to_text(export["fields"].get(n)) or "" for n in names]])
    return out.getvalue()


@dataclass
class ConfirmResult:
    export: dict[str, Any]
    export_csv: str
    receipt: dict[str, Any] | None


def confirm_run(db: Session, run: DocumentRun, queue: Queue, storage: StorageAdapter) -> ConfirmResult:
    if run.status not in EDITABLE_STATUSES:
        raise InvalidState(f"run is {run.status}; only documents in review or approved can be confirmed")
    evaluation = validate_run(db, run, queue)
    run.rule_results_json = evaluation.results
    run.lookup_matches_json = evaluation.lookups
    blockers = blocking_messages(evaluation.results)
    if blockers:
        db.commit()
        raise ConfirmBlocked(blockers)

    now = datetime.now(timezone.utc)
    run.confirmed_at = now
    edited = sum(1 for f in (run.extracted_json or {}).values() if (f or {}).get("source") == "human")
    write_audit(db, "CONFIRMED", run_id=run.id, queue_id=queue.id, details={
        "previous_status": run.status, "edited_fields": edited,
        "warnings": sum(1 for r in failed(evaluation.results) if r.get("severity") == "warning")})

    export = build_export(run, queue, now)
    export_csv_text = export_to_csv(export, queue)
    stored = not queue.zero_retention_mode
    if stored:
        storage.save(export_key(run.id, "json"), json.dumps(export, ensure_ascii=False, indent=2).encode("utf-8"))
        storage.save(export_key(run.id, "csv"), export_csv_text.encode("utf-8"))
    run.status = "EXPORTED"
    run.status_detail = "Confirmed and exported"
    write_audit(db, "EXPORTED", run_id=run.id, queue_id=queue.id,
                details={"formats": ["json", "csv"], "stored": stored, "zero_retention": queue.zero_retention_mode})
    receipt = None
    if queue.zero_retention_mode:
        receipt = purge_run(db, run, queue, storage, reason="zero_retention_on_confirm")
    db.commit()
    return ConfirmResult(export=export, export_csv=export_csv_text, receipt=receipt)


# ---------------------------------------------------------------------------
# Purge & Deletion Receipts
# ---------------------------------------------------------------------------
def _canonical(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")


def sign_receipt(payload: dict[str, Any], key: str | None = None) -> str:
    key = key or get_settings().receipt_signing_key
    return hmac.new(key.encode("utf-8"), _canonical(payload), hashlib.sha256).hexdigest()


def verify_receipt(receipt: dict[str, Any], key: str | None = None) -> bool:
    signature = (receipt.get("signature") or {}).get("value")
    if not signature:
        return False
    payload = {k: v for k, v in receipt.items() if k != "signature"}
    return hmac.compare_digest(sign_receipt(payload, key), signature)


def purge_run(db: Session, run: DocumentRun, queue: Queue, storage: StorageAdapter, *, reason: str) -> dict[str, Any]:
    if run.status == "PURGED":
        raise InvalidState("run already purged")
    deleted = storage.hard_delete_prefix(run_prefix(run.id))
    for fmt in ("json", "csv"):
        d = storage.hard_delete(export_key(run.id, fmt))
        if d is not None:
            deleted.append(d)
    if isinstance(storage, LocalStorageAdapter):
        storage.wipe_prefix_dir(run_prefix(run.id))

    corrections_cleared = db.execute(
        update(Correction).where(Correction.run_id == run.id).values(original_value=None, corrected_value=None)
    ).rowcount or 0
    payload = {
        "receipt_version": 1,
        "receipt_id": str(uuid.uuid4()),
        "run_id": str(run.id),
        "queue_id": str(queue.id),
        "reason": reason,
        "purged_at": datetime.now(timezone.utc).isoformat(),
        "previous_status": run.status,
        "document_sha256": run.sha256_hash,
        "objects_deleted": [{"key": d.key, "size_bytes": d.size_bytes, "sha256": d.sha256} for d in deleted],
        "objects_count": len(deleted),
        "bytes_deleted": sum(d.size_bytes for d in deleted),
        "deletion_method": "zero-overwrite + fsync + unlink",
        "database_payloads_cleared": ["filename", "page_images_json", "ocr_words_json", "extracted_json.values",
                                      "extracted_json.evidence", "rule_results_json.messages",
                                      "lookup_matches_json", "corrections.values"],
        "corrections_cleared": corrections_cleared,
    }
    receipt = {**payload, "signature": {"alg": "HMAC-SHA256", "value": sign_receipt(payload)}}

    ext = PurePath(run.filename).suffix.lower()
    run.filename = f"purged-{run.sha256_hash[:10]}{ext}"
    run.storage_key = None
    run.page_images_json = []
    run.ocr_words_json = []
    run.extracted_json = {
        name: {"value": None, "confidence": (f or {}).get("confidence"), "source": (f or {}).get("source"),
               "purged": True}
        for name, f in (run.extracted_json or {}).items()
    }
    run.rule_results_json = [
        {k: r.get(k) for k in ("rule_id", "type", "field", "passed", "skipped", "severity", "automation_blocker")}
        for r in (run.rule_results_json or [])
    ]
    run.lookup_matches_json = {}
    run.status = "PURGED"
    run.status_detail = f"Purged ({reason})"
    write_audit(db, "PURGED", run_id=run.id, queue_id=queue.id, details=receipt)
    return receipt


def purge_expired(db: Session, storage: StorageAdapter, now: datetime | None = None) -> list[dict[str, Any]]:
    """TTL sweep.

    Finished documents (EXPORTED / REJECTED_PREFLIGHT) are purged on every queue
    once older than `auto_purge_ttl_hours`; on zero-retention queues *every*
    document past the TTL is purged regardless of status.  TTL 0 disables it.
    """
    now = now or datetime.now(timezone.utc)
    receipts = []
    for queue in db.scalars(select(Queue).where(Queue.auto_purge_ttl_hours > 0)).all():
        cutoff = now - timedelta(hours=queue.auto_purge_ttl_hours)
        stmt = select(DocumentRun).where(DocumentRun.queue_id == queue.id, DocumentRun.status != "PURGED",
                                         DocumentRun.status != "IMPORTING", DocumentRun.created_at < cutoff)
        if not queue.zero_retention_mode:
            stmt = stmt.where(DocumentRun.status.in_(("EXPORTED", "REJECTED_PREFLIGHT")))
        for run in db.scalars(stmt).all():
            receipts.append(purge_run(db, run, queue, storage, reason="ttl_expired"))
            db.commit()
    _purge_stale_upload_stashes(storage, now)
    return receipts


def _purge_stale_upload_stashes(storage: StorageAdapter, now: datetime, max_age: timedelta = timedelta(hours=1)) -> None:
    for key in storage.list_prefix("uploads"):
        try:
            mtime = datetime.fromtimestamp(storage.local_path(key).stat().st_mtime, tz=timezone.utc)
        except OSError:
            continue
        if now - mtime > max_age:
            storage.hard_delete(key)
