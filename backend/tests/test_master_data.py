"""Master data: European number cleaning, header normalisation, exact/fuzzy lookup, staleness."""
from __future__ import annotations

import io
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from openpyxl import Workbook

from app.models import Queue
from app.pipeline.master_data import (
    DbLookupProvider,
    MasterDataError,
    commit_dataset,
    lookup,
    parse_tabular,
    suggest_key_column,
)
from app.pipeline.normalize import normalize_header, normalize_key, parse_number


@pytest.mark.parametrize("raw,expected", [
    ("12 500,50", 12500.50),
    ("12 500,50", 12500.50),
    ("12 500,50 DA", 12500.50),
    ("1.250.000,00", 1250000.0),
    ("12,500.50", 12500.50),
    ("12500.50", 12500.50),
    ("1,500", 1500.0),
    ("0,5", 0.5),
    ("(1 200,00)", -1200.0),
    ("-45,10", -45.10),
    ("DZD 1 190 000,00", 1190000.0),
    (1190.5, 1190.5),
    ("", None),
    ("abc", None),
    (None, None),
])
def test_parse_number_european(raw, expected):
    assert parse_number(raw) == expected


def test_parse_number_with_column_hint():
    assert parse_number("12.500", decimal=",") == 12500.0
    assert parse_number("12.500", decimal=".") == 12.5


def test_normalize_header_and_key():
    assert normalize_header("  Montant TTC (DA) ", 0) == "montant_ttc_da"
    assert normalize_header("N° Fournisseur", 1) == "n_fournisseur"
    assert normalize_header("", 4) == "column_5"
    assert normalize_key(" 000 216-012 345/678 ") == "000216012345678"
    assert normalize_key("Sarl El-Baraka Équipements") == "sarlelbarakaequipements"


CSV = (
    "NIF;Raison Sociale ; Montant Approuvé ;Statut\n"
    "000216012345678; SARL El Baraka  ;12 500,50;active\n"
    "000316098765432;EURL Atlas Distribution;1.250.000,00;active\n"
    ";Missing key;1,00;inactive\n"
).encode("utf-8")


def test_parse_csv_cleans_numbers_and_keeps_identifiers():
    table = parse_tabular("vendors.csv", CSV)
    names = [c["name"] for c in table.columns]
    assert names == ["nif", "raison_sociale", "montant_approuve", "statut"]
    types = {c["name"]: c["type"] for c in table.columns}
    assert types["nif"] == "string" and types["montant_approuve"] == "number"
    row = table.rows[0]
    assert row["nif"] == "000216012345678"  # leading zeros preserved
    assert row["raison_sociale"] == "SARL El Baraka"  # trimmed + collapsed
    assert row["montant_approuve"] == 12500.50
    assert table.rows[1]["montant_approuve"] == 1250000.0
    assert suggest_key_column(table) == "nif"


def test_parse_xlsx_and_row_limit():
    wb = Workbook()
    ws = wb.active
    ws.append(["PO Number", "Approved Total", "Vendor NIF"])
    ws.append(["PO-2026-0001", "119 000,00", "000216012345678"])
    ws.append(["PO-2026-0002", 50000.5, "000316098765432"])
    buf = io.BytesIO()
    wb.save(buf)
    table = parse_tabular("open_pos.xlsx", buf.getvalue())
    assert [c["name"] for c in table.columns] == ["po_number", "approved_total", "vendor_nif"]
    assert table.rows[0]["approved_total"] == 119000.0
    assert table.rows[1]["approved_total"] == 50000.5
    with pytest.raises(MasterDataError):
        parse_tabular("open_pos.xlsx", buf.getvalue(), max_rows=1)
    with pytest.raises(MasterDataError):
        parse_tabular("data.json", b"{}")


# ---------------------------------------------------------------- DB-backed lookup
def _queue(db) -> Queue:
    q = Queue(id=uuid.uuid4(), name="t", description="", schema_json=[], rules_json=[])
    db.add(q)
    db.flush()
    return q


