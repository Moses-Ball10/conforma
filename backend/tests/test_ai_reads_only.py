"""The AI only reads documents: validation, lookups and routing never call a model."""
from __future__ import annotations

import uuid

import pytest

import app.ollama_adapter as ollama_adapter
from app.models import DocumentRun, Queue
from app.pipeline.master_data import commit_dataset, parse_tabular
from app.pipeline.router import compute_status, validate_run
from app.pipeline.rules_engine import prepare_rules

SCHEMA = [{"name": "po_number", "label": "PO", "type": "string"},
          {"name": "has_signature", "label": "Signed", "type": "boolean"}]
RULES = [
    {"id": "po_known", "type": "csv_lookup", "field": "po_number", "severity": "warning", "automation_blocker": True,
     "params": {"dataset_name": "open_pos", "fuzzy_threshold": 85}},
]


@pytest.fixture
def no_model(monkeypatch):
    """Any attempt to reach a model during validation fails the test."""
    def forbidden(*args, **kwargs):
        raise AssertionError("validation must not call a model")
    monkeypatch.setattr(ollama_adapter.OllamaAdapter, "chat_structured", forbidden)
    monkeypatch.setattr(ollama_adapter, "get_ollama", forbidden)


def _setup(db):
    rules, errors = prepare_rules(RULES, SCHEMA)
    assert not errors
    q = Queue(id=uuid.uuid4(), name="reads-only", description="", schema_json=SCHEMA, rules_json=rules)
    db.add(q)
    db.flush()
    commit_dataset(db, queue_id=q.id, table=parse_tabular(
        "p.csv", b"po_number,total\nPO-2026-0011,1\nPO-2026-0012,2\nPO-2026-0013,3\n"),
        name="open_pos", key_column="po_number", mode="replace")
    run = DocumentRun(id=uuid.uuid4(), queue_id=q.id, filename="x.pdf", sha256_hash="0" * 64, status="IMPORTING",
                      extracted_json={"po_number": {"value": "PO-2026-001", "confidence": 0.95, "source": "ai"},
                                      "has_signature": {"value": True, "confidence": 0.95, "source": "ai"}})
    db.add(run)
    db.flush()
    return q, run


def test_tied_master_data_matches_go_to_the_clerk(db, no_model):
    q, run = _setup(db)
    ev = validate_run(db, run, q)
    assert ev.lookups["po_known"]["match_type"] == "ambiguous"  # never guessed, never sent to a model
    assert len(ev.lookups["po_known"]["candidates"]) >= 2
    assert compute_status(ev.results) == "NEEDS_REVIEW"


def test_ai_judgement_rule_types_are_rejected():
    _, errors = prepare_rules([{"id": "s", "type": "semantic", "severity": "warning",
                                "params": {"question": "Is it signed?"}}], SCHEMA)
    assert errors and "unknown rule type" in errors[0]
