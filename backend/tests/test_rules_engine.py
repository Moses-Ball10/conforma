"""Deterministic rules engine: jsonLogic math, regex, dates, sandboxing, routing."""
from __future__ import annotations

from datetime import date

import json_logic
import pytest

from app.pipeline.router import compute_status
from app.pipeline.rules_engine import (
    RuleConfigError,
    RuleContext,
    blocking_errors,
    compile_expression,
    evaluate_logic,
    evaluate_rules,
    failed,
    prepare_rules,
    validate_logic,
)
from app.presets import get_preset

SCHEMA = [
    {"name": "supplier_nif", "label": "NIF", "type": "string"},
    {"name": "invoice_date", "label": "Date", "type": "string"},
    {"name": "amount_ht", "label": "HT", "type": "number"},
    {"name": "amount_tva", "label": "TVA", "type": "number"},
    {"name": "amount_ttc", "label": "TTC", "type": "number"},
    {"name": "has_stamp", "label": "Stamp", "type": "boolean"},
]
FIELDS = {f["name"] for f in SCHEMA}


def ctx(values, **kw):
    return RuleContext(schema=SCHEMA, values=values, today=date(2026, 12, 4), **kw)


def rules(*raw):
    prepared, errors = prepare_rules(list(raw), SCHEMA)
    assert errors == []
    return prepared


# ---------------------------------------------------------------- formula math
def test_ht_plus_tva_equals_ttc_within_tolerance():
    logic = compile_expression("abs(amount_ht + amount_tva - amount_ttc) <= 1.0", FIELDS)
    assert evaluate_logic(logic, {"amount_ht": 1000.0, "amount_tva": 190.0, "amount_ttc": 1190.0}) is True
    assert evaluate_logic(logic, {"amount_ht": 1000.0, "amount_tva": 190.0, "amount_ttc": 1190.9}) is True
    assert evaluate_logic(logic, {"amount_ht": 1000.0, "amount_tva": 190.0, "amount_ttc": 1189.5}) is True
    assert evaluate_logic(logic, {"amount_ht": 1000.0, "amount_tva": 190.0, "amount_ttc": 1200.0}) is False
    assert evaluate_logic(logic, {"amount_ht": 1000.0, "amount_tva": 190.0, "amount_ttc": 1180.0}) is False


def test_tva_rate_expression_with_or_and_percent():
    logic = compile_expression(
        "abs(amount_tva - amount_ht * 0.19) <= 1 or abs(amount_tva - amount_ht * 0.09) <= 1", FIELDS)
    assert evaluate_logic(logic, {"amount_ht": 1000.0, "amount_tva": 190.0}) is True
    assert evaluate_logic(logic, {"amount_ht": 1000.0, "amount_tva": 90.0}) is True
    assert evaluate_logic(logic, {"amount_ht": 1000.0, "amount_tva": 150.0}) is False


def test_chained_comparison_and_minmax():
    logic = compile_expression("0 < amount_ttc <= max(amount_ht, 5000)", FIELDS)
    assert evaluate_logic(logic, {"amount_ttc": 10.0, "amount_ht": 1.0}) is True
    assert evaluate_logic(logic, {"amount_ttc": 6000.0, "amount_ht": 1.0}) is False


def test_formula_rule_fail_and_missing_values():
    r = rules({"id": "math", "type": "formula", "severity": "error", "automation_blocker": True,
               "message": "HT + TVA != TTC",
               "params": {"expression": "abs(amount_ht + amount_tva - amount_ttc) <= 1.0"}})
    ok = evaluate_rules(r, ctx({"amount_ht": 100.0, "amount_tva": 19.0, "amount_ttc": 119.0})).results
    assert ok[0]["passed"] is True
    bad = evaluate_rules(r, ctx({"amount_ht": 100.0, "amount_tva": 19.0, "amount_ttc": 150.0})).results
    assert bad[0]["passed"] is False and bad[0]["message"] == "HT + TVA != TTC"
    assert set(bad[0]["fields"]) == {"amount_ht", "amount_tva", "amount_ttc"}
    missing = evaluate_rules(r, ctx({"amount_ht": 100.0, "amount_tva": None, "amount_ttc": 119.0})).results
    assert missing[0]["passed"] is False and "TVA" in missing[0]["message"]


