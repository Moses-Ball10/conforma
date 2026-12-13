"""Live re-validation, confirm/export locking, ZDR purge and signed deletion receipts."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.models import AuditLog, Correction, DocumentRun, Queue
from app.pipeline.export_purge import (
    ConfirmBlocked,
    confirm_run,
    purge_expired,
    revalidate,
    sign_receipt,
    verify_receipt,
)
from app.pipeline.rules_engine import prepare_rules
from app.storage import export_key, original_key, page_key

SCHEMA = [
    {"name": "supplier_nif", "label": "NIF", "section": "Vendor & Compliance", "type": "string"},
    {"name": "amount_ht", "label": "HT", "section": "Amounts & Tax", "type": "number"},
    {"name": "amount_tva", "label": "TVA", "section": "Amounts & Tax", "type": "number"},
    {"name": "amount_ttc", "label": "TTC", "section": "Amounts & Tax", "type": "number"},
]
RULES = [
    {"id": "nif_format", "type": "regex", "field": "supplier_nif", "severity": "error", "automation_blocker": True,
     "message": "NIF must be 15 digits", "params": {"pattern": r"^\d{15}$"}},
    {"id": "math", "type": "formula", "severity": "error", "automation_blocker": True,
     "message": "HT + TVA != TTC", "params": {"expression": "abs(amount_ht + amount_tva - amount_ttc) <= 1.0"}},
]


def _field(value, conf=0.95):
    return {"value": value, "confidence": conf, "model_confidence": conf, "evidence_quote": str(value),
            "page": 1, "bbox": [0.1, 0.1, 0.2, 0.12], "source": "ai", "original_value": value}


def _setup(db, storage, *, zdr: bool, ttc: float = 1190.0, nif: str = "000216012345678",
           status: str = "NEEDS_REVIEW", ttl: int = 24):
    rules, errors = prepare_rules(RULES, SCHEMA)
    assert not errors
    queue = Queue(id=uuid.uuid4(), name="ZDR" if zdr else "Std", description="", schema_json=SCHEMA,
                  rules_json=rules, zero_retention_mode=zdr, auto_purge_ttl_hours=ttl)
    db.add(queue)
    run_id = uuid.uuid4()
    storage.save(original_key(run_id, ".pdf"), b"%PDF-1.7 original bytes")
    storage.save(page_key(run_id, 1), b"\x89PNG fake page")
    run = DocumentRun(
        id=run_id, queue_id=queue.id, filename="facture_secret_client.pdf", content_type="application/pdf",
        file_size=24, storage_key=original_key(run_id, ".pdf"), sha256_hash="ab" * 32, status=status,
        preflight_json={"page_count": 1},
        page_images_json=[{"page": 1, "key": page_key(run_id, 1), "width": 1000, "height": 1400}],
        ocr_words_json=[{"page": 1, "source": "native", "words": [{"t": "1190,00", "b": [0, 0, 0.1, 0.1]}]}],
        extracted_json={"supplier_nif": _field(nif), "amount_ht": _field(1000.0),
                        "amount_tva": _field(190.0), "amount_ttc": _field(ttc)},
    )
    db.add(run)
    db.commit()
    return queue, run


def test_confirm_blocked_until_error_fixed_then_zdr_purge(db, storage):
    queue, run = _setup(db, storage, zdr=True, ttc=1250.0)

    with pytest.raises(ConfirmBlocked) as exc:
        confirm_run(db, run, queue, storage)
    assert "HT + TVA != TTC" in exc.value.messages

    result = revalidate(db, run, queue, {"amount_ttc": {"value": "1 190,00"}})
    db.commit()
    assert result.blocking == [] and result.latency_ms < 100
    assert run.extracted_json["amount_ttc"]["value"] == 1190.0
    assert run.extracted_json["amount_ttc"]["source"] == "human"
    corr = db.scalar(select(Correction).where(Correction.run_id == run.id))
    assert (corr.field_name, corr.original_value, corr.corrected_value) == ("amount_ttc", "1250", "1190")

    out = confirm_run(db, run, queue, storage)
    assert out.export["fields"]["amount_ttc"] == 1190.0
    assert "amount_ttc" in out.export_csv.splitlines()[0]

    db.refresh(run)
    assert run.status == "PURGED"
    assert storage.list_prefix(f"runs/{run.id}") == []
    assert not storage.exists(export_key(run.id, "json"))  # ZDR never stores exports
    assert run.page_images_json == [] and run.ocr_words_json == []
    assert run.extracted_json["amount_ttc"]["value"] is None
    assert "secret" not in run.filename
    assert all("message" not in r for r in run.rule_results_json)
    corr = db.scalar(select(Correction).where(Correction.run_id == run.id))
    assert corr.original_value is None and corr.corrected_value is None

    receipt = out.receipt
    assert receipt["objects_count"] == 2 and receipt["bytes_deleted"] > 0
    assert verify_receipt(receipt)
    tampered = {**receipt, "bytes_deleted": 0}
    assert not verify_receipt(tampered)
    logged = db.scalar(select(AuditLog).where(AuditLog.run_id == run.id, AuditLog.action == "PURGED"))
    assert logged is not None and verify_receipt(logged.details_json)
    actions = [a.action for a in db.scalars(select(AuditLog).where(AuditLog.run_id == run.id)
                                            .order_by(AuditLog.created_at))]
    assert actions == ["FIELD_EDITED", "CONFIRMED", "EXPORTED", "PURGED"]


def test_reverting_an_edit_removes_the_correction(db, storage):
    queue, run = _setup(db, storage, zdr=False)
    revalidate(db, run, queue, {"supplier_nif": {"value": "000216012345679"}})
    db.commit()
    assert db.scalar(select(Correction).where(Correction.run_id == run.id)) is not None
    revalidate(db, run, queue, {"supplier_nif": {"value": "000216012345678"}})
    db.commit()
    assert db.scalar(select(Correction).where(Correction.run_id == run.id)) is None


def test_standard_queue_keeps_export_files(db, storage):
    queue, run = _setup(db, storage, zdr=False)
    out = confirm_run(db, run, queue, storage)
    db.refresh(run)
    assert run.status == "EXPORTED" and out.receipt is None
    assert storage.exists(export_key(run.id, "json")) and storage.exists(export_key(run.id, "csv"))


def test_ttl_purge_rules(db, storage):
    queue, exported = _setup(db, storage, zdr=False, status="EXPORTED", ttl=1)
    _, review = _setup(db, storage, zdr=False, status="NEEDS_REVIEW", ttl=1)
    zdr_queue, zdr_review = _setup(db, storage, zdr=True, status="NEEDS_REVIEW", ttl=1)
    old = datetime.now(timezone.utc) - timedelta(hours=3)
    for r in (exported, review, zdr_review):
        r.created_at = old
    db.commit()
    receipts = purge_expired(db, storage)
    reasons = {r["run_id"]: r["reason"] for r in receipts}
    assert str(exported.id) in reasons and str(zdr_review.id) in reasons
    assert str(review.id) not in reasons  # unfinished work on a standard queue is kept
    assert set(reasons.values()) == {"ttl_expired"}


def test_receipt_signature_is_key_dependent():
    payload = {"run_id": "x", "bytes_deleted": 10}
    sig = sign_receipt(payload, "key-one-123456")
    assert verify_receipt({**payload, "signature": {"value": sig}}, "key-one-123456")
    assert not verify_receipt({**payload, "signature": {"value": sig}}, "key-two-123456")
