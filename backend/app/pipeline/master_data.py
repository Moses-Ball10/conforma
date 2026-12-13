"""Stage 4 helper — Master Data Hub (CSV/Excel) normalisation and lookup.

* Parsing: CSV (auto delimiter/encoding) or XLSX read as text, headers
  normalised to snake_case, whitespace trimmed, European numbers cleaned
  (`12 500,50` -> 12500.5) on numeric columns while identifier-like columns
  (NIF, PO numbers, leading zeros…) stay verbatim. Max 50,000 rows.
* Lookup: exact match on the normalised key (B-tree), then pg_trgm candidate
  retrieval re-scored with rapidfuzz.  Near-tied candidates are never guessed:
  they go to the clerk.  No table row is ever sent to any model.
"""
from __future__ import annotations

import csv
import io
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import pandas as pd
from rapidfuzz import fuzz
from sqlalchemy import Text, Uuid, bindparam, delete, func, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from ..config import get_settings
from ..models import ReferenceDataset, ReferenceRow
from .normalize import (
    clean_whitespace,
    detect_decimal_separator,
    normalize_header,
    normalize_key,
    parse_number,
    value_to_text,
)

ID_HINTS = ("id", "nif", "nis", "rc", "code", "num", "number", "no", "ref", "po", "iban", "rib",
            "phone", "tel", "zip", "postal", "siret", "vat", "tva_intra", "matricule", "key")


class MasterDataError(ValueError):
    pass


@dataclass
class ParsedTable:
    filename: str
    columns: list[dict[str, Any]]
    rows: list[dict[str, Any]]

    @property
    def row_count(self) -> int:
        return len(self.rows)


# ---------------------------------------------------------------------------
# Parsing & cleaning
# ---------------------------------------------------------------------------
def _read_csv(data: bytes) -> pd.DataFrame:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            sample = data[:65536].decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - latin-1 always decodes
        raise MasterDataError("could not decode CSV")
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
    except csv.Error:
        delimiter = ";" if sample.count(";") > sample.count(",") else ","
    return pd.read_csv(io.BytesIO(data), sep=delimiter, dtype=str, keep_default_na=False,
                       encoding=encoding, skip_blank_lines=True, engine="python")


def _read_excel(data: bytes) -> pd.DataFrame:
    return pd.read_excel(io.BytesIO(data), dtype=str, keep_default_na=False, engine="openpyxl")


def _looks_like_identifier(column: str, values: list[str]) -> bool:
    tokens = set(column.split("_"))
    if tokens & set(ID_HINTS) or column.endswith("_id"):
        return True
    for v in values:
        s = v.strip()
        if len(s) > 1 and s[0] == "0" and s[1].isdigit():
            return True  # leading zeros are meaningful
        if s.isdigit() and len(s) >= 10:
            return True  # long digit strings are codes, not amounts
    return False


def _numeric_profile(values: list[str]) -> tuple[bool, str | None]:
    non_empty = [v for v in values if v.strip()]
    if not non_empty:
        return False, None
    decimal = detect_decimal_separator(non_empty)
    parsed = [parse_number(v, decimal) for v in non_empty]
    ok = sum(p is not None for p in parsed)
    letters = sum(any(c.isalpha() for c in v.replace("DA", "").replace("DZD", "").replace("EUR", "")) for v in non_empty)
    return ok / len(non_empty) >= 0.95 and letters == 0, decimal


