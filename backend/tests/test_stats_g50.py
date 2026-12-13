"""Stats headline: TVA on invoices that arrived with a supplier-identity or TVA problem."""
from __future__ import annotations

import uuid

from app.audit import write_audit
from app.models import DocumentRun, Queue
from app.routers.stats import queue_stats


def _run(db, q, tva, failed_rules):
    run = DocumentRun(id=uuid.uuid4(), queue_id=q.id, filename="f.pdf", sha256_hash=uuid.uuid4().hex * 2,
                      status="APPROVED", extracted_json={"amount_tva": {"value": tva, "source": "ai"}})
    db.add(run)
    db.flush()
    write_audit(db, "EXTRACTED", run_id=run.id, queue_id=q.id,
                details={"status": "NEEDS_REVIEW" if failed_rules else "APPROVED", "failed_rules": failed_rules})


def test_tva_held_back_counts_only_identity_and_tva_failures(db):
    q = Queue(id=uuid.uuid4(), name="g50", description="", rules_json=[],
              schema_json=[{"name": "amount_tva", "label": "TVA", "type": "number"}])
    db.add(q)
    db.flush()
    _run(db, q, 19000.0, [])                                   # clean
    _run(db, q, 3800.5, ["nif_format"])                        # NIF wrong: TVA at risk
    _run(db, q, "1 900,00", ["ht_plus_tva_equals_ttc"])        # sum wrong: TVA at risk
    _run(db, q, 950.0, ["stamp_present", "po_required"])       # not a G50 problem
    db.flush()
    s = queue_stats(q.id, db)
    assert s.tva_documents == 4 and s.tva_at_risk_documents == 2
    assert s.tva_checked_da == 25650.5 and s.tva_at_risk_da == 5700.5


def test_no_headline_without_a_tva_field(db):
    q = Queue(id=uuid.uuid4(), name="dn", description="", rules_json=[],
              schema_json=[{"name": "total_quantity", "label": "Qty", "type": "number"}])
    db.add(q)
    db.flush()
    assert queue_stats(q.id, db).tva_at_risk_da is None
