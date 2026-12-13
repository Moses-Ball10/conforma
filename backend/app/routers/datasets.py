"""Master Data Hub: CSV/XLSX preview -> key mapping -> replace/upsert, browse, live test query."""
from __future__ import annotations

import json
import secrets
import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import ReferenceDataset, ReferenceRow
from ..pipeline.master_data import (
    MasterDataError,
    ParsedTable,
    commit_dataset,
    get_first_row,
    is_stale,
    lookup,
    parse_tabular,
    suggest_key_column,
)
from ..pipeline.normalize import normalize_key
from ..schemas import (
    DatasetCommitOut,
    DatasetCommitRequest,
    DatasetOut,
    DatasetPreviewOut,
    LookupCandidate,
    LookupTestOut,
)
from ..storage import get_storage, upload_stash_key
from .common import dataset_out, get_dataset_or_404, get_queue_or_404

router = APIRouter(prefix="/api", tags=["master-data"])

MAX_TABLE_BYTES = 60 * 1024 * 1024


@router.get("/queues/{queue_id}/datasets", response_model=list[DatasetOut])
def list_datasets(queue_id: uuid.UUID, db: Session = Depends(get_db)) -> list[DatasetOut]:
    get_queue_or_404(db, queue_id)
    rows = db.scalars(select(ReferenceDataset).where(ReferenceDataset.queue_id == queue_id)
                      .order_by(ReferenceDataset.name)).all()
    return [dataset_out(d) for d in rows]


@router.post("/queues/{queue_id}/datasets/preview", response_model=DatasetPreviewOut)
def preview_dataset(queue_id: uuid.UUID, file: UploadFile = File(...), db: Session = Depends(get_db)) -> DatasetPreviewOut:
    get_queue_or_404(db, queue_id)
    data = file.file.read(MAX_TABLE_BYTES + 1)
    if len(data) > MAX_TABLE_BYTES:
        raise HTTPException(status_code=413, detail="file too large (max 60 MB)")
    name = file.filename or "data.csv"
    try:
        table = parse_tabular(name, data)
    except MasterDataError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if table.row_count == 0:
        raise HTTPException(status_code=400, detail="file contains no data rows")
    token = secrets.token_hex(16)
    stash = {"queue_id": str(queue_id), "filename": name, "columns": table.columns, "rows": table.rows}
    get_storage().save(upload_stash_key(token), json.dumps(stash, ensure_ascii=False).encode("utf-8"))
    return DatasetPreviewOut(upload_token=token, filename=name, columns=table.columns,
                             preview_rows=table.rows[:5], row_count=table.row_count,
                             suggested_key=suggest_key_column(table))


@router.post("/queues/{queue_id}/datasets/commit", response_model=DatasetCommitOut)
def commit(queue_id: uuid.UUID, body: DatasetCommitRequest, db: Session = Depends(get_db)) -> DatasetCommitOut:
    get_queue_or_404(db, queue_id)
    storage = get_storage()
    key = upload_stash_key(body.upload_token)
    if not storage.exists(key):
        raise HTTPException(status_code=404, detail="upload expired; please upload the file again")
    stash = json.loads(storage.read(key))
    if stash.get("queue_id") != str(queue_id):
        raise HTTPException(status_code=400, detail="upload belongs to another queue")
    table = ParsedTable(filename=stash["filename"], columns=stash["columns"], rows=stash["rows"])
    try:
        stats = commit_dataset(db, queue_id=queue_id, table=table, name=body.name,
                               key_column=body.primary_key_column, mode=body.mode, dataset_id=body.dataset_id)
    except MasterDataError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from None
    db.commit()
    storage.hard_delete(key)
    db.refresh(stats.dataset)
    return DatasetCommitOut(dataset=dataset_out(stats.dataset), inserted=stats.inserted, updated=stats.updated,
                            deleted=stats.deleted, skipped_empty_keys=stats.skipped_empty_keys,
                            duplicate_keys_collapsed=stats.duplicate_keys_collapsed)


@router.get("/datasets/{dataset_id}/rows")
def dataset_rows(dataset_id: uuid.UUID, limit: int = Query(default=50, ge=1, le=500),
                 offset: int = Query(default=0, ge=0), q: str | None = None, db: Session = Depends(get_db)) -> dict:
    ds = get_dataset_or_404(db, dataset_id)
    stmt = select(ReferenceRow).where(ReferenceRow.dataset_id == ds.id)
    count_stmt = select(func.count()).select_from(ReferenceRow).where(ReferenceRow.dataset_id == ds.id)
    if q:
        norm = normalize_key(q)
        cond = or_(ReferenceRow.lookup_key_norm.contains(norm), ReferenceRow.row_data.cast(
            ReferenceRow.lookup_key_raw.type).ilike(f"%{q}%"))
        stmt, count_stmt = stmt.where(cond), count_stmt.where(cond)
    rows = db.scalars(stmt.order_by(ReferenceRow.lookup_key_norm).offset(offset).limit(limit)).all()
    return {"total": db.scalar(count_stmt) or 0, "rows": [{"key": r.lookup_key_raw, **r.row_data} for r in rows]}


@router.get("/datasets/{dataset_id}/first-row")
def dataset_first_row(dataset_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    ds = get_dataset_or_404(db, dataset_id)
    first = get_first_row(db, ds)
    return {
        "dataset_id": str(ds.id),
        "dataset_name": ds.name,
        "row_count": ds.row_count,
        "columns": ds.columns_json,
        "key": first[0] if first else None,
        "row": first[1] if first else None,
    }


@router.get("/datasets/{dataset_id}/test", response_model=LookupTestOut)
def test_lookup(dataset_id: uuid.UUID, q: str = Query(min_length=1, max_length=200),
                threshold: float = Query(default=85.0, ge=50, le=100), db: Session = Depends(get_db)) -> LookupTestOut:
    ds = get_dataset_or_404(db, dataset_id)
    outcome = lookup(db, ds, q, threshold)
    db.rollback()  # discard SET LOCAL
    return LookupTestOut(
        query=outcome.query, normalized=outcome.normalized, match_type=outcome.match_type,
        best=LookupCandidate(**outcome.best.as_dict()) if outcome.best else None,
        candidates=[LookupCandidate(**c.as_dict()) for c in outcome.candidates[:5]],
        latency_ms=round(outcome.latency_ms, 2), stale=is_stale(ds),
    )


@router.delete("/datasets/{dataset_id}", status_code=204)
def delete_dataset(dataset_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    ds = get_dataset_or_404(db, dataset_id)
    db.delete(ds)
    db.commit()