def parse_tabular(filename: str, data: bytes, max_rows: int | None = None) -> ParsedTable:
    max_rows = max_rows or get_settings().master_data_max_rows
    lower = filename.lower()
    try:
        if lower.endswith(".csv") or lower.endswith(".txt"):
            df = _read_csv(data)
        elif lower.endswith(".xlsx") or lower.endswith(".xlsm"):
            df = _read_excel(data)
        else:
            raise MasterDataError("only .csv and .xlsx files are supported")
    except MasterDataError:
        raise
    except Exception as exc:  # pandas/openpyxl raise many types
        raise MasterDataError(f"could not parse file ({type(exc).__name__})") from None

    if len(df) > max_rows:
        raise MasterDataError(f"file has {len(df):,} rows; the limit is {max_rows:,}")
    if df.shape[1] == 0:
        raise MasterDataError("file has no columns")

    # Normalise headers (dedupe collisions).
    names: list[str] = []
    for i, original in enumerate(df.columns):
        base = normalize_header(original, i)
        name, n = base, 2
        while name in names:
            name, n = f"{base}_{n}", n + 1
        names.append(name)
    originals = [str(c) for c in df.columns]
    df.columns = names

    # Trim whitespace & drop fully empty rows.
    df = df.map(lambda v: clean_whitespace(v) if isinstance(v, str) else ("" if v is None else str(v)))
    df = df[(df != "").any(axis=1)].reset_index(drop=True)

    columns: list[dict[str, Any]] = []
    numeric_cols: dict[str, str | None] = {}
    for name, original in zip(names, originals):
        values = df[name].tolist()
        is_id = _looks_like_identifier(name, values[:500])
        is_num, decimal = (False, None) if is_id else _numeric_profile(values[:2000])
        if is_num:
            numeric_cols[name] = decimal
        columns.append({"name": name, "original": original, "type": "number" if is_num else "string",
                        "decimal_separator": decimal})

    rows: list[dict[str, Any]] = []
    for record in df.to_dict(orient="records"):
        row: dict[str, Any] = {}
        for name, value in record.items():
            if value == "":
                row[name] = None
            elif name in numeric_cols:
                row[name] = parse_number(value, numeric_cols[name])
            else:
                row[name] = value
        rows.append(row)
    return ParsedTable(filename=filename, columns=columns, rows=rows)


def suggest_key_column(table: ParsedTable) -> str | None:
    preferred = ("nif", "po_number", "po", "vendor_id", "supplier_id", "id", "code", "reference", "key")
    names = [c["name"] for c in table.columns]
    for p in preferred:
        if p in names and _uniqueness(table, p) >= 0.95:
            return p
    best, best_u = None, 0.0
    for c in table.columns:
        if c["type"] == "number":
            continue
        u = _uniqueness(table, c["name"])
        if u > best_u:
            best, best_u = c["name"], u
    return best if best_u >= 0.9 else (names[0] if names else None)


def _uniqueness(table: ParsedTable, column: str) -> float:
    vals = [normalize_key(r.get(column)) for r in table.rows if r.get(column) not in (None, "")]
    return len(set(vals)) / len(vals) if vals else 0.0


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------
@dataclass
class CommitStats:
    dataset: ReferenceDataset
    inserted: int = 0
    updated: int = 0
    deleted: int = 0
    skipped_empty_keys: int = 0
    duplicate_keys_collapsed: int = 0


def commit_dataset(
    db: Session,
    *,
    queue_id: uuid.UUID,
    table: ParsedTable,
    name: str,
    key_column: str,
    mode: str,
    dataset_id: uuid.UUID | None = None,
) -> CommitStats:
    if key_column not in {c["name"] for c in table.columns}:
        raise MasterDataError(f"key column '{key_column}' not found")

    if dataset_id:
        dataset = db.get(ReferenceDataset, dataset_id)
        if dataset is None or dataset.queue_id != queue_id:
            raise MasterDataError("dataset not found")
    else:
        dataset = db.scalar(select(ReferenceDataset).where(ReferenceDataset.queue_id == queue_id,
                                                          ReferenceDataset.name == name))
    now = datetime.now(timezone.utc)
    if dataset is None:
        dataset = ReferenceDataset(id=uuid.uuid4(), queue_id=queue_id, name=name, primary_key_column=key_column,
                                   columns_json=table.columns, row_count=0, created_at=now, updated_at=now)
        db.add(dataset)
        db.flush()
        mode = "replace"
    elif mode == "upsert" and dataset.primary_key_column != key_column:
        raise MasterDataError(
            f"upsert must use the dataset's key column '{dataset.primary_key_column}'")

    stats = CommitStats(dataset=dataset)
    by_key: dict[str, dict[str, Any]] = {}
    for row in table.rows:
        raw_key = value_to_text(row.get(key_column))
        norm = normalize_key(raw_key)
        if not norm:
            stats.skipped_empty_keys += 1
            continue
        if norm in by_key:
            stats.duplicate_keys_collapsed += 1
        by_key[norm] = {"raw": raw_key, "row": row}

    if mode == "replace":
        stats.deleted = db.execute(
            delete(ReferenceRow).where(ReferenceRow.dataset_id == dataset.id)).rowcount or 0
        payload = [{"id": uuid.uuid4(), "dataset_id": dataset.id, "lookup_key_raw": v["raw"],
                    "lookup_key_norm": k, "row_data": v["row"]} for k, v in by_key.items()]
        for i in range(0, len(payload), 5000):
            db.execute(ReferenceRow.__table__.insert(), payload[i:i + 5000])
        stats.inserted = len(payload)
        merged_columns = table.columns
    else:
        existing = dict(db.execute(
            select(ReferenceRow.lookup_key_norm, ReferenceRow.id).where(ReferenceRow.dataset_id == dataset.id)
        ).all())
        inserts, updates = [], []
        for k, v in by_key.items():
            if k in existing:
                updates.append({"_id": existing[k], "raw": v["raw"], "data": v["row"]})
            else:
                inserts.append({"id": uuid.uuid4(), "dataset_id": dataset.id, "lookup_key_raw": v["raw"],
                                "lookup_key_norm": k, "row_data": v["row"]})
        for i in range(0, len(inserts), 5000):
            db.execute(ReferenceRow.__table__.insert(), inserts[i:i + 5000])
        if updates:
            _bulk_update(db, updates)
        stats.inserted, stats.updated = len(inserts), len(updates)
        known = {c["name"] for c in dataset.columns_json}
        merged_columns = list(dataset.columns_json) + [c for c in table.columns if c["name"] not in known]

    dataset.columns_json = merged_columns
    dataset.primary_key_column = key_column
    dataset.updated_at = now
    db.flush()
    dataset.row_count = db.scalar(select(func.count()).select_from(ReferenceRow)
                                  .where(ReferenceRow.dataset_id == dataset.id)) or 0
    db.flush()
    return stats