def _vendors_csv(n_extra: int = 0) -> bytes:
    lines = ["nif,name,approved_total",
             "000216012345678,SARL El Baraka,12500.50",
             "000316098765432,EURL Atlas Distribution,1250000",
             "001516077712345,SPA Soummam,90000"]
    lines += [f"0099{i:011d},Vendor {i},{i}" for i in range(n_extra)]
    return ("\n".join(lines) + "\n").encode()


def test_exact_and_fuzzy_lookup(db):
    q = _queue(db)
    stats = commit_dataset(db, queue_id=q.id, table=parse_tabular("v.csv", _vendors_csv(200)),
                           name="active_vendors", key_column="nif", mode="replace")
    ds = stats.dataset
    assert ds.row_count == 203 and stats.inserted == 203

    exact = lookup(db, ds, "000 216 012 345 678")
    assert exact.match_type == "exact" and exact.best.row["name"] == "SARL El Baraka"

    fuzzy = lookup(db, ds, "00021601234567", threshold=85)  # one digit dropped by OCR
    assert fuzzy.match_type == "fuzzy" and fuzzy.best.key == "000216012345678"
    assert 85 <= fuzzy.best.score < 100

    none = lookup(db, ds, "777777777777777", threshold=85)
    assert none.match_type == "none" and none.best is None


def test_ambiguous_candidates(db):
    q = _queue(db)
    csv = b"po_number,approved_total\nPO-2026-0011,100\nPO-2026-0012,200\nPO-2026-0013,300\n"
    ds = commit_dataset(db, queue_id=q.id, table=parse_tabular("p.csv", csv), name="open_pos",
                        key_column="po_number", mode="replace").dataset
    out = lookup(db, ds, "PO-2026-001", threshold=85)
    assert out.match_type == "ambiguous" and 2 <= len(out.candidates) <= 5


def test_upsert_by_key(db):
    q = _queue(db)
    ds = commit_dataset(db, queue_id=q.id, table=parse_tabular("v.csv", _vendors_csv()),
                        name="active_vendors", key_column="nif", mode="replace").dataset
    upd = parse_tabular("v2.csv", b"nif,name,approved_total\n000216012345678,SARL El Baraka NEW,1\n"
                                  b"002016011122233,New Vendor,5\n")
    stats = commit_dataset(db, queue_id=q.id, table=upd, name="active_vendors", key_column="nif",
                           mode="upsert", dataset_id=ds.id)
    assert (stats.inserted, stats.updated) == (1, 1)
    assert stats.dataset.row_count == 4
    assert lookup(db, stats.dataset, "000216012345678").best.row["name"] == "SARL El Baraka NEW"


def test_lookup_provider_compare_and_staleness(db):
    q = _queue(db)
    ds = commit_dataset(db, queue_id=q.id, table=parse_tabular(
        "p.csv", b"po_number,approved_total\nPO-2026-0001,119000\n"), name="open_pos",
        key_column="po_number", mode="replace").dataset
    provider = DbLookupProvider(db, q.id)
    rule = {"id": "po", "field": "po_number", "message": "PO problem",
            "params": {"dataset_name": "open_pos", "fuzzy_threshold": 90,
                       "compare": {"field": "amount_ttc", "operator": "<=", "column": "approved_total",
                                   "tolerance": 1.0}}}
    ok = provider.lookup_for_rule(rule, "PO-2026-0001", {"amount_ttc": 119000.5})
    assert ok["passed"] and ok["match_type"] == "exact" and not ok["stale"]
    over = provider.lookup_for_rule(rule, "PO-2026-0001", {"amount_ttc": 125000.0})
    assert not over["passed"] and "approved_total" in over["message"]

    ds.updated_at = datetime.now(timezone.utc) - timedelta(days=10)
    db.flush()
    stale = DbLookupProvider(db, q.id).lookup_for_rule(rule, "PO-2026-0001", {"amount_ttc": 1.0})
    assert stale["stale"] and stale["days_since_update"] >= 10

    missing = DbLookupProvider(db, q.id).lookup_for_rule(
        {**rule, "params": {"dataset_name": "nope"}}, "x", {})
    assert missing["skipped"]