# ---------------------------------------------------------------- sandboxing
@pytest.mark.parametrize("expr", [
    "__import__('os').system('id')",
    "amount_ht.__class__",
    "(lambda x: x)(1)",
    "[x for x in amount_ht]",
    "unknown_field > 1",
    "open('/etc/passwd')",
    "amount_ht if amount_tva else 0",
])
def test_compile_expression_rejects_unsafe_input(expr):
    with pytest.raises(RuleConfigError):
        compile_expression(expr, FIELDS)


def test_method_operator_removed_and_disallowed():
    assert "method" not in json_logic.operations
    with pytest.raises(RuleConfigError):
        validate_logic({"method": ["abc", "upper"]}, FIELDS)
    with pytest.raises(RuleConfigError):
        validate_logic({"var": "secret"}, FIELDS)


# ---------------------------------------------------------------- regex / required / equals / dates
def test_regex_nif_fifteen_digits():
    r = rules({"id": "nif", "type": "regex", "field": "supplier_nif", "severity": "error",
               "params": {"pattern": r"^\d{15}$", "ignore_whitespace": True}})
    assert evaluate_rules(r, ctx({"supplier_nif": "000216012345678"})).results[0]["passed"]
    assert evaluate_rules(r, ctx({"supplier_nif": "000 216 012 345 678"})).results[0]["passed"]
    assert not evaluate_rules(r, ctx({"supplier_nif": "00021601234567"})).results[0]["passed"]
    assert not evaluate_rules(r, ctx({"supplier_nif": "00021601234567X"})).results[0]["passed"]
    skipped = evaluate_rules(r, ctx({"supplier_nif": None})).results[0]
    assert skipped["skipped"] and skipped["passed"]


def test_required_and_equals_boolean():
    r = rules({"id": "req", "type": "required", "field": "supplier_nif", "severity": "error"},
              {"id": "stamp", "type": "equals", "field": "has_stamp", "severity": "warning",
               "params": {"value": True}})
    res = evaluate_rules(r, ctx({"supplier_nif": "  ", "has_stamp": False})).results
    assert [x["passed"] for x in res] == [False, False]
    res = evaluate_rules(r, ctx({"supplier_nif": "1", "has_stamp": True})).results
    assert all(x["passed"] for x in res)


def test_date_window_future_and_age():
    r = rules({"id": "nf", "type": "date_window", "field": "invoice_date", "severity": "error",
               "params": {"not_future": True}},
              {"id": "age", "type": "date_window", "field": "invoice_date", "severity": "warning",
               "params": {"not_future": False, "max_age_days": 30}})
    res = evaluate_rules(r, ctx({"invoice_date": "2026-11-20"})).results
    assert [x["passed"] for x in res] == [True, True]
    res = evaluate_rules(r, ctx({"invoice_date": "05/12/2026"})).results  # day-first: 5 Dec 2026
    assert res[0]["passed"] is False
    res = evaluate_rules(r, ctx({"invoice_date": "12 mars 2026"})).results
    assert res[0]["passed"] is True and res[1]["passed"] is False
    res = evaluate_rules(r, ctx({"invoice_date": "not a date"})).results
    assert res[0]["passed"] is False


# ---------------------------------------------------------------- confidence + routing
def test_confidence_gating_routes_to_review():
    r = rules({"id": "req", "type": "required", "field": "supplier_nif", "severity": "error"})
    c = ctx({"supplier_nif": "000216012345678"}, confidences={"supplier_nif": 0.42}, min_confidence=0.85)
    res = evaluate_rules(r, c).results
    low = [x for x in res if x["type"] == "confidence"]
    assert low and low[0]["automation_blocker"] and low[0]["severity"] == "warning"
    assert compute_status(res) == "NEEDS_REVIEW"
    assert blocking_errors(res) == []  # low confidence never locks Confirm
    c.human_fields = {"supplier_nif"}
    assert compute_status(evaluate_rules(r, c).results) == "APPROVED"