def _bulk_update(db: Session, updates: list[dict[str, Any]]) -> None:
    table = ReferenceRow.__table__
    stmt = table.update().where(table.c.id == bindparam("_id", type_=Uuid)).values(
        lookup_key_raw=bindparam("raw", type_=Text), row_data=bindparam("data", type_=JSONB))
    for i in range(0, len(updates), 2000):
        db.execute(stmt, updates[i:i + 2000])


# ---------------------------------------------------------------------------
# Lookup
# ---------------------------------------------------------------------------
@dataclass
class Candidate:
    row_id: uuid.UUID
    key: str
    norm: str
    row: dict[str, Any]
    score: float

    def as_dict(self) -> dict[str, Any]:
        return {"key": self.key, "score": round(self.score, 1), "row": self.row}


@dataclass
class LookupOutcome:
    query: str
    normalized: str
    match_type: str  # exact | fuzzy | ambiguous | none
    best: Candidate | None
    candidates: list[Candidate]
    latency_ms: float


def days_since(ts: datetime) -> float:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - ts).total_seconds() / 86400.0


def is_stale(dataset: ReferenceDataset) -> bool:
    return days_since(dataset.updated_at) > get_settings().master_data_stale_days


def lookup(db: Session, dataset: ReferenceDataset, query: Any, threshold: float = 85.0,
           column: str | None = None, tie_margin: float = 2.0) -> LookupOutcome:
    started = time.perf_counter()
    raw = value_to_text(query) or ""
    norm = normalize_key(raw)
    if not norm:
        return LookupOutcome(raw, norm, "none", None, [], 0.0)
    use_pk = column in (None, "", dataset.primary_key_column)
    if use_pk:
        key_expr = ReferenceRow.lookup_key_norm
    else:
        key_expr = func.lower(func.regexp_replace(ReferenceRow.row_data[column].astext, "[^A-Za-z0-9]", "", "g"))

    exact = db.execute(
        select(ReferenceRow.id, ReferenceRow.lookup_key_raw, ReferenceRow.row_data)
        .where(ReferenceRow.dataset_id == dataset.id, key_expr == norm).limit(2)
    ).first()
    if exact:
        cand = Candidate(exact.id, exact.lookup_key_raw, norm, exact.row_data, 100.0)
        return LookupOutcome(raw, norm, "exact", cand, [cand], (time.perf_counter() - started) * 1000)

    db.execute(text("SET LOCAL pg_trgm.similarity_threshold = 0.15"))
    rows = db.execute(
        select(ReferenceRow.id, ReferenceRow.lookup_key_raw, key_expr.label("k"), ReferenceRow.row_data)
        .where(ReferenceRow.dataset_id == dataset.id, key_expr.op("%")(norm))
        .order_by(func.similarity(key_expr, norm).desc())
        .limit(25)
    ).all()
    scored = sorted(
        (Candidate(r.id, r.lookup_key_raw if use_pk else str(r.row_data.get(column)), r.k, r.row_data,
                   float(fuzz.ratio(norm, r.k))) for r in rows),
        key=lambda c: c.score, reverse=True,
    )
    above = [c for c in scored if c.score >= threshold]
    latency = (time.perf_counter() - started) * 1000
    if not above:
        return LookupOutcome(raw, norm, "none", None, scored[:5], latency)
    best = above[0]
    ties = [c for c in above if best.score - c.score <= tie_margin]
    if len(ties) >= 2:
        return LookupOutcome(raw, norm, "ambiguous", None, ties[:5] if len(ties) <= 5 else ties, latency)
    return LookupOutcome(raw, norm, "fuzzy", best, above[:5], latency)


