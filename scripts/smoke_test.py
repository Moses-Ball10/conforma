#!/usr/bin/env python
"""End-to-end smoke test against the running local stack.

Proves: upload -> pre-flight -> local Ollama extraction -> bbox grounding ->
rules + master data -> review edit (live re-validation) -> confirm/export ->
Zero-Data-Retention purge with a verified, signed deletion receipt.

Prerequisites (separate terminals, `conda activate conforma`):
    docker compose up -d
    cd backend && uvicorn app.main:app --port 8000 --no-access-log
    cd backend && celery -A app.worker worker --loglevel=INFO --concurrency=1 -B
    python scripts/generate_test_data.py

Then:
    python scripts/smoke_test.py [--api http://localhost:8000] [--timeout 2400]
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "sample_data"
OK, FAIL = "\033[32m✔\033[0m", "\033[31m✘\033[0m"
failures: list[str] = []


def check(cond: bool, label: str) -> bool:
    print(f"  {OK if cond else FAIL} {label}")
    if not cond:
        failures.append(label)
    return cond


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--timeout", type=int, default=2400, help="seconds to wait for processing")
    args = ap.parse_args()
    api = httpx.Client(base_url=args.api, timeout=120)

    print("\n[1] Health")
    h = api.get("/api/health").json()
    check(h["database"] and h.get("pg_trgm"), "PostgreSQL reachable with pg_trgm")
    check(h["redis"], "Redis reachable")
    oll = h.get("ollama") or {}
    check(oll.get("reachable") and oll.get("model_available"),
          f"Ollama local model available ({oll.get('model')}, caps={oll.get('capabilities')})")
    check(h["privacy"]["ollama_loopback_only"], "Ollama endpoint is loopback-only")
    if oll.get("cloud_models_blocked"):
        print(f"    cloud models present but refused: {oll['cloud_models_blocked']}")
    if failures:
        return 1

    print("\n[2] Queue with Algerian Commercial Invoice Pack + Zero Data Retention")
    q = api.post("/api/queues", json={"name": f"Smoke test {time.strftime('%H:%M:%S')}",
                                      "preset": "algerian_invoice"}).json()
    q = api.put(f"/api/queues/{q['id']}", json={"zero_retention_mode": True, "auto_purge_ttl_hours": 24}).json()
    check(q["zero_retention_mode"] and len(q["rules_json"]) >= 15, f"queue {q['id']} configured")

    print("\n[3] Master Data Hub")
    for fname, name, key in (("vendors.csv", "active_vendors", "nif"), ("open_pos.xlsx", "open_pos", "po_number")):
        with open(SAMPLES / "master_data" / fname, "rb") as fh:
            prev = api.post(f"/api/queues/{q['id']}/datasets/preview", files={"file": (fname, fh)}).json()
        check(prev["suggested_key"] == key, f"{fname}: {prev['row_count']} rows, suggested key '{prev['suggested_key']}'")
        res = api.post(f"/api/queues/{q['id']}/datasets/commit", json={
            "upload_token": prev["upload_token"], "name": name, "primary_key_column": key, "mode": "replace"}).json()
        check(res["dataset"]["row_count"] == prev["row_count"], f"{name} committed ({res['inserted']} rows)")
        if fname == "vendors.csv":
            sample = prev["preview_rows"][0]
            check(sample["nif"].startswith("000") and isinstance(sample["plafond_annuel_da"], (int, float)),
                  f"European numbers cleaned ({sample['plafond_annuel_da']}) and leading-zero NIF kept")
            ds_id = res["dataset"]["id"]
    t = api.get(f"/api/datasets/{ds_id}/test", params={"q": "00031609876543"}).json()
    check(t["match_type"] == "fuzzy" and t["best"]["key"] == "000316098765432",
          f"live test query: 14-digit NIF -> fuzzy {t['best']['score'] if t['best'] else '-'}% ({t['latency_ms']} ms)")

    print("\n[4] Upload documents (incl. one duplicate)")
    files = ["invoice_01_clean.pdf", "invoice_02_math_nif_error.pdf", "invoice_03_blurry_no_stamp.pdf",
             "invoice_04_scanned_no_stamp.pdf", "invoice_01_clean.pdf"]
    uploads = []
    for i, f in enumerate(files):
        with open(SAMPLES / "invoices" / f, "rb") as fh:
            name = f if i < 4 else "invoice_01_clean_copy.pdf"
            uploads += api.post(f"/api/queues/{q['id']}/upload", files=[("files", (name, fh, "application/pdf"))]).json()
    for u in uploads:
        print(f"    {u['filename']:34s} run={u['run_id']} duplicate_of={u['duplicate_of']}")
    check(uploads[4]["duplicate_of"] == uploads[0]["run_id"], "SHA-256 duplicate detected on intake")
    ids = {u["filename"]: u["run_id"] for u in uploads}

    print(f"\n[5] Waiting for the local pipeline (timeout {args.timeout}s)…")
    started = time.time()
    while True:
        runs = api.get(f"/api/queues/{q['id']}/runs").json()
        pending = [r for r in runs if r["status"] == "IMPORTING"]
        if not pending:
            break
        if time.time() - started > args.timeout:
            check(False, f"pipeline finished within {args.timeout}s")
            return 1
        print(f"    {int(time.time() - started):5d}s  importing={len(pending)}  "
              + "  ".join(f"{r['filename'][:22]}:{(r['status_detail'] or '')[:28]}" for r in pending[:2]), flush=True)
        time.sleep(10)
    print(f"    done in {int(time.time() - started)}s")

    details = {name: api.get(f"/api/runs/{rid}").json() for name, rid in ids.items()}
    for name, d in details.items():
        ex = d["extracted_json"]
        grounded = sum(1 for f in ex.values() if f.get("bbox"))
        failed_rules = [r["rule_id"] for r in d["rule_results_json"] if not r["passed"] and not r.get("skipped")]
        print(f"\n    {name}: {d['status']} ({d['processing_ms']} ms, repair={d['retry_count']})")
        print(f"      text layer: {(d['preflight_json'].get('text_layer') or {}).get('source')}  "
              f"blur min: {d['preflight_json'].get('blur', {}).get('min_score')}  grounded fields: {grounded}/{len(ex)}")
        for fname, f in ex.items():
            print(f"      - {fname:16s} = {str(f.get('value'))[:34]:34s} conf={f.get('confidence')}  "
                  f"page={f.get('page')} bbox={'yes' if f.get('bbox') else '-'}")
        print(f"      failed rules: {failed_rules}")

    print("\n[6] Assertions on pipeline outcomes")
    clean = details["invoice_01_clean.pdf"]
    ttc = clean["extracted_json"]["amount_ttc"]
    check(ttc["value"] is not None and abs(ttc["value"] - 1_190_000) < 1, f"clean invoice TTC extracted = {ttc['value']}")
    check(bool(ttc.get("bbox")), f"TTC grounded to bbox {ttc.get('bbox')}")
    nif = clean["extracted_json"]["supplier_nif"]
    check(nif["value"] == "000216012345678" and bool(nif.get("bbox")), "clean invoice NIF extracted + grounded")
    check(clean["lookup_matches_json"].get("vendor_active", {}).get("match_type") == "exact",
          "vendor exact match in active_vendors")
    bad = details["invoice_02_math_nif_error.pdf"]
    bad_failed = {r["rule_id"] for r in bad["rule_results_json"] if not r["passed"] and not r.get("skipped")}
    check(bad["status"] == "NEEDS_REVIEW", "math/NIF invoice routed to NEEDS_REVIEW")
    check("ht_plus_tva_equals_ttc" in bad_failed, "HT + TVA = TTC formula failed (document is wrong)")
    check("nif_format" in bad_failed, "15-digit NIF regex failed")
    check("system:tamper" in bad_failed, "Canva /Producer flagged by tamper inspection")
    check(bad["retry_count"] == 1, "bounded self-repair ran exactly once")
    check(not bad["can_confirm"], "Confirm locked while errors are unresolved")
    blurry = details["invoice_03_blurry_no_stamp.pdf"]
    check(blurry["status"] == "REJECTED_PREFLIGHT", f"blurry scan rejected before Ollama ({blurry['status_detail']})")
    scanned = details["invoice_04_scanned_no_stamp.pdf"]
    check((scanned["preflight_json"].get("text_layer") or {}).get("source") == "ocr", "scanned invoice used Docling/RapidOCR")
    check(any(f.get("bbox") for f in scanned["extracted_json"].values()), "OCR word boxes grounded scanned fields")
    dup = details["invoice_01_clean_copy.pdf"]
    check(any(r["rule_id"] == "system:duplicate" and not r["passed"] for r in dup["rule_results_json"]),
          "duplicate surfaced as automation blocker")
    confirm = api.post(f"/api/runs/{bad['id']}/confirm")
    check(confirm.status_code == 400, "server refuses confirm with unresolved errors (HTTP 400)")

    print("\n[7] Clerk fixes the broken invoice -> live re-validation")
    t0 = time.perf_counter()
    rv = api.post(f"/api/runs/{bad['id']}/revalidate", json={"fields": {
        "supplier_nif": {"value": "000316098765432"}, "amount_ttc": {"value": "535 500,00"},
        "amount_ht": {"value": 450000}, "amount_tva": {"value": 85500}}}).json()
    rtt = (time.perf_counter() - t0) * 1000
    check(rv["can_confirm"], f"errors resolved; server-side re-validation {rv['latency_ms']} ms (round trip {rtt:.0f} ms)")
    check(rv["lookup_matches_json"]["vendor_active"]["match_type"] == "exact", "vendor now exact-matches")

    print("\n[8] Confirm & Export on a Zero-Data-Retention queue")
    for label, run in (("math/NIF invoice", bad), ("clean invoice", clean)):
        cr = api.post(f"/api/runs/{run['id']}/confirm")
        if not check(cr.status_code == 200, f"{label} confirmed"):
            print(f"      {cr.text[:400]}")
            continue
        body = cr.json()
        check(body["purged"] and body["run"]["status"] == "PURGED", f"{label} purged immediately (ZDR)")
        receipt = body["deletion_receipt"]
        check(receipt["objects_count"] >= 2, f"receipt lists {receipt['objects_count']} deleted objects "
                                             f"({receipt['bytes_deleted']} bytes)")
        page = api.get(f"/api/runs/{run['id']}/pages/1/image")
        check(page.status_code == 404, "page image no longer served")
        check(api.get(f"/api/runs/{run['id']}").json()["extracted_json"]["amount_ttc"]["value"] is None,
              "extracted values cleared from database")
    logs = api.get(f"/api/queues/{q['id']}/audit", params={"action": "PURGED"}).json()
    verified = [api.post(f"/api/audit/{log['id']}/verify").json()["valid"] for log in logs]
    check(len(verified) >= 2 and all(verified), f"{len(verified)} signed deletion receipts verified")

    stats = api.get(f"/api/queues/{q['id']}/stats").json()
    print(f"\n[9] Stats: processed={stats['processed']} STP={stats['straight_through_rate']:.0%} "
          f"corrections={stats['corrections_total']} top_failing={[r['rule_id'] for r in stats['top_failing_rules'][:4]]}")

    print("\n" + ("ALL CHECKS PASSED" if not failures else f"{len(failures)} CHECK(S) FAILED:"))
    for f in failures:
        print(f"  {FAIL} {f}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