def test_error_and_blocker_routing():
    r = rules({"id": "w", "type": "equals", "field": "has_stamp", "severity": "warning",
               "automation_blocker": False, "params": {"value": True}})
    res = evaluate_rules(r, ctx({"has_stamp": False})).results
    assert failed(res) and compute_status(res) == "APPROVED"  # plain warning stays straight-through
    r[0]["automation_blocker"] = True
    assert compute_status(evaluate_rules(r, ctx({"has_stamp": False})).results) == "NEEDS_REVIEW"


def test_algerian_pack_is_valid():
    preset = get_preset("algerian_invoice")
    prepared, errors = prepare_rules(preset["rules"], preset["schema"])
    assert errors == []
    assert all("logic" in r["params"] for r in prepared if r["type"] == "formula")


def test_dataset_row_compare_validation_and_evaluation():
    from app.pipeline.master_data import compare_first_row_values

    first_row = {
        "client_nif": "000216012345678",
        "max_ttc": 1200.0,
        "stamp_required": "true",
    }
    cols = [
        {"name": "client_nif", "type": "string"},
        {"name": "max_ttc", "type": "number"},
        {"name": "stamp_required", "type": "string"},
    ]

    class StubProvider:
        def lookup_for_rule(self, rule, value, values):
            return {"skipped": True}

        def compare_first_row_for_rule(self, rule, values, schema):
            ok, comps, failed_fields, summary = compare_first_row_values(
                first_row=first_row,
                dataset_name="client_data",
                columns_json=cols,
                mappings=rule["params"]["mappings"],
                values=values,
                schema=schema,
            )
            return {
                "rule_id": rule["id"],
                "dataset_name": "client_data",
                "mode": "first_row",
                "passed": ok,
                "comparisons": comps,
                "failed_fields": failed_fields,
                "message": summary,
                "row": first_row,
                "stale": False,
            }

    r = rules({
        "id": "cmp_row1",
        "type": "dataset_row_compare",
        "severity": "error",
        "automation_blocker": True,
        "params": {
            "dataset_name": "client_data",
            "mappings": [
                {"field": "supplier_nif", "column": "client_nif", "operator": "=="},
                {"field": "amount_ttc", "column": "max_ttc", "operator": "<=", "tolerance": 1.0},
                {"field": "has_stamp", "column": "stamp_required", "operator": "=="},
            ],
        },
    })
    assert r[0]["params"]["fields"] == ["supplier_nif", "amount_ttc", "has_stamp"]

    # All 3 match Row 1
    ok_eval = evaluate_rules(
        r,
        ctx({"supplier_nif": "000216012345678", "amount_ttc": 1200.5, "has_stamp": True}, lookup=StubProvider()),
    )
    assert ok_eval.results[0]["passed"] is True
    assert ok_eval.lookups["cmp_row1"]["passed"] is True

    # Only amount_ttc fails -> only amount_ttc is flagged in fields
    bad_eval = evaluate_rules(
        r,
        ctx({"supplier_nif": "000216012345678", "amount_ttc": 1500.0, "has_stamp": True}, lookup=StubProvider()),
    )
    assert bad_eval.results[0]["passed"] is False
    assert bad_eval.results[0]["fields"] == ["amount_ttc"]
    assert "max_ttc" in bad_eval.results[0]["message"]

    # Bad config rejected
    _, bad_errs = prepare_rules([
        {"id": "no_ds", "type": "dataset_row_compare", "params": {"mappings": [{"field": "supplier_nif", "column": "a"}]}},
        {"id": "no_map", "type": "dataset_row_compare", "params": {"dataset_name": "client_data", "mappings": []}},
        {"id": "bad_op", "type": "dataset_row_compare", "params": {"dataset_name": "client_data", "mappings": [{"field": "supplier_nif", "column": "a", "operator": "~="}]}},
    ], SCHEMA)
    assert len(bad_errs) == 3


def test_prepare_rules_reports_bad_config():
    _, errors = prepare_rules([
        {"id": "a", "type": "regex", "field": "supplier_nif", "params": {"pattern": "(["}},
        {"id": "b", "type": "required", "field": "nope"},
        {"id": "c", "type": "formula", "params": {"expression": "amount_ht +"}},
    ], SCHEMA)
    assert len(errors) == 3