@pytest.mark.parametrize("raw", ["2026-10-05", "05/10/2026", "16/00-0123456B12", "12 - 5"])
def test_dates_and_codes_are_not_numbers(raw):
    assert parse_number(raw) is None


def test_iso_date_column_stays_text():
    table = parse_tabular("p.csv", b"po_number;issue_date;total\nPO-1;2026-10-05;1 200,50\nPO-2;2026-11-01;300\n")
    types = {c["name"]: c["type"] for c in table.columns}
    assert types == {"po_number": "string", "issue_date": "string", "total": "number"}
    assert table.rows[0]["issue_date"] == "2026-10-05" and table.rows[0]["total"] == 1200.5


def test_compare_column_resolves_header_suffix(db):
    q = _queue(db)
    commit_dataset(db, queue_id=q.id, table=parse_tabular(
        "p.csv", "PO Number;Approved Total (DA)\nPO-2026-0001;119 000,00\n".encode()), name="open_pos",
        key_column="po_number", mode="replace")
    rule = {"id": "po", "field": "po_number", "params": {"dataset_name": "open_pos", "compare": {
        "field": "amount_ttc", "operator": "<=", "column": "approved_total", "tolerance": 1.0}}}
    ok = DbLookupProvider(db, q.id).lookup_for_rule(rule, "PO-2026-0001", {"amount_ttc": 119000.0})
    assert ok["passed"] and ok["compare"]["column"] == "approved_total_da"
    bad_rule = {**rule, "params": {**rule["params"], "compare": {**rule["params"]["compare"], "column": "nope"}}}
    bad = DbLookupProvider(db, q.id).lookup_for_rule(bad_rule, "PO-2026-0001", {"amount_ttc": 1.0})
    assert not bad["passed"] and "not found" in bad["message"]


def test_first_row_compare_uses_uploaded_first_row_order(db):
    from app.pipeline.master_data import get_first_row

    q = _queue(db)
    # Row 1 has key ZZZ-001 (alphabetically AFTER AAA-002) to verify insertion order, not sorted key order
    csv_bytes = (
        "PO Number;Supplier NIF;Approved Total (DA)\n"
        "ZZZ-001;000216012345678;119 000,00\n"
        "AAA-002;999999999999999;50 000,00\n"
    ).encode()
    stats = commit_dataset(
        db,
        queue_id=q.id,
        table=parse_tabular("client.csv", csv_bytes),
        name="client_ref",
        key_column="po_number",
        mode="replace",
    )
    first = get_first_row(db, stats.dataset)
    assert first is not None and first[0] == "ZZZ-001"
    assert first[1]["supplier_nif"] == "000216012345678"

    schema = [
        {"name": "po_number", "label": "PO number", "type": "string"},
        {"name": "supplier_nif", "label": "Supplier NIF", "type": "string"},
        {"name": "amount_ttc", "label": "Total TTC", "type": "number"},
    ]
    rule = {
        "id": "cmp_client",
        "type": "dataset_row_compare",
        "params": {
            "dataset_name": "client_ref",
            "mappings": [
                {"field": "po_number", "column": "po_number", "operator": "=="},
                {"field": "supplier_nif", "column": "supplier_nif", "operator": "=="},
                {"field": "amount_ttc", "column": "approved_total", "operator": "<=", "tolerance": 1.0},
            ],
        },
    }
    provider = DbLookupProvider(db, q.id)
    ok = provider.compare_first_row_for_rule(
        rule,
        {"po_number": "ZZZ-001", "supplier_nif": "000216012345678", "amount_ttc": 119000.5},
        schema,
    )
    assert ok["passed"] is True and ok["failed_fields"] == []

    bad = provider.compare_first_row_for_rule(
        rule,
        {"po_number": "AAA-002", "supplier_nif": "000216012345678", "amount_ttc": 200000.0},
        schema,
    )
    assert bad["passed"] is False and set(bad["failed_fields"]) == {"po_number", "amount_ttc"}
