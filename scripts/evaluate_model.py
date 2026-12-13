#!/usr/bin/env python
"""Validation test: run the 40 labelled documents through the real Conforma pipeline.

    python scripts/generate_eval_set.py              # once: 10 synthetic documents + answer key
    python scripts/evaluate_model.py                 # API + worker + Ollama must be running (~15 min)
    python scripts/evaluate_model.py --rescore       # re-score the saved run without re-processing

Creates three queues from the built-in rule packs, uploads the master data and the
10 documents through the API, waits for the worker (Qwen3-VL reads, rules decide),
and saves every run to eval_results/raw_vlm.json.  Scoring is shared with the
no-AI baseline (scripts/baseline_rules_only.py) so both readers are judged by the
same answer key, the same rules and the same routing.
"""
from __future__ import annotations

import argparse
import importlib
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import eval_common  # noqa: E402

DATASETS = {"vendors": ("eval_vendors.csv", "active_vendors", "nif"),
            "pos": ("eval_open_pos.xlsx", "open_pos", "po_number")}
QUEUE_DATASETS = {"invoices_digital": ["vendors", "pos"], "invoices_scanned": ["vendors", "pos"],
                  "delivery_notes": ["pos"]}


def run_pipeline(api: httpx.Client, data: Path, truth: list[dict], timeout: int) -> dict:
    health = api.get("/api/health").json()
    ollama = health.get("ollama") or {}
    print(f"model: {ollama.get('model')}   documents: {len(truth)}")

    stamp = datetime.now().strftime("%H:%M")
    queues = {}
    for key, (name, preset) in eval_common.QUEUES.items():
        q = api.post("/api/queues", json={"name": f"{name} {stamp}", "preset": preset}).json()
        q = api.put(f"/api/queues/{q['id']}", json={"zero_retention_mode": False, "auto_purge_ttl_hours": 0}).json()
        for ds in QUEUE_DATASETS[key]:
            fname, ds_name, ds_key = DATASETS[ds]
            with open(data / "master_data" / fname, "rb") as fh:
                prev = api.post(f"/api/queues/{q['id']}/datasets/preview", files={"file": (fname, fh)}).json()
            api.post(f"/api/queues/{q['id']}/datasets/commit", json={
                "upload_token": prev["upload_token"], "name": ds_name, "primary_key_column": ds_key,
                "mode": "replace"}).raise_for_status()
        queues[key] = q
        print(f"queue {q['name']}: {len(q['schema_json'])} fields, {len(q['rules_json'])} rules")

    run_of = {}
    for t in truth:
        with open(data / t["file"], "rb") as fh:
            res = api.post(f"/api/queues/{queues[t['queue']]['id']}/upload",
                           files=[("files", (Path(t["file"]).name, fh, "application/pdf"))]).json()[0]
        if res.get("error"):
            print(f"  upload failed {t['file']}: {res['error']}")
            continue
        run_of[t["file"]] = res["run_id"]
    print(f"uploaded {len(run_of)} documents; waiting for the local pipeline…", flush=True)

    t0 = time.time()
    while True:
        pending = sum(1 for q in queues.values()
                      for r in api.get(f"/api/queues/{q['id']}/runs").json() if r["status"] == "IMPORTING")
        print(f"  {int(time.time() - t0):5d}s  {len(run_of) - pending}/{len(run_of)} processed", flush=True)
        if not pending:
            break
        if time.time() - t0 > timeout:
            raise SystemExit("timeout waiting for the worker")
        time.sleep(30)

    runs = {}
    for file, rid in run_of.items():
        d = api.get(f"/api/runs/{rid}").json()
        runs[file] = {k: d.get(k) for k in ("status", "processing_ms", "retry_count", "extracted_json",
                                            "rule_results_json", "lookup_matches_json")}
    return {"model": ollama.get("model"), "ollama": ollama.get("version"), "wall_clock_s": round(time.time() - t0),
            "queues": {k: v["id"] for k, v in queues.items()}, "runs": runs}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", default="http://localhost:8000")
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--rescore", action="store_true", help="score the saved raw_vlm.json again")
    args = ap.parse_args()
    if not args.rescore:
        data, out = eval_common.set_dirs()
        out.mkdir(parents=True, exist_ok=True)
        truth = json.loads((data / "ground_truth.json").read_text(encoding="utf-8"))
        raw = run_pipeline(httpx.Client(base_url=args.api, timeout=180), data, truth, args.timeout)
        (out / "raw_vlm.json").write_text(json.dumps(raw, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        print(f"saved {out / 'raw_vlm.json'}")
    importlib.reload(eval_common)  # scoring code may have been improved while the run was going
    print(eval_common.build_all())
    return 0


if __name__ == "__main__":
    sys.exit(main())
