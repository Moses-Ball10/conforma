"""Document runs: detail, page images, word boxes, live re-validation, confirm/export, purge."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import AuditLog, Correction
from ..pipeline.export_purge import ConfirmBlocked, ExportError, confirm_run, purge_run, revalidate
from ..schemas import AuditLogOut, ConfirmOut, RevalidateOut, RevalidateRequest, RunDetail
from ..storage import export_key, get_storage
from ..worker import enqueue_run
from .common import get_queue_or_404, get_run_or_404, queue_counts, run_detail, run_summary

router = APIRouter(prefix="/api/runs", tags=["runs"])

NO_STORE = {"Cache-Control": "no-store, max-age=0", "Pragma": "no-cache"}


@router.get("/{run_id}", response_model=RunDetail)
def get_run(run_id: uuid.UUID, db: Session = Depends(get_db)) -> RunDetail:
    run = get_run_or_404(db, run_id)
    queue = get_queue_or_404(db, run.queue_id)
    return run_detail(run, queue, queue_counts(db, [queue.id])[queue.id])


@router.get("/{run_id}/pages/{page}/image")
def page_image(run_id: uuid.UUID, page: int, db: Session = Depends(get_db)) -> FileResponse:
    run = get_run_or_404(db, run_id)
    meta = next((p for p in (run.page_images_json or []) if p.get("page") == page), None)
    storage = get_storage()
    if meta is None or not storage.exists(meta["key"]):
        raise HTTPException(status_code=404, detail="page image not available")
    return FileResponse(storage.local_path(meta["key"]), media_type="image/png", headers=NO_STORE)


@router.get("/{run_id}/pages/{page}/words")
def page_words(run_id: uuid.UUID, page: int, db: Session = Depends(get_db)) -> dict:
    run = get_run_or_404(db, run_id)
    data = next((p for p in (run.ocr_words_json or []) if p.get("page") == page), None)
    if data is None:
        return {"page": page, "source": None, "words": []}
    return {"page": page, "source": data.get("source"), "words": data.get("words", [])}


@router.post("/{run_id}/revalidate", response_model=RevalidateOut)
def revalidate_run(run_id: uuid.UUID, body: RevalidateRequest, db: Session = Depends(get_db)) -> RevalidateOut:
    run = get_run_or_404(db, run_id)
    queue = get_queue_or_404(db, run.queue_id)
    try:
        result = revalidate(db, run, queue, {k: v.model_dump() for k, v in body.fields.items()})
    except ExportError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None
    db.commit()
    return RevalidateOut(
        extracted_json=run.extracted_json, rule_results_json=result.evaluation.results,
        lookup_matches_json=result.evaluation.lookups, can_confirm=not result.blocking,
        blocking_errors=result.blocking, projected_status=result.projected_status,
        latency_ms=round(result.latency_ms, 2),
    )


@router.post("/{run_id}/confirm", response_model=ConfirmOut)
def confirm(run_id: uuid.UUID, db: Session = Depends(get_db)) -> ConfirmOut:
    run = get_run_or_404(db, run_id)
    queue = get_queue_or_404(db, run.queue_id)
    storage = get_storage()
    try:
        result = confirm_run(db, run, queue, storage)
    except ConfirmBlocked as exc:
        raise HTTPException(status_code=400, detail={"message": "Unresolved errors block export",
                                                     "blocking_errors": exc.messages}) from None
    except ExportError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from None
    db.refresh(run)
    return ConfirmOut(run=run_summary(run, queue, storage), export=result.export, export_csv=result.export_csv,
                      purged=result.receipt is not None, deletion_receipt=result.receipt)


@router.get("/{run_id}/export")
def download_export(run_id: uuid.UUID, format: str = Query(default="json", pattern="^(json|csv)$"),
                    db: Session = Depends(get_db)) -> Response:
    run = get_run_or_404(db, run_id)
    storage = get_storage()
    key = export_key(run.id, format)
    if not storage.exists(key):
        raise HTTPException(status_code=404, detail="no stored export (not exported yet, or zero-retention/purged)")
    stem = run.filename.rsplit(".", 1)[0]
    media = "application/json" if format == "json" else "text/csv"
    return Response(content=storage.read(key), media_type=media, headers={
        **NO_STORE, "Content-Disposition": f'attachment; filename="{stem}.{format}"'})


@router.post("/{run_id}/reprocess", response_model=RunDetail)
def reprocess(run_id: uuid.UUID, db: Session = Depends(get_db)) -> RunDetail:
    run = get_run_or_404(db, run_id)
    queue = get_queue_or_404(db, run.queue_id)
    if run.status not in ("NEEDS_REVIEW", "APPROVED", "REJECTED_PREFLIGHT") or not run.storage_key:
        raise HTTPException(status_code=409, detail=f"cannot reprocess a {run.status} document")
    if not get_storage().exists(run.storage_key):
        raise HTTPException(status_code=409, detail="original file no longer stored")
    db.execute(delete(Correction).where(Correction.run_id == run.id))
    run.status, run.status_detail = "IMPORTING", "Re-queued for processing"
    run.retry_count = 0
    run.extracted_json, run.rule_results_json, run.lookup_matches_json = {}, [], {}
    run.preflight_json = {"duplicate_of": (run.preflight_json or {}).get("duplicate_of")}
    db.commit()
    enqueue_run(run.id)
    return run_detail(run, queue)


@router.post("/{run_id}/purge")
def purge(run_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    run = get_run_or_404(db, run_id)
    queue = get_queue_or_404(db, run.queue_id)
    if run.status in ("PURGED", "IMPORTING"):
        raise HTTPException(status_code=409, detail=f"cannot purge a {run.status} document")
    receipt = purge_run(db, run, queue, get_storage(), reason="manual")
    db.commit()
    return {"purged": True, "deletion_receipt": receipt}


@router.get("/{run_id}/audit", response_model=list[AuditLogOut])
def run_audit(run_id: uuid.UUID, db: Session = Depends(get_db)) -> list[AuditLog]:
    get_run_or_404(db, run_id)
    return list(db.scalars(select(AuditLog).where(AuditLog.run_id == run_id).order_by(AuditLog.created_at.asc())))
