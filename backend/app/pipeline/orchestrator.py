"""Runs Stages 2–5 for one document run (invoked by the Celery worker)."""
from __future__ import annotations

import logging
import time
import uuid
from typing import Any

from sqlalchemy.orm import Session

from ..audit import write_audit
from ..config import get_settings
from ..database import SessionLocal
from ..models import DocumentRun, Queue
from ..ollama_adapter import OllamaAdapter, OllamaError, OllamaUnavailableError, get_ollama
from ..storage import StorageAdapter, get_storage, page_key
from .extractor import BaseExtractor, LocalOllamaExtractor, finalize_field
from .preflight import PreflightError, run_preflight
from .router import compute_status, self_repair, validate_run
from .rules_engine import failed

log = logging.getLogger("conforma.pipeline")


def _status_detail(status: str, results: list[dict[str, Any]]) -> str:
    errs = sum(1 for r in failed(results) if r.get("severity") == "error")
    warns = sum(1 for r in failed(results) if r.get("severity") == "warning")
    if status == "APPROVED":
        return "Auto-approved: all checks passed"
    return f"{errs} error(s), {warns} warning(s) — needs review"


def default_extractor(adapter: OllamaAdapter) -> BaseExtractor:
    s = get_settings()
    return LocalOllamaExtractor(adapter, text_hint=s.extraction_text_hint, max_pages=s.ollama_max_pages)


def process_run(
    run_id: uuid.UUID,
    *,
    adapter: OllamaAdapter | None = None,
    extractor: BaseExtractor | None = None,
    storage: StorageAdapter | None = None,
    db: Session | None = None,
) -> str:
    """Process one run end-to-end. Raises OllamaUnavailableError so the caller may retry."""
    storage = storage or get_storage()
    own_session = db is None
    db = db or SessionLocal()
    try:
        run = db.get(DocumentRun, run_id)
        if run is None or run.status != "IMPORTING":
            return run.status if run else "MISSING"
        queue = db.get(Queue, run.queue_id)
        started = time.perf_counter()

        # ---- Stage 2: pre-flight ------------------------------------------------
        run.status_detail = "Pre-flight: rendering, blur & tamper checks"
        db.commit()
        data = storage.read(run.storage_key)
        try:
            pre = run_preflight(data, run.content_type, existing=run.preflight_json)
        except PreflightError as exc:
            run.status, run.status_detail = "REJECTED_PREFLIGHT", str(exc)
            run.preflight_json = {**(run.preflight_json or {}), "rejected": True, "reject_reason": str(exc)}
            write_audit(db, "PREFLIGHT_REJECTED", run_id=run.id, queue_id=queue.id, details={"reason": str(exc)})
            db.commit()
            return run.status

        pages_meta = []
        for p in pre.pages:
            key = storage.save(page_key(run.id, p.page), p.png)
            pages_meta.append({"page": p.page, "key": key, "width": p.width, "height": p.height,
                               "blur_score": pre.report["blur"]["scores"].get(p.page)})
        run.page_images_json = pages_meta
        run.preflight_json = pre.report
        if pre.rejected:
            run.status, run.status_detail = "REJECTED_PREFLIGHT", pre.report.get("reject_reason")
            run.processing_ms = int((time.perf_counter() - started) * 1000)
            write_audit(db, "PREFLIGHT_REJECTED", run_id=run.id, queue_id=queue.id, details={
                "reason": "blur", "min_score": pre.report["blur"]["min_score"],
                "threshold": pre.report["blur"]["threshold"]})
            db.commit()
            return run.status
        run.ocr_words_json = pre.words
        run.status_detail = "Extracting with local vision model"
        db.commit()

        # ---- Stage 3: extraction + grounding ------------------------------------------
        adapter = adapter or get_ollama()
        extractor = extractor or default_extractor(adapter)
        page_images = [p.png for p in pre.pages]
        extraction_error = None
        extract_started = time.perf_counter()
        try:
            raw = extractor.extract(queue.schema_json, page_images, pre.words)
        except OllamaUnavailableError:
            db.rollback()
            raise
        except OllamaError as exc:
            raw, extraction_error = {}, str(exc)
        extract_ms = int((time.perf_counter() - extract_started) * 1000)
        run.extracted_json = {
            f["name"]: finalize_field(raw.get(f["name"]), f, pre.words, len(pre.pages)) for f in queue.schema_json
        }
        if extraction_error:
            run.preflight_json = {**run.preflight_json,
                                  "extraction_error": f"AI extraction failed ({extraction_error}). "
                                                      "Fill the fields manually."}

        # ---- Stage 4: deterministic rules + master data (no AI) ------------------------------
        run.status_detail = "Validating"
        evaluation = validate_run(db, run, queue)

        # ---- Stage 5: bounded self-repair (one re-read) + routing -----------------------------
        if not extraction_error:
            evaluation = self_repair(db, run, queue, evaluation, extractor=extractor, page_images=page_images)
        run.rule_results_json = evaluation.results
        run.lookup_matches_json = evaluation.lookups
        run.status = compute_status(evaluation.results)
        run.status_detail = _status_detail(run.status, evaluation.results)
        run.processing_ms = int((time.perf_counter() - started) * 1000)
        fields = run.extracted_json.values()
        write_audit(db, "EXTRACTION_FAILED" if extraction_error else "EXTRACTED", run_id=run.id, queue_id=queue.id,
                    details={
                        "status": run.status,
                        "model": adapter.model,
                        "extract_ms": extract_ms,
                        "processing_ms": run.processing_ms,
                        "pages": len(pre.pages),
                        "text_source": (pre.report.get("text_layer") or {}).get("source"),
                        "fields_total": len(run.extracted_json),
                        "fields_found": sum(1 for f in fields if f.get("value") is not None),
                        "fields_grounded": sum(1 for f in fields if f.get("bbox")),
                        "repair_attempts": run.retry_count,
                        "failed_rules": [r["rule_id"] for r in failed(evaluation.results)],
                        "error": extraction_error,
                    })
        db.commit()
        return run.status
    except Exception:
        db.rollback()
        raise
    finally:
        if own_session:
            db.close()


def mark_extraction_failed(run_id: uuid.UUID, reason: str) -> None:
    """Final fallback after retries: route to manual review instead of hanging in IMPORTING."""
    db = SessionLocal()
    try:
        run = db.get(DocumentRun, run_id)
        if run is None or run.status != "IMPORTING":
            return
        queue = db.get(Queue, run.queue_id)
        run.extracted_json = {
            f["name"]: {"value": None, "confidence": None, "model_confidence": None, "evidence_quote": None,
                        "page": None, "bbox": None, "source": "missing", "original_value": None}
            for f in queue.schema_json
        }
        run.preflight_json = {**(run.preflight_json or {}),
                              "extraction_error": f"AI extraction unavailable ({reason}). Fill the fields manually."}
        evaluation = validate_run(db, run, queue)
        run.rule_results_json = evaluation.results
        run.lookup_matches_json = evaluation.lookups
        run.status = "NEEDS_REVIEW" if run.page_images_json else "REJECTED_PREFLIGHT"
        run.status_detail = "AI extraction unavailable — manual entry required"
        write_audit(db, "EXTRACTION_FAILED", run_id=run.id, queue_id=queue.id, details={"error": reason})
        db.commit()
    finally:
        db.close()