def _compare(op: str, left: float, right: float, tol: float) -> bool:
    if op == "<=":
        return left <= right + tol
    if op == "<":
        return left < right + tol
    if op == ">=":
        return left >= right - tol
    if op == ">":
        return left > right - tol
    if op == "==":
        return abs(left - right) <= tol
    if op == "!=":
        return abs(left - right) > tol
    return False


def get_first_row(db: Session, dataset: ReferenceDataset) -> tuple[str, dict[str, Any]] | None:
    """Return (lookup_key_raw, row_data) for the first row inserted into a dataset."""
    row = db.execute(
        select(ReferenceRow.lookup_key_raw, ReferenceRow.row_data)
        .where(ReferenceRow.dataset_id == dataset.id)
        .order_by(text("ctid"))
        .limit(1)
    ).first()
    if row is None:
        return None
    return row.lookup_key_raw, dict(row.row_data or {})


def _parse_bool(val: Any) -> bool | None:
    if isinstance(val, bool):
        return val
    if val is None:
        return None
    s = str(val).strip().lower()
    if s in ("true", "1", "yes", "oui"):
        return True
    if s in ("false", "0", "no", "non"):
        return False
    return None


def compare_first_row_values(
    first_row: dict[str, Any],
    dataset_name: str,
    columns_json: list[dict[str, Any]],
    mappings: list[dict[str, Any]],
    values: dict[str, Any],
    schema: list[dict[str, Any]],
) -> tuple[bool, list[dict[str, Any]], list[str], str]:
    """Compare extracted schema fields against the first row of a client dataset."""
    field_meta = {f["name"]: f for f in schema}
    col_names = [c["name"] for c in columns_json]

    def _resolve_col(col_ref: str) -> str | None:
        if col_ref in col_names:
            return col_ref
        wanted = normalize_header(col_ref, 0)
        if wanted in col_names:
            return wanted
        prefixed = [c for c in col_names if c.startswith(wanted + "_")]
        return prefixed[0] if len(prefixed) == 1 else None

    comparisons: list[dict[str, Any]] = []
    failed_fields: list[str] = []
    failure_messages: list[str] = []

    for m in mappings:
        fname = m["field"]
        col_ref = m["column"]
        op = m.get("operator", "==")
        tol = float(m.get("tolerance") or 0)
        case_sensitive = bool(m.get("case_sensitive", False))
        fspec = field_meta.get(fname, {})
        flabel = fspec.get("label") or fname
        ftype = fspec.get("type", "string")

        col = _resolve_col(col_ref)
        extracted = values.get(fname)
        if col is None:
            msg = f"Column '{col_ref}' not found in '{dataset_name}'"
            comparisons.append({
                "field": fname, "field_label": flabel, "column": col_ref, "operator": op,
                "extracted": extracted, "expected": None, "passed": False, "reason": msg,
            })
            if fname not in failed_fields:
                failed_fields.append(fname)
            failure_messages.append(msg)
            continue

        expected = first_row.get(col)
        passed = False
        reason = ""

        if extracted is None or (isinstance(extracted, str) and not extracted.strip()):
            passed = False
            reason = f"{flabel} is empty (expected {op} {col}: {value_to_text(expected)})"
        elif expected is None or (isinstance(expected, str) and not expected.strip()):
            passed = False
            reason = f"First row '{col}' is empty in '{dataset_name}'"
        elif op in ("<", "<=", ">", ">=") or (ftype == "number" and op in ("==", "!=")):
            left_num = parse_number(extracted)
            right_num = parse_number(expected)
            if left_num is None or right_num is None:
                passed = False
                reason = f"Cannot numerically compare {flabel} ({value_to_text(extracted)}) {op} {col} ({value_to_text(expected)})"
            else:
                passed = _compare(op, left_num, right_num, tol)
                if not passed:
                    tol_txt = f" (±{value_to_text(tol)})" if tol else ""
                    reason = f"{flabel} ({value_to_text(left_num)}) does not satisfy {op} {col} ({value_to_text(right_num)}){tol_txt}"
        elif ftype == "boolean" and op in ("==", "!="):
            lb = _parse_bool(extracted)
            rb = _parse_bool(expected)
            if lb is None or rb is None:
                passed = False
                reason = f"Cannot compare boolean {flabel} with {col}"
            else:
                passed = (lb == rb) if op == "==" else (lb != rb)
                if not passed:
                    reason = f"{flabel} ({value_to_text(lb)}) does not match {col} ({value_to_text(rb)})"
        else:
            a = clean_whitespace(value_to_text(extracted) or "")
            b = clean_whitespace(value_to_text(expected) or "")
            ca, cb = (a, b) if case_sensitive else (a.casefold(), b.casefold())
            if op == "==":
                passed = ca == cb
            elif op == "!=":
                passed = ca != cb
            elif op == "contains":
                passed = cb in ca or ca in cb
            if not passed:
                op_word = {"==": "does not equal", "!=": "must differ from", "contains": "does not contain"}.get(op, op)
                reason = f"{flabel} ('{a}') {op_word} row 1 {col} ('{b}')"

        comparisons.append({
            "field": fname,
            "field_label": flabel,
            "column": col,
            "operator": op,
            "tolerance": tol,
            "extracted": extracted,
            "expected": expected,
            "passed": passed,
            "reason": reason,
        })
        if not passed:
            if fname not in failed_fields:
                failed_fields.append(fname)
            failure_messages.append(reason)

    all_passed = len(failed_fields) == 0
    summary = "; ".join(failure_messages)
    return all_passed, comparisons, failed_fields, summary


