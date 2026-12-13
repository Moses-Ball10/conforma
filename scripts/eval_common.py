"""Shared scoring for the validation test: one answer key, one set of rules, two readers.

Both readers end in the same record shape so they are judged identically:

    {"file", "status", "values": {field: value}, "grounded": {field: bool} | None,
     "results": [rule results], "seconds": float | None, "repair": int}

* raw_vlm.json   — written by evaluate_model.py (Qwen3-VL through the real API + worker)
* raw_rules.json — written by baseline_rules_only.py (hand-written text patterns, no AI)

build_report() writes eval_results/report.md and eval_results/results.json.
"""
from __future__ import annotations

import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.pipeline.normalize import normalize_key, parse_date, parse_number  # noqa: E402
from app.pipeline.rules_engine import prepare_rules  # noqa: E402
from app.presets import get_preset  # noqa: E402

QUEUES = {
    "invoices_digital": ("Eval: invoices, digital", "algerian_invoice"),
    "invoices_scanned": ("Eval: invoices, scanned", "algerian_invoice"),
    "delivery_notes": ("Eval: delivery notes", "delivery_note"),
}
VISUAL_FIELDS = {"has_stamp", "has_signature"}
# Checks whose failure puts the deductible TVA of an invoice at risk in the G50 return:
# the supplier must be identifiable (NIF/NIS/RC, active vendor) and the TVA must be right.
TVA_RISK_RULES = {"nif_required", "nif_format", "nis_format", "rc_required", "ht_plus_tva_equals_ttc",
                  "tva_rate_valid", "vendor_active"}
READERS = {"rules": ("Rules only (no AI)", "raw_rules.json"), "vlm": ("Conforma (Qwen3-VL 2B)", "raw_vlm.json")}


def queue_config(queue: str) -> tuple[list[dict], list[dict]]:
    preset = get_preset(QUEUES[queue][1])
    rules, errors = prepare_rules(preset["rules"], preset["schema"])
    assert not errors, errors
    return preset["schema"], rules


def same(field: str, ftype: str, truth: Any, pred: Any) -> bool:
    if truth is None:
        return pred in (None, "")
    if pred in (None, ""):
        return False
    if ftype == "number":
        p = parse_number(pred)
        return p is not None and abs(p - float(truth)) <= 0.011
    if ftype == "boolean":
        return bool(pred) is bool(truth)
    if "date" in field:
        return parse_date(pred) == parse_date(truth)
    return normalize_key(pred) == normalize_key(truth)


def expected_status(truth: dict, rules: list[dict]) -> str:
    if truth.get("expected_rejected"):
        return "REJECTED_PREFLIGHT"
    by_id = {r["id"]: r for r in rules}
    blocking = any(by_id[r]["severity"] == "error" or by_id[r]["automation_blocker"]
                   for r in truth["expected_failures"] if r in by_id)
    return "NEEDS_REVIEW" if blocking else "APPROVED"


def vlm_records(raw: dict) -> list[dict]:
    out = []
    for file, run in raw["runs"].items():
        ex = run.get("extracted_json") or {}
        out.append({
            "file": file, "status": run["status"],
            "values": {k: (v or {}).get("value") for k, v in ex.items()},
            "grounded": {k: bool((v or {}).get("bbox")) for k, v in ex.items()},
            "results": run.get("rule_results_json") or [],
            "seconds": (run["processing_ms"] or 0) / 1000 if run.get("processing_ms") else None,
            "repair": run.get("retry_count") or 0,
        })
    return out


def pct(n: float, d: float) -> str:
    return f"{100 * n / d:.1f}%" if d else "n/a"


def money(v: float) -> str:
    return f"{v:,.0f}".replace(",", " ") + " DA"


