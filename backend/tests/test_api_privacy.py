"""API smoke tests: sanitized access logs, queue CRUD with presets, privacy guards."""
from __future__ import annotations

import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.ollama_adapter import OllamaAdapter, OllamaPrivacyError, is_cloud_model_name


@pytest.fixture()
def client(engine):
    from app.main import app

    with TestClient(app) as c:
        yield c


def test_access_log_contains_only_allowed_keys(client, db, caplog):
    caplog.set_level(logging.INFO, logger="conforma.access")
    q = client.post("/api/queues", json={"name": "Invoices", "preset": "algerian_invoice"}).json()
    assert len(q["schema_json"]) == 11 and len(q["rules_json"]) >= 15
    client.get(f"/api/queues/{q['id']}/runs?status=NEEDS_REVIEW")
    client.get("/api/datasets/00000000-0000-0000-0000-000000000000/test?q=SECRET-NIF-123")
    records = [json.loads(r.getMessage()) for r in caplog.records if r.name == "conforma.access"]
    assert records
    for rec in records:
        assert set(rec) == {"request_id", "queue_id", "run_id", "status", "latency_ms"}
    assert any(rec["queue_id"] == q["id"] for rec in records)
    assert "SECRET-NIF-123" not in caplog.text


def test_queue_update_validates_rules(client, db):
    q = client.post("/api/queues", json={"name": "Q"}).json()
    bad = client.put(f"/api/queues/{q['id']}", json={
        "schema_json": [{"name": "total", "label": "Total", "type": "number"}],
        "rules_json": [{"id": "f", "type": "formula", "params": {"expression": "__import__('os')"}}]})
    assert bad.status_code == 422
    ok = client.put(f"/api/queues/{q['id']}", json={
        "schema_json": [{"name": "total", "label": "Total", "type": "number"}],
        "rules_json": [{"id": "f", "type": "formula", "params": {"expression": "total > 0"}}],
        "zero_retention_mode": True, "auto_purge_ttl_hours": 2, "min_confidence": 0.9})
    assert ok.status_code == 200
    body = ok.json()
    assert body["rules_json"][0]["params"]["logic"] == {">": [{"var": "total"}, 0]}
    assert body["zero_retention_mode"] is True and body["min_confidence"] == 0.9


def test_upload_rejects_wrong_magic_bytes(client, db):
    q = client.post("/api/queues", json={"name": "Q", "preset": "algerian_invoice"}).json()
    res = client.post(f"/api/queues/{q['id']}/upload",
                      files=[("files", ("evil.pdf", b"MZ\x90\x00 not a pdf", "application/pdf"))]).json()
    assert res[0]["error"] and res[0]["run_id"] is None


def test_ollama_adapter_refuses_remote_hosts_and_cloud_models():
    assert is_cloud_model_name("kimi-k2.5:cloud") and is_cloud_model_name("gpt-oss:120b-cloud")
    assert not is_cloud_model_name("qwen3-vl:8b")
    with pytest.raises(OllamaPrivacyError):
        OllamaAdapter(Settings(ollama_base_url="https://ollama.example.com"))
    adapter = OllamaAdapter(Settings(ollama_base_url="http://127.0.0.1:11434", ollama_model="kimi-k2.5:cloud"))
    with pytest.raises(OllamaPrivacyError):
        adapter.model_info()


def test_upload_creates_run_and_audit_in_one_request(client, db, monkeypatch):
    import app.routers.queues as queues_router

    enqueued = []
    monkeypatch.setattr(queues_router, "enqueue_run", lambda run_id: enqueued.append(run_id))
    q = client.post("/api/queues", json={"name": "Q", "preset": "algerian_invoice"}).json()
    pdf = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"
    first = client.post(f"/api/queues/{q['id']}/upload", files=[("files", ("a.pdf", pdf, "application/pdf"))])
    assert first.status_code == 200, first.text
    second = client.post(f"/api/queues/{q['id']}/upload", files=[("files", ("b.pdf", pdf, "application/pdf"))]).json()
    assert first.json()[0]["status"] == "IMPORTING" and len(enqueued) == 2
    assert second[0]["duplicate_of"] == first.json()[0]["run_id"]
    audit = client.get(f"/api/runs/{first.json()[0]['run_id']}/audit").json()
    assert [a["action"] for a in audit] == ["UPLOADED"]