def resolve_column(dataset: ReferenceDataset, name: str | None) -> str | None:
    """Map a rule's column reference onto the dataset's normalised headers.

    Exact match first, then a unique prefix match so `approved_total` finds
    `approved_total_da` (from "Approved Total (DA)").  Deterministic; None if ambiguous.
    """
    if not name:
        return None
    columns = [c["name"] for c in dataset.columns_json]
    if name in columns:
        return name
    wanted = normalize_header(name, 0)
    if wanted in columns:
        return wanted
    prefixed = [c for c in columns if c.startswith(wanted + "_")]
    return prefixed[0] if len(prefixed) == 1 else None


class DbLookupProvider:
    """Implements rules_engine.LookupProvider against reference_rows."""

    def __init__(self, db: Session, queue_id: uuid.UUID) -> None:
        self.db = db
        self.queue_id = queue_id
        self._datasets: dict[str, ReferenceDataset | None] = {}

    def _dataset(self, params: dict[str, Any]) -> ReferenceDataset | None:
        key = str(params.get("dataset_id") or params.get("dataset_name"))
        if key not in self._datasets:
            stmt = select(ReferenceDataset).where(ReferenceDataset.queue_id == self.queue_id)
            if params.get("dataset_id"):
                try:
                    stmt = stmt.where(ReferenceDataset.id == uuid.UUID(str(params["dataset_id"])))
                except ValueError:
                    self._datasets[key] = None
                    return None
            else:
                stmt = stmt.where(ReferenceDataset.name == params.get("dataset_name"))
            self._datasets[key] = self.db.scalar(stmt)
        return self._datasets[key]

    def lookup_for_rule(self, rule: dict[str, Any], value: Any, values: dict[str, Any]) -> dict[str, Any]:
        params = rule.get("params") or {}
        dataset = self._dataset(params)
        name = params.get("dataset_name") or params.get("dataset_id")
        if dataset is None:
            return {"skipped": True, "dataset_name": name,
                    "message": f"Reference dataset '{name}' is not uploaded yet — lookup skipped"}
        column = resolve_column(dataset, params.get("lookup_column"))
        outcome = lookup(self.db, dataset, value, float(params.get("fuzzy_threshold", 85)), column)
        match_type, best = outcome.match_type, outcome.best

        stale = is_stale(dataset)
        out: dict[str, Any] = {
            "rule_id": rule["id"], "dataset_id": str(dataset.id), "dataset_name": dataset.name,
            "field": rule.get("field"), "query": outcome.query, "normalized": outcome.normalized,
            "match_type": match_type, "score": round(best.score, 1) if best else None,
            "matched_key": best.key if best else None, "row": best.row if best else None,
            "candidates": [c.as_dict() for c in outcome.candidates[:5]],
            "stale": stale, "days_since_update": round(days_since(dataset.updated_at), 1),
            "dataset_updated_at": dataset.updated_at.isoformat(), "latency_ms": round(outcome.latency_ms, 2),
        }
        if best is None:
            out["passed"] = False
            if match_type == "ambiguous":
                out["message"] = (f"{len(outcome.candidates)} records match '{outcome.query}' equally well "
                                  f"in '{dataset.name}' — pick the right one")
            else:
                out["message"] = rule.get("message") or f"'{outcome.query}' not found in '{dataset.name}'"
            return out

        cmp_ = params.get("compare") or {}
        if cmp_:
            col = resolve_column(dataset, cmp_["column"])
            if col is None:
                out["passed"] = False
                out["message"] = (f"Rule misconfigured: column '{cmp_['column']}' not found in '{dataset.name}' "
                                  f"(columns: {', '.join(c['name'] for c in dataset.columns_json)})")
                return out
            left = parse_number(values.get(cmp_["field"]))
            right = parse_number(best.row.get(col))
            tol = float(cmp_.get("tolerance") or 0)
            out["compare"] = {"field": cmp_["field"], "operator": cmp_["operator"], "column": col,
                              "left": left, "right": right, "tolerance": tol}
            if left is None or right is None:
                out["passed"] = False
                out["message"] = f"Cannot compare {cmp_['field']} with {dataset.name}.{col} (missing value)"
                return out
            if not _compare(cmp_["operator"], left, right, tol):
                out["passed"] = False
                out["message"] = (f"{cmp_['field']} {value_to_text(left)} violates {cmp_['operator']} "
                                  f"{col} {value_to_text(right)} for {best.key}")
                return out
        out["passed"] = True
        out["message"] = ""
        return out

    def compare_first_row_for_rule(
        self, rule: dict[str, Any], values: dict[str, Any], schema: list[dict[str, Any]]
    ) -> dict[str, Any]:
        started = time.perf_counter()
        params = rule.get("params") or {}
        dataset = self._dataset(params)
        name = params.get("dataset_name") or params.get("dataset_id")
        if dataset is None:
            return {
                "skipped": True,
                "dataset_name": name,
                "message": f"Reference dataset '{name}' is not uploaded yet — first-row comparison skipped",
            }
        first = get_first_row(self.db, dataset)
        if first is None:
            return {
                "skipped": True,
                "dataset_name": dataset.name,
                "message": f"Reference dataset '{dataset.name}' has no rows — comparison skipped",
            }
        first_key, first_row = first
        mappings = params.get("mappings") or []
        passed, comparisons, failed_fields, summary = compare_first_row_values(
            first_row=first_row,
            dataset_name=dataset.name,
            columns_json=dataset.columns_json,
            mappings=mappings,
            values=values,
            schema=schema,
        )
        latency = (time.perf_counter() - started) * 1000
        return {
            "rule_id": rule["id"],
            "dataset_id": str(dataset.id),
            "dataset_name": dataset.name,
            "field": rule.get("field") or (mappings[0]["field"] if mappings else ""),
            "query": first_key,
            "normalized": normalize_key(first_key),
            "match_type": "exact" if passed else "none",
            "mode": "first_row",
            "score": 100.0 if passed else 0.0,
            "matched_key": first_key,
            "row": first_row,
            "candidates": [],
            "comparisons": comparisons,
            "failed_fields": failed_fields,
            "stale": is_stale(dataset),
            "days_since_update": round(days_since(dataset.updated_at), 1),
            "dataset_updated_at": dataset.updated_at.isoformat(),
            "latency_ms": round(latency, 2),
            "passed": passed,
            "message": "" if passed else (summary or rule.get("message") or f"Extracted fields do not match row 1 of '{dataset.name}'"),
        }
