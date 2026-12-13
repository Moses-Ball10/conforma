"""Queue configuration, rule packs, formula compiler, uploads and inbox listing."""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..models import DocumentRun, Queue
from ..pipeline.intake import IntakeError, intake_file
from ..pipeline.rules_engine import RuleConfigError, compile_expression, prepare_rules
from ..presets import get_preset, list_presets, merge_preset
from ..schemas import (
    ApplyPresetRequest,
    CompileExpressionRequest,
    NextReviewOut,
    PresetOut,
    QueueCreate,
    QueueOut,
    QueueUpdate,
    RunSummary,
    UploadResult,
    validate_schema_fields,
)
from ..storage import get_storage, run_prefix
from ..worker import enqueue_run
from .common import get_queue_or_404, queue_counts, queue_out, run_summary

router = APIRouter(prefix="/api", tags=["queues"])


@router.get("/presets", response_model=list[PresetOut])
def presets() -> list[dict]:
    return list_presets()


@router.get("/queues", response_model=list[QueueOut])
def list_queues(db: Session = Depends(get_db)) -> list[QueueOut]:
    queues = db.scalars(select(Queue).order_by(Queue.created_at.asc())).all()
    counts = queue_counts(db, [q.id for q in queues])
    return [queue_out(q, counts[q.id]) for q in queues]


@router.post("/queues", response_model=QueueOut, status_code=201)
def create_queue(body: QueueCreate, db: Session = Depends(get_db)) -> QueueOut:
    queue = Queue(id=uuid.uuid4(), name=body.name.strip(), description=body.description or "",
                  schema_json=[], rules_json=[])
    if body.preset:
        try:
            preset = get_preset(body.preset)
        except KeyError:
            raise HTTPException(status_code=404, detail="unknown preset") from None
        rules, errors = prepare_rules(preset["rules"], preset["schema"])
        if errors:
            raise HTTPException(status_code=500, detail=errors)
        queue.schema_json, queue.rules_json = preset["schema"], rules
        if not body.description:
            queue.description = preset["description"]
    db.add(queue)
    db.commit()
    db.refresh(queue)
    return queue_out(queue, queue_counts(db, [queue.id])[queue.id])


@router.get("/queues/{queue_id}", response_model=QueueOut)
def get_queue(queue_id: uuid.UUID, db: Session = Depends(get_db)) -> QueueOut:
    queue = get_queue_or_404(db, queue_id)
    return queue_out(queue, queue_counts(db, [queue.id])[queue.id])


@router.put("/queues/{queue_id}", response_model=QueueOut)
def update_queue(queue_id: uuid.UUID, body: QueueUpdate, db: Session = Depends(get_db)) -> QueueOut:
    queue = get_queue_or_404(db, queue_id)
    schema = queue.schema_json
    if body.schema_json is not None:
        try:
            schema = [f.model_dump() for f in validate_schema_fields(body.schema_json)]
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=[str(exc)]) from None
    rules = body.rules_json if body.rules_json is not None else None
    raw_rules = [r.model_dump() for r in rules] if rules is not None else queue.rules_json
    if body.schema_json is not None or rules is not None:
        prepared, errors = prepare_rules(raw_rules, schema)
        if errors:
            raise HTTPException(status_code=422, detail=errors)
        queue.schema_json, queue.rules_json = schema, prepared
    for attr in ("name", "description", "min_confidence", "zero_retention_mode", "auto_purge_ttl_hours"):
        value = getattr(body, attr)
        if value is not None:
            setattr(queue, attr, value.strip() if isinstance(value, str) else value)
    db.commit()
    db.refresh(queue)
    return queue_out(queue, queue_counts(db, [queue.id])[queue.id])