# ---------------------------------------------------------------------------
def score(records: list[dict], truth: list[dict]) -> dict:
    by_file = {r["file"]: r for r in records}
    configs = {q: queue_config(q) for q in QUEUES}
    fields, queues = defaultdict(Counter), defaultdict(Counter)
    visual, textual = Counter(), Counter()
    grounding = Counter()
    detection, routing, docs_level = Counter(), Counter(), Counter()
    tva = Counter()
    false_alarms, missed, misreads, times = [], [], [], defaultdict(list)
    by_layout, documents = defaultdict(Counter), []
    perfect = scored = repairs = 0

    for t in truth:
        rec = by_file.get(t["file"])
        if rec is None:
            continue
        schema, rules = configs[t["queue"]]
        types = {f["name"]: f["type"] for f in schema}
        exp = expected_status(t, rules)
        got = rec["status"]
        routing["correct" if got == exp else "wrong"] += 1
        routing[f"{exp} -> {got}"] += 1
        need_human, flagged = exp != "APPROVED", got != "APPROVED"
        docs_level[("tp" if flagged else "fn") if need_human else ("fp" if flagged else "tn")] += 1
        repairs += rec.get("repair") or 0
        if rec.get("seconds") and got != "REJECTED_PREFLIGHT":
            times[t["queue"]].append(rec["seconds"])
        doc = {"file": t["file"], "layout": t["layout"], "new_layout": bool(t.get("new_layout")),
               "planted": ", ".join(t["tags"]), "expected": exp, "status": got, "right": 0, "fields": 0}
        documents.append(doc)
        if t["expected_rejected"] or got == "REJECTED_PREFLIGHT":
            continue

        scored += 1
        wrong = []
        for name, tv in t["fields"].items():
            pv = rec["values"].get(name)
            ok = same(name, types.get(name, "string"), tv, pv)
            bucket = visual if name in VISUAL_FIELDS else textual
            layout_bucket = by_layout["new" if t.get("new_layout") else "known"]
            doc["fields"] += 1
            doc["right"] += ok
            for c in (fields[f"{t['doc_type']}:{name}"], queues[t["queue"]], bucket, layout_bucket):
                c["total"] += 1
                c["correct"] += ok
            if not ok:
                wrong.append(name)
                kind = "invented" if tv is None else ("missed" if pv in (None, "") else "misread")
                fields[f"{t['doc_type']}:{name}"][kind] += 1
                misreads.append({"file": t["file"], "field": name, "printed": tv, "read": pv})
            if rec.get("grounded") is not None and types.get(name) != "boolean" and pv not in (None, ""):
                grounding["values"] += 1
                grounding["grounded"] += bool(rec["grounded"].get(name))
        perfect += not wrong

        failed_ids = {r["rule_id"] for r in rec["results"] if not r.get("passed") and not r.get("skipped")}
        for rid in t["expected_failures"]:
            detection["expected"] += 1
            if rid in failed_ids:
                detection["caught"] += 1
            else:
                missed.append({"file": t["file"], "rule": rid})
        for r in rec["results"]:
            if r.get("passed") or r.get("skipped") or r["rule_id"] in t["expected_failures"]:
                continue
            blocking = r.get("severity") == "error" or bool(r.get("automation_blocker"))
            detection["blocking_false_alarms"] += blocking
            rf = r.get("fields") or [r.get("field")]
            false_alarms.append({"file": t["file"], "rule": r["rule_id"], "severity": r.get("severity"),
                                 "blocking": blocking, "message": r.get("message"),
                                 "caused_by_misread": [f for f in wrong if f in rf]})

        risky = TVA_RISK_RULES.intersection(t["expected_failures"])
        if risky and t["doc_type"] == "invoice":
            amount = float(t["fields"].get("amount_tva") or 0)
            tva["at_risk"] += amount
            tva["documents"] += 1
            if risky & failed_ids and got != "APPROVED":
                tva["caught"] += amount
                tva["documents_caught"] += 1

    tp, fp, fn = docs_level["tp"], docs_level["fp"], docs_level["fn"]
    all_times = [v for vs in times.values() for v in vs]
    total = sum(c["total"] for c in queues.values())
    correct = sum(c["correct"] for c in queues.values())
    return {
        "summary": {
            "field_accuracy": correct / total if total else None,
            "fields": f"{correct}/{total}",
            "text_number_accuracy": textual["correct"] / textual["total"] if textual["total"] else None,
            "text_number_fields": f"{textual['correct']}/{textual['total']}",
            "visual_accuracy": visual["correct"] / visual["total"] if visual["total"] else None,
            "visual_fields": f"{visual['correct']}/{visual['total']}",
            "known_layout": (f"{by_layout['known']['correct']}/{by_layout['known']['total']} "
                             f"({pct(by_layout['known']['correct'], by_layout['known']['total'])})"),
            "new_layout": (f"{by_layout['new']['correct']}/{by_layout['new']['total']} "
                           f"({pct(by_layout['new']['correct'], by_layout['new']['total'])})"),
            "documents_all_fields_correct": f"{perfect}/{scored}",
            "problems_caught": f"{detection['caught']}/{detection['expected']}",
            "problem_recall": detection["caught"] / detection["expected"] if detection["expected"] else None,
            "review_precision": tp / (tp + fp) if tp + fp else None,
            "review_recall": tp / (tp + fn) if tp + fn else None,
            "review_confusion": {"tp": tp, "fp": fp, "fn": fn, "tn": docs_level["tn"]},
            "routing_correct": f"{routing['correct']}/{routing['correct'] + routing['wrong']}",
            "blocking_false_alarms": detection["blocking_false_alarms"],
            "tva_at_risk_da": round(tva["at_risk"], 2), "tva_caught_da": round(tva["caught"], 2),
            "tva_documents": f"{tva['documents_caught']}/{tva['documents']}",
            "grounded": f"{grounding['grounded']}/{grounding['values']}" if grounding["values"] else "n/a",
            "median_seconds": round(statistics.median(all_times), 1) if all_times else None,
            "repair_calls": repairs,
        },
        "by_queue": {q: dict(c) | {"median_s": round(statistics.median(times[q]), 1) if times[q] else None}
                     for q, c in queues.items()},
        "by_field": {k: dict(v) for k, v in sorted(fields.items())},
        "by_layout": {k: dict(v) for k, v in by_layout.items()},
        "documents": documents,
        "routing": {k: v for k, v in routing.items() if "->" in k},
        "missed_problems": missed, "false_alarms": false_alarms, "misreads": misreads,
    }


