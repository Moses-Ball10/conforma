"""Audit & Stats: straight-through rate, failing rules, field accuracy, audit log, receipt verification."""
from __future__ import annotations

import csv
import io
import json
import uuid
from collections import Counter

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import AuditLog, Correction, DocumentRun
from ..pipeline.export_purge import verify_receipt
from ..pipeline.normalize import parse_number
from ..schemas import AuditLogOut, StatsOut
from .common import get_queue_or_404

router = APIRouter(prefix="/api", tags=["stats"])

# Checks whose failure means an invoice's TVA should not be deducted in the G50 return
# until it is fixed: unidentifiable supplier (NIF / NIS / RC / not an active vendor) or wrong TVA.
TVA_RISK_RULES = {"nif_required", "nif_format", "nis_format", "rc_required", "ht_plus_tva_equals_ttc",
                  "tva_rate_valid", "vendor_active"}


@router.get("/queues/{queue_id}/stats", response_model=StatsOut)
def queue_stats(queue_id: uuid.UUID, db: Session = Depends(get_db)) -> StatsOut:
    queue = get_queue_or_404(db, queue_id)
    totals = dict(db.execute(select(DocumentRun.status, func.count()).where(DocumentRun.queue_id == queue.id)
                             .group_by(DocumentRun.status)).all())

    # Latest extraction outcome per run (EXTRACTED / EXTRACTION_FAILED audit entries).
    extraction_logs = db.execute(
        select(AuditLog.run_id, AuditLog.action, AuditLog.details_json, AuditLog.created_at)
        .where(AuditLog.queue_id == queue.id, AuditLog.action.in_(("EXTRACTED", "EXTRACTION_FAILED")))
        .order_by(AuditLog.created_at.asc())
    ).all()
    outcome: dict[uuid.UUID, str] = {}
    failed_at_intake: dict[uuid.UUID, set[str]] = {}
    for run_id, action, details, _ in extraction_logs:
        if run_id is not None:
            outcome[run_id] = (details or {}).get("status") if action == "EXTRACTED" else "FAILED"
            failed_at_intake[run_id] = set((details or {}).get("failed_rules") or [])
    corrected_runs = set(db.scalars(select(Correction.run_id).where(Correction.queue_id == queue.id).distinct()).all())
    processed = len(outcome)
    stp = sum(1 for rid, status in outcome.items() if status == "APPROVED" and rid not in corrected_runs)
    avg_ms = db.scalar(select(func.avg(DocumentRun.processing_ms)).where(
        DocumentRun.queue_id == queue.id, DocumentRun.processing_ms.is_not(None)))

    # Top failing rules across the most recent 2,000 runs.
    failures: Counter[str] = Counter()
    meta: dict[str, dict] = {}
    rule_desc = {r["id"]: r.get("description") or r.get("message") for r in queue.rules_json}
    for results in db.scalars(select(DocumentRun.rule_results_json).where(DocumentRun.queue_id == queue.id)
                              .order_by(DocumentRun.created_at.desc()).limit(2000)).all():
        for r in results or []:
            if r.get("passed") or r.get("skipped"):
                continue
            rid = r.get("rule_id")
            key = "confidence:*" if str(rid).startswith("confidence:") else rid
            failures[key] += 1
            meta.setdefault(key, {"severity": r.get("severity"), "type": r.get("type"),
                                  "description": "Field below confidence threshold" if key == "confidence:*"
                                  else rule_desc.get(rid) or r.get("description") or rid})
    top = [{"rule_id": rid, "count": n, **meta[rid]} for rid, n in failures.most_common(10)]

    # Field accuracy among human-confirmed documents.
    confirmed_ids = set(db.scalars(select(DocumentRun.id).where(DocumentRun.queue_id == queue.id,
                                                                 DocumentRun.confirmed_at.is_not(None))).all())
    per_field = Counter(
        name for name, run_id in db.execute(
            select(Correction.field_name, Correction.run_id).where(Correction.queue_id == queue.id)).all()
        if run_id in confirmed_ids
    )
    n_confirmed = len(confirmed_ids)
    accuracy = [
        {"field": f["name"], "label": f.get("label"), "confirmed_documents": n_confirmed,
         "corrections": per_field.get(f["name"], 0),
         "accuracy": round(1 - per_field.get(f["name"], 0) / n_confirmed, 4) if n_confirmed else None}
        for f in queue.schema_json
    ]
    # G50 headline: TVA on invoices that arrived with a supplier-identity or TVA problem.
    tva = {"checked": 0.0, "at_risk": 0.0, "documents": 0, "at_risk_documents": 0}
    has_tva_field = any(f["name"] == "amount_tva" for f in queue.schema_json)
    if has_tva_field:
        for run_id, extracted in db.execute(select(DocumentRun.id, DocumentRun.extracted_json)
                                            .where(DocumentRun.queue_id == queue.id)).all():
            amount = parse_number(((extracted or {}).get("amount_tva") or {}).get("value"))
            if run_id not in outcome or amount is None:
                continue
            tva["checked"] += amount
            tva["documents"] += 1
            if failed_at_intake.get(run_id, set()) & TVA_RISK_RULES:
                tva["at_risk"] += amount
                tva["at_risk_documents"] += 1

    return StatsOut(
        queue_id=queue.id, totals={k: int(v) for k, v in totals.items()}, processed=processed,
        straight_through=stp, straight_through_rate=round(stp / processed, 4) if processed else 0.0,
        avg_processing_ms=float(avg_ms) if avg_ms is not None else None, top_failing_rules=top,
        field_accuracy=accuracy, corrections_total=sum(per_field.values()),
        tva_checked_da=round(tva["checked"], 2) if has_tva_field else None,
        tva_at_risk_da=round(tva["at_risk"], 2) if has_tva_field else None,
        tva_documents=tva["documents"], tva_at_risk_documents=tva["at_risk_documents"],
    )