@router.delete("/queues/{queue_id}", status_code=204)
def delete_queue(queue_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    queue = get_queue_or_404(db, queue_id)
    storage = get_storage()
    for run_id in db.scalars(select(DocumentRun.id).where(DocumentRun.queue_id == queue.id)).all():
        storage.hard_delete_prefix(run_prefix(run_id))
        for fmt in ("json", "csv"):
            storage.hard_delete(f"exports/{run_id}.{fmt}")
    db.delete(queue)
    db.commit()


@router.post("/queues/{queue_id}/apply-preset", response_model=QueueOut)
def apply_preset(queue_id: uuid.UUID, body: ApplyPresetRequest, db: Session = Depends(get_db)) -> QueueOut:
    queue = get_queue_or_404(db, queue_id)
    try:
        preset = get_preset(body.preset)
    except KeyError:
        raise HTTPException(status_code=404, detail="unknown preset") from None
    if body.mode == "replace":
        schema, rules = preset["schema"], preset["rules"]
    else:
        schema, rules = merge_preset(queue.schema_json, queue.rules_json, preset)
    prepared, errors = prepare_rules(rules, schema)
    if errors:
        raise HTTPException(status_code=422, detail=errors)
    queue.schema_json, queue.rules_json = schema, prepared
    db.commit()
    db.refresh(queue)
    return queue_out(queue, queue_counts(db, [queue.id])[queue.id])


# ---------------------------------------------------------------------------
# Formula authoring (deterministic, no AI)
# ---------------------------------------------------------------------------
@router.post("/queues/{queue_id}/compile-expression")
def compile_expr(queue_id: uuid.UUID, body: CompileExpressionRequest, db: Session = Depends(get_db)) -> dict:
    queue = get_queue_or_404(db, queue_id)
    try:
        logic = compile_expression(body.expression, {f["name"] for f in queue.schema_json})
    except RuleConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    return {"logic": logic}


# ---------------------------------------------------------------------------
# Inbox & uploads
# ---------------------------------------------------------------------------
@router.get("/queues/{queue_id}/runs", response_model=list[RunSummary])
def list_runs(queue_id: uuid.UUID, status: str | None = Query(default=None),
              limit: int = Query(default=200, ge=1, le=1000), db: Session = Depends(get_db)) -> list[RunSummary]:
    queue = get_queue_or_404(db, queue_id)
    stmt = select(DocumentRun).where(DocumentRun.queue_id == queue.id)
    if status:
        stmt = stmt.where(DocumentRun.status.in_(status.split(",")))
    runs = db.scalars(stmt.order_by(DocumentRun.created_at.desc()).limit(limit)).all()
    storage = get_storage()
    return [run_summary(r, queue, storage) for r in runs]


@router.post("/queues/{queue_id}/upload", response_model=list[UploadResult])
def upload(queue_id: uuid.UUID, files: list[UploadFile] = File(...),
           db: Session = Depends(get_db)) -> list[UploadResult]:
    queue = get_queue_or_404(db, queue_id)
    if not queue.schema_json:
        raise HTTPException(status_code=400, detail="configure the queue fields before uploading documents")
    storage = get_storage()
    max_bytes = get_settings().max_upload_bytes
    results: list[UploadResult] = []
    for f in files[:50]:
        data = f.file.read(max_bytes + 1)
        name = f.filename or "document"
        try:
            res = intake_file(db, queue, name, data, storage, enqueue=enqueue_run)
            results.append(UploadResult(run_id=res.run.id, filename=res.run.filename, status=res.run.status,
                                        duplicate_of=res.duplicate_of))
        except IntakeError as exc:
            db.rollback()
            results.append(UploadResult(run_id=None, filename=name, status=None, error=str(exc)))
    return results


@router.get("/queues/{queue_id}/next-review", response_model=NextReviewOut)
def next_review(queue_id: uuid.UUID, after: uuid.UUID | None = None, db: Session = Depends(get_db)) -> NextReviewOut:
    queue = get_queue_or_404(db, queue_id)
    ids = db.scalars(select(DocumentRun.id).where(DocumentRun.queue_id == queue.id,
                                                  DocumentRun.status == "NEEDS_REVIEW")
                     .order_by(DocumentRun.created_at.asc())).all()
    if not ids:
        return NextReviewOut(run_id=None, position=0, total=0)
    if after in ids:
        idx = ids.index(after)
        nxt = ids[idx + 1] if idx + 1 < len(ids) else (ids[0] if ids[0] != after else None)
    else:
        nxt = ids[0]
    return NextReviewOut(run_id=nxt, position=(ids.index(nxt) + 1) if nxt else 0, total=len(ids))