# ---------------------------------------------------------------------------
def set_dirs() -> tuple[Path, Path]:
    return ROOT / "eval_data", ROOT / "eval_results"


def load_scores(data: Path, out: Path) -> tuple[dict, dict, list]:
    truth = json.loads((Path(data) / "ground_truth.json").read_text(encoding="utf-8"))
    scores, meta = {}, {}
    for key, (_, fname) in READERS.items():
        path = Path(out) / fname
        if path.exists():
            raw = json.loads(path.read_text(encoding="utf-8"))
            scores[key] = score(vlm_records(raw) if key == "vlm" else raw["records"], truth)
            meta[key] = {k: v for k, v in raw.items() if k not in ("runs", "records")}
    return scores, meta, truth


def headline(scores: dict) -> list[str]:
    keys = [k for k in READERS if k in scores]

    def row(label: str, fn) -> str:
        return f"| {label} | " + " | ".join(fn(scores[k]["summary"]) for k in keys) + " |"

    def acc(frac: str, count: str):
        return lambda s: f"**{100 * s[frac]:.1f}%** ({s[count]})" if s[frac] is not None else "n/a"

    def ratio(key: str):
        return lambda s: f"{100 * s[key]:.1f}%" if s[key] is not None else "n/a"

    return [
        "| Measure | " + " | ".join(READERS[k][0] for k in keys) + " |",
        "|---|" + "---|" * len(keys),
        row("Field accuracy, all fields", acc("field_accuracy", "fields")),
        row("Text and number fields", acc("text_number_accuracy", "text_number_fields")),
        row("Fields on known layouts (A, B, C, T1, T2)", lambda s: s["known_layout"]),
        row("Fields on new layouts (D, M, T3)", lambda s: s["new_layout"]),
        row("Visual yes/no fields (stamp, signature)", acc("visual_accuracy", "visual_fields")),
        row("Documents with every field right", lambda s: s["documents_all_fields_correct"]),
        row("Planted problems caught (recall)",
            lambda s: f"{s['problems_caught']} ({100 * (s['problem_recall'] or 0):.0f}%)"),
        row("Sent to a person when needed: precision", ratio("review_precision")),
        row("Sent to a person when needed: recall", ratio("review_recall")),
        row("Routing correct (approve / review / reject)", lambda s: s["routing_correct"]),
        row("Blocking false alarms", lambda s: str(s["blocking_false_alarms"])),
        row("**TVA at risk stopped before the G50**",
            lambda s: f"**{money(s['tva_caught_da'])}** of {money(s['tva_at_risk_da'])} ({s['tva_documents']} invoices)"),
        row("Values located on the page (highlight)", lambda s: s["grounded"]),
        row("Median seconds per document", lambda s: str(s["median_seconds"])),
    ]


