"""Shared helpers for API routers."""
from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import DocumentRun, Queue, ReferenceDataset
from ..pipeline.master_data import days_since, is_stale
from ..pipeline.router import blocking_messages
from ..pipeline.rules_engine import failed
from ..schemas import DatasetOut, QueueCounts, QueueOut, RunDetail, RunSummary
from ..storage import StorageAdapter, export_key

STATUS_TO_COUNT = {
    "IMPORTING": "importing", "NEEDS_REVIEW": "to_review", "APPROVED": "approved",
    "EXPORTED": "exported", "REJECTED_PREFLIGHT": "rejected", "PURGED": "purged",
}


def get_queue_or_404(db: Session, queue_id: uuid.UUID) -> Queue:
    queue = db.get(Queue, queue_id)
    if queue is None:
        raise HTTPException(status_code=404, detail="queue not found")
    return queue


def get_run_or_404(db: Session, run_id: uuid.UUID) -> DocumentRun:
    run = db.get(DocumentRun, run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="run not found")
    return run


def get_dataset_or_404(db: Session, dataset_id: uuid.UUID) -> ReferenceDataset:
    ds = db.get(ReferenceDataset, dataset_id)
    if ds is None:
        raise HTTPException(status_code=404, detail="dataset not found")
    return ds


def queue_counts(db: Session, queue_ids: list[uuid.UUID]) -> dict[uuid.UUID, QueueCounts]:
    out = {qid: QueueCounts() for qid in queue_ids}
    if not queue_ids:
        return out
    rows = db.execute(
        select(DocumentRun.queue_id, DocumentRun.status, func.count())
        .where(DocumentRun.queue_id.in_(queue_ids))
        .group_by(DocumentRun.queue_id, DocumentRun.status)
    ).all()
    for qid, status, n in rows:
        counts = out[qid]
        setattr(counts, STATUS_TO_COUNT[status], getattr(counts, STATUS_TO_COUNT[status]) + n)
        counts.total += n
    return out


def queue_out(queue: Queue, counts: QueueCounts | None = None) -> QueueOut:
    out = QueueOut.model_validate(queue)
    if counts is not None:
        out.counts = counts
    return out


def _counts(results: list[dict[str, Any]]) -> tuple[int, int]:
    f = failed(results)
    return (sum(1 for r in f if r.get("severity") == "error"),
            sum(1 for r in f if r.get("severity") == "warning"))


def run_summary(run: DocumentRun, queue: Queue, storage: StorageAdapter, preview_n: int = 4) -> RunSummary:
    errors, warnings = _counts(run.rule_results_json or [])
    extracted = run.extracted_json or {}
    preview = {}
    for f in queue.schema_json[:preview_n]:
        cell = extracted.get(f["name"]) or {}
        preview[f["name"]] = cell.get("value")
    return RunSummary(
        id=run.id, queue_id=run.queue_id, filename=run.filename, status=run.status,
        status_detail=run.status_detail, created_at=run.created_at, updated_at=run.updated_at,
        preview=preview, error_count=errors, warning_count=warnings,
        duplicate=bool((run.preflight_json or {}).get("duplicate_of")),
        page_count=len(run.page_images_json or []) or int((run.preflight_json or {}).get("page_count") or 0),
        has_export=run.status == "EXPORTED" and storage.exists(export_key(run.id, "json")),
    )


def run_detail(run: DocumentRun, queue: Queue, counts: QueueCounts | None = None) -> RunDetail:
    results = run.rule_results_json or []
    blockers = blocking_messages(results)
    editable = run.status in ("NEEDS_REVIEW", "APPROVED")
    pages = [{k: v for k, v in p.items() if k != "key"} for p in (run.page_images_json or [])]
    return RunDetail(
        id=run.id, queue_id=run.queue_id, filename=run.filename, content_type=run.content_type,
        status=run.status, status_detail=run.status_detail, sha256_hash=run.sha256_hash,
        preflight_json=run.preflight_json or {}, page_images_json=pages,
        extracted_json=run.extracted_json or {}, rule_results_json=results,
        lookup_matches_json=run.lookup_matches_json or {}, retry_count=run.retry_count,
        processing_ms=run.processing_ms, created_at=run.created_at, updated_at=run.updated_at,
        confirmed_at=run.confirmed_at, queue=queue_out(queue, counts),
        can_confirm=editable and not blockers, blocking_errors=blockers,
    )


def dataset_out(ds: ReferenceDataset) -> DatasetOut:
    out = DatasetOut.model_validate(ds)
    out.days_since_update = round(days_since(ds.updated_at), 2)
    out.stale = is_stale(ds)
    return out
