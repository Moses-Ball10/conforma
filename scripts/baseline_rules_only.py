#!/usr/bin/env python
"""No-AI baseline for the validation test: read the documents with hand-written text rules.

    python scripts/baseline_rules_only.py        # needs eval_data/ (generate_eval_set.py); no Ollama

This is the "could a few rules do the job?" reader we use to compare
against.  It gets every advantage a rule-writer would have:

* the same text Conforma sees: the PDF text layer, or RapidOCR words on scans;
* label patterns written for the 5 "known" layouts (A, B, C, T1, T2): French and
  English labels, every number and date format they use.  The test set also has
  new suppliers' layouts (D, M, T3) with no patterns, which shows what happens
  when a supplier sends a layout nobody wrote rules for;
* the company's PO numbering scheme (PO-YYYY-NNNN);
* "CACHET" printed inside the stamp, which digital PDFs expose as text.

It cannot see a handwritten signature, and it has no notion of confidence.
Its records then go through the same rule packs, in-memory master data and
routing as the AI run, and eval_common.score() judges both the same way.
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

import pandas as pd  # noqa: E402
from rapidfuzz import fuzz, process  # noqa: E402

from app.pipeline.normalize import normalize_header, normalize_key, parse_date, parse_number, value_to_text  # noqa: E402
from app.pipeline.preflight import PreflightError, run_preflight  # noqa: E402
from app.pipeline.router import compute_status  # noqa: E402
from app.pipeline.rules_engine import RuleContext, evaluate_rules  # noqa: E402
from eval_common import build_all, queue_config, set_dirs  # noqa: E402

# ---------------------------------------------------------------------------
# Text layout: words -> lines
# ---------------------------------------------------------------------------
LEGAL = r"(?:SARL|EURL|SPA|SNC|SA|EI)"
TITLES = r"(?:FACTURE|INVOICE|BON DE LIVRAISON|DELIVERY NOTE)"
DATE = r"(\d{1,2}[/.-]\d{1,2}[/.-]\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}\s+[a-zA-Zéûô]+\s+\d{4})"
AMOUNT = r"(\d{1,3}(?:[ .,]\d{3})*(?:[.,]\d{2})?)"
IDENT = r"([A-Z0-9][A-Z0-9/\-]{2,})"


def page_lines(page: dict[str, Any]) -> list[str]:
    words = sorted(page.get("words") or [], key=lambda w: ((w["b"][1] + w["b"][3]) / 2, w["b"][0]))
    lines: list[list[dict]] = []
    for w in words:
        yc = (w["b"][1] + w["b"][3]) / 2
        if lines and abs(yc - lines[-1][0]["yc"]) < 0.008:
            lines[-1].append({**w, "yc": yc})
        else:
            lines.append([{**w, "yc": yc}])
    return [" ".join(w["t"] for w in sorted(line, key=lambda w: w["b"][0])) for line in lines]


def first(patterns: list[str], text: str, flags: int = re.IGNORECASE | re.MULTILINE) -> str | None:
    for pat in patterns:
        m = re.search(pat, text, flags)
        if m:
            return next(g for g in m.groups() if g is not None).strip()
    return None


def amount_after(labels: list[str], lines: list[str]) -> float | None:
    """Last amount on the first totals line that starts with one of the labels."""
    for line in lines:
        if re.match(r"^\s*(?:" + "|".join(labels) + r")(?!\w)", line, re.IGNORECASE):
            hits = re.findall(AMOUNT + r"\s*(?:DA|DZD)?\s*$", line)
            if hits:
                return parse_number(hits[-1])
    return None


def digits(value: str | None) -> str | None:
    return re.sub(r"\D", "", value) if value else None


def supplier_name(lines: list[str]) -> str | None:
    for line in lines[:6]:
        m = re.match(rf"^\s*({LEGAL}\s+.+?)(?=\s+{LEGAL}\s|\s+{TITLES}\b|$)", line)
        if m:
            return m.group(1).strip()
    return None


# ---------------------------------------------------------------------------
# Field rules per document type
# ---------------------------------------------------------------------------
def read_invoice(lines: list[str]) -> dict[str, Any]:
    text = "\n".join(lines)
    nif = r"[ \t]*[:.]?[ \t]*(\d[\d ]{12,22}\d)"
    return {
        "supplier_name": supplier_name(lines),
        "supplier_nif": digits(first([r"N\.?I\.?F\.?" + nif, r"Tax ID \(NIF\)" + nif], text)),
        "supplier_nis": digits(first([r"N\.?I\.?S\.?" + nif, r"Stat\. ID \(NIS\)" + nif], text)),
        "supplier_rc": first([r"\bR\.?C\.?[ \t]*[:.]?[ \t]*(\d{2}/\d{2}-[0-9A-Z]+)",
                              r"Trade register \(RC\)[ \t]*(\d{2}/\d{2}-[0-9A-Z]+)"], text),
        "invoice_number": first([r"N°[ \t]*Facture[ \t]*[:.]?[ \t]*" + IDENT, r"Facture[ \t]*N°[ \t]*[:.]?[ \t]*" + IDENT,
                                 r"Invoice[ \t]*No\.?[ \t]*[:.]?[ \t]*" + IDENT], text, re.MULTILINE),
        "invoice_date": (lambda d: parse_date(d).isoformat() if d and parse_date(d) else d)(
            first([r"Invoice date[ \t]*[:.]?[ \t]*" + DATE, r"\bDate[ \t]*[:.]?[ \t]*" + DATE], text)),
        "po_number": first([r"\b(PO-\d{4}-\d{4})\b"], text),
        "amount_ht": amount_after([r"Total HT", r"Montant HT", r"Subtotal \(HT\)"], lines),
        "amount_tva": amount_after([r"TVA", r"T\.V\.A", r"VAT", r"Total TVA"], lines),
        "amount_ttc": amount_after([r"Total TTC", r"Net à payer", r"Total due"], lines),
        "has_stamp": "CACHET" in text.upper(),
    }


def read_delivery_note(lines: list[str]) -> dict[str, Any]:
    text = "\n".join(lines)
    rest = r"[ \t]*[:.]?[ \t]*(.+?)[ \t]*$"
    qty = first([r"Quantité totale livrée[ \t]*[:.]?[ \t]*(\d+)", r"Total quantity delivered[ \t]*[:.]?[ \t]*(\d+)"], text)
    pkg = first([r"Nombre de colis[ \t]*[:.]?[ \t]*(\d+)", r"Packages[ \t]*[:.]?[ \t]*(\d+)"], text)
    return {
        "delivery_note_number": first([r"N°[ \t]*BL[ \t]*[:.]?[ \t]*" + IDENT,
                                       r"Delivery note No\.?[ \t]*[:.]?[ \t]*" + IDENT], text, re.MULTILINE),
        "supplier_name": supplier_name(lines),
        "delivery_date": (lambda d: parse_date(d).isoformat() if d and parse_date(d) else d)(
            first([r"Date de livraison[ \t]*[:.]?[ \t]*" + DATE, r"Delivery date[ \t]*[:.]?[ \t]*" + DATE], text)),
        "po_number": first([r"\b(PO-\d{4}-\d{4})\b"], text),
        "customer_name": first([r"Destinataire" + rest, r"Deliver to" + rest], text),
        "total_quantity": float(qty) if qty else None,
        "total_packages": float(pkg) if pkg else None,
        "carrier_name": first([r"Transporteur" + rest, r"Carrier" + rest], text),
        "has_signature": None,  # a handwritten signature has no text to match
        "has_stamp": "CACHET" in text.upper(),
    }


# ---------------------------------------------------------------------------
# Master data in memory (same contract as master_data.DbLookupProvider)
# ---------------------------------------------------------------------------
class Dataset:
    def __init__(self, name: str, frame: pd.DataFrame, key: str) -> None:
        frame = frame.copy()
        frame.columns = [normalize_header(c, i) for i, c in enumerate(frame.columns)]
        self.name, self.key, self.columns = name, key, list(frame.columns)
        self.rows = [{k: (v.strip() if isinstance(v, str) else v) for k, v in r.items()}
                     for r in frame.fillna("").to_dict(orient="records")]
        self.norm = [normalize_key(r.get(key)) for r in self.rows]
        self.index = {k: i for i, k in enumerate(self.norm) if k}

    def column(self, name: str | None) -> str | None:
        if not name:
            return None
        if name in self.columns:
            return name
        pref = [c for c in self.columns if c.startswith(normalize_header(name, 0) + "_")]
        return pref[0] if len(pref) == 1 else None


class MemoryLookup:
    """Exact, then fuzzy; ties within 2 points are left to the clerk."""

    def __init__(self, datasets: list[Dataset]) -> None:
        self.by_name = {d.name: d for d in datasets}

    def lookup_for_rule(self, rule: dict, value: Any, values: dict) -> dict:
        params = rule.get("params") or {}
        ds = self.by_name.get(params.get("dataset_name"))
        if ds is None:
            return {"skipped": True, "dataset_name": params.get("dataset_name"), "message": "dataset not loaded"}
        q = normalize_key(value_to_text(value))
        out = {"rule_id": rule["id"], "dataset_name": ds.name, "query": value, "stale": False}
        if q in ds.index:
            best, score, match = ds.rows[ds.index[q]], 100.0, "exact"
        else:
            thr = float(params.get("fuzzy_threshold", 85))
            hits = [h for h in process.extract(q, ds.norm, scorer=fuzz.ratio, limit=6) if h[1] >= thr]
            if not hits:
                return {**out, "match_type": "none", "passed": False, "message": rule.get("message") or "not found"}
            if len([h for h in hits if hits[0][1] - h[1] <= 2.0]) >= 2:
                return {**out, "match_type": "ambiguous", "passed": False, "message": "several records match"}
            best, score, match = ds.rows[hits[0][2]], float(hits[0][1]), "fuzzy"
        out.update({"match_type": match, "score": score, "row": best})
        cmp_ = params.get("compare") or {}
        if cmp_:
            col = ds.column(cmp_.get("column"))
            left = parse_number(values.get(cmp_["field"]))
            right = parse_number(best.get(col)) if col else None
            tol = float(cmp_.get("tolerance") or 0)
            if left is None or right is None:
                return {**out, "passed": False, "message": "cannot compare (missing value)"}
            ok = {"<=": left <= right + tol, "<": left < right + tol, ">=": left >= right - tol,
                  ">": left > right - tol, "==": abs(left - right) <= tol, "!=": abs(left - right) > tol}[cmp_["operator"]]
            if not ok:
                return {**out, "passed": False, "message": f"{cmp_['field']} violates {cmp_['operator']} {col}"}
        return {**out, "passed": True, "message": ""}


def load_master_data(data: Path) -> dict[str, Dataset]:
    md = data / "master_data"
    vendors = pd.read_csv(md / "eval_vendors.csv", sep=";", dtype=str, keep_default_na=False)
    pos = pd.read_excel(md / "eval_open_pos.xlsx", dtype=str, keep_default_na=False)
    return {"active_vendors": Dataset("active_vendors", vendors, "nif"), "open_pos": Dataset("open_pos", pos, "po_number")}


DATASETS_FOR = {"invoices_digital": ("active_vendors", "open_pos"), "invoices_scanned": ("active_vendors", "open_pos"),
                "delivery_notes": ("open_pos",)}


# ---------------------------------------------------------------------------
def main() -> int:
    data, out = set_dirs()
    out.mkdir(parents=True, exist_ok=True)
    truth = json.loads((data / "ground_truth.json").read_text(encoding="utf-8"))
    master = load_master_data(data)
    records = []
    for t in truth:
        started = time.perf_counter()
        schema, rules = queue_config(t["queue"])
        try:
            pre = run_preflight((data / t["file"]).read_bytes(), "application/pdf")
        except PreflightError:
            records.append({"file": t["file"], "status": "REJECTED_PREFLIGHT", "values": {}, "grounded": None,
                            "results": [], "seconds": None, "repair": 0})
            continue
        if pre.rejected:
            records.append({"file": t["file"], "status": "REJECTED_PREFLIGHT", "values": {}, "grounded": None,
                            "results": [], "seconds": round(time.perf_counter() - started, 2), "repair": 0})
            continue
        lines = [ln for page in pre.words for ln in page_lines(page)]
        values = (read_invoice if t["doc_type"] == "invoice" else read_delivery_note)(lines)
        ctx = RuleContext(schema=schema, values=values, confidences={}, preflight=pre.report,
                          lookup=MemoryLookup([master[n] for n in DATASETS_FOR[t["queue"]]]))
        results = evaluate_rules(rules, ctx).results
        records.append({"file": t["file"], "status": compute_status(results), "values": values, "grounded": None,
                        "results": results, "seconds": round(time.perf_counter() - started, 2), "repair": 0})
        print(f"  {t['file']:48s} {records[-1]['status']:18s} {records[-1]['seconds']:5.1f}s", flush=True)
    (out / "raw_rules.json").write_text(json.dumps({"reader": "hand-written text rules", "records": records},
                                                   ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(build_all())
    return 0


if __name__ == "__main__":
    sys.exit(main())