def _audit_query(queue_id: uuid.UUID, action: str | None):
    stmt = select(AuditLog).where(AuditLog.queue_id == queue_id)
    if action:
        stmt = stmt.where(AuditLog.action.in_(action.split(",")))
    return stmt.order_by(AuditLog.created_at.desc())


@router.get("/queues/{queue_id}/audit", response_model=list[AuditLogOut])
def audit_logs(queue_id: uuid.UUID, action: str | None = None, limit: int = Query(default=200, ge=1, le=2000),
               offset: int = Query(default=0, ge=0), db: Session = Depends(get_db)) -> list[AuditLog]:
    get_queue_or_404(db, queue_id)
    return list(db.scalars(_audit_query(queue_id, action).offset(offset).limit(limit)))


@router.get("/queues/{queue_id}/audit.csv")
def audit_csv(queue_id: uuid.UUID, action: str | None = None, db: Session = Depends(get_db)) -> Response:
    get_queue_or_404(db, queue_id)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["id", "created_at", "action", "run_id", "details_json"])
    for log in db.scalars(_audit_query(queue_id, action).limit(50000)):
        writer.writerow([log.id, log.created_at.isoformat(), log.action, log.run_id or "",
                         json.dumps(log.details_json, ensure_ascii=False, sort_keys=True)])
    return Response(content=out.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="audit_{queue_id}.csv"'})


@router.post("/audit/{log_id}/verify")
def verify(log_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    log = db.get(AuditLog, log_id)
    if log is None:
        raise HTTPException(status_code=404, detail="audit entry not found")
    if log.action != "PURGED":
        raise HTTPException(status_code=400, detail="only deletion receipts (PURGED) carry signatures")
    return {"log_id": str(log.id), "valid": verify_receipt(log.details_json),
            "receipt_id": log.details_json.get("receipt_id")}