DEFINITIONS = (
    "*Precision*: of the documents sent to a person, the share that really needed one. *Recall*: of the "
    "documents that needed a person, the share that was sent. *TVA at risk*: TVA on invoices whose supplier "
    "identifiers (NIF, NIS, RC, active vendor) or TVA arithmetic are wrong, which should not be deducted in "
    "the G50 return until fixed."
)


def build_report(data: Path, out: Path, title: str = "Validation test") -> str:
    """Detailed report for one set: eval_results/set<N>/report.md + results.json."""
    out = Path(out)
    scores, meta, truth = load_scores(data, out)
    (out / "results.json").write_text(json.dumps({"meta": meta, "scores": scores}, ensure_ascii=False, indent=1),
                                      encoding="utf-8")
    keys = [k for k in READERS if k in scores]
    lines = [f"# {title}", "", f"{len(truth)} synthetic, labelled documents. Same rule packs, master data and "
             "routing for every reader; only the reader changes.", "", "## Results", ""]
    lines += headline(scores) + ["", DEFINITIONS, "", "## Document by document", "",
                                 "| Document | Layout | Planted problem | Should be | "
                                 + " | ".join(READERS[k][0] for k in keys) + " |",
                                 "|---|---|---|---|" + "---|" * len(keys)]
    per_doc = {k: {d["file"]: d for d in scores[k]["documents"]} for k in keys}
    for t in truth:
        base = per_doc[keys[0]].get(t["file"])
        if not base:
            continue
        cells = []
        for k in keys:
            d = per_doc[k].get(t["file"], {})
            mark = "✅" if d.get("status") == d.get("expected") else "❌"
            cells.append(f"{mark} {d.get('status', '-').replace('_', ' ').lower()}, "
                         f"{d.get('right', 0)}/{d.get('fields', 0)} fields")
        layout = t["layout"] + (" (new)" if t.get("new_layout") else "")
        lines.append(f"| {Path(t['file']).stem} | {layout} | {', '.join(t['tags'])} | "
                     f"{base['expected'].replace('_', ' ').lower()} | " + " | ".join(cells) + " |")
    lines += ["", "## Accuracy by queue", "",
                                 "| Queue | " + " | ".join(READERS[k][0] for k in keys) + " |",
                                 "|---|" + "---|" * len(keys)]
    for q in QUEUES:
        cells = []
        for k in keys:
            c = scores[k]["by_queue"].get(q, {})
            cells.append(f"{c.get('correct', 0)}/{c.get('total', 0)} ({pct(c.get('correct', 0), c.get('total', 0))})"
                         + (f", {c['median_s']:.0f} s/doc" if c.get("median_s") else ""))
        lines.append(f"| {q} | " + " | ".join(cells) + " |")
    lines += ["", "## Accuracy by field", "", "| Field | " + " | ".join(READERS[k][0] for k in keys) + " |",
              "|---|" + "---|" * len(keys)]
    for f in sorted({f for k in keys for f in scores[k]["by_field"]}):
        lines.append(f"| {f} | " + " | ".join(
            f"{scores[k]['by_field'].get(f, {}).get('correct', 0)}/{scores[k]['by_field'].get(f, {}).get('total', 0)}"
            for k in keys) + " |")
    for k in keys:
        s = scores[k]
        lines += ["", f"## {READERS[k][0]}: details", "", "Routing (expected -> actual):", ""]
        lines += [f"* {route}: {n}" for route, n in sorted(s["routing"].items())]
        lines += ["", "Planted problems not caught:", ""]
        lines += [f"* {m['file']}: `{m['rule']}`" for m in s["missed_problems"]] or ["* none"]
        lines += ["", "Blocking checks that failed on a document without that planted problem:", ""]
        lines += [f"* {f['file']}: `{f['rule']}` {f['message']}"
                  + (f" (misread: {', '.join(f['caused_by_misread'])})" if f["caused_by_misread"] else "")
                  for f in s["false_alarms"] if f["blocking"]] or ["* none"]
        lines += ["", "Fields read wrong:", ""]
        lines += [f"* {m['file']}: `{m['field']}` printed `{m['printed']}`, read `{m['read']}`"
                  for m in s["misreads"]] or ["* none"]
    report = "\n".join(lines) + "\n"
    (out / "report.md").write_text(report, encoding="utf-8")
    return report


def build_all() -> str:
    data, out = set_dirs()
    return build_report(data, out, title="Validation test: does Conforma need AI to read the documents?")
