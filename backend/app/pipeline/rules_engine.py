"""Stage 4 — deterministic, data-driven validation.

Everything in `evaluate_rules` is plain Python driven by the queue's JSONB
rules: required / regex / equals / date_window / formula / csv_lookup /
dataset_row_compare, plus confidence gating and pre-flight system checks.
The AI never takes part here: it only reads the page (Stage 3).  Every
pass/fail decision is made by these rules, and a field edit re-validates in
milliseconds.

Formulas are evaluated with json-logic-qubit after a strict operator
allowlist check; they are authored as safe infix expressions
(`abs(amount_ht + amount_tva - amount_ttc) <= 1.0`) that are compiled to
JsonLogic by walking a restricted Python AST.  `eval()` is never used.
"""
from __future__ import annotations

import ast
import copy
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Protocol

import json_logic
from json_logic import jsonLogic

from .normalize import parse_date, value_to_text

# ---------------------------------------------------------------------------
# JsonLogic sandbox: the library ships a `method` operator that performs
# getattr() on arbitrary objects; remove it from every dispatch table.
# ---------------------------------------------------------------------------
for _table_name in ("_common_operations", "_custom_operations", "operations"):
    _table = getattr(json_logic, _table_name, None)
    if isinstance(_table, dict):
        _table.pop("method", None)

ALLOWED_LOGIC_OPS = {
    "var", "missing", "==", "!=", "===", "!==", ">", ">=", "<", "<=", "!", "!!",
    "and", "or", "if", "?:", "+", "-", "*", "/", "%", "min", "max", "in", "cat",
}
MAX_LOGIC_DEPTH = 32
MAX_LOGIC_NODES = 400


class RuleConfigError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Safe infix expression -> JsonLogic compiler
# ---------------------------------------------------------------------------
_BINOPS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.Mod: "%"}
_CMPOPS = {ast.Eq: "==", ast.NotEq: "!=", ast.Lt: "<", ast.LtE: "<=", ast.Gt: ">", ast.GtE: ">="}


def compile_expression(expression: str, allowed_fields: set[str]) -> dict[str, Any]:
    """Compile a restricted infix expression to JsonLogic.

    Supported: numbers, field names, + - * / %, unary -, comparisons (chained
    too), and/or/not, parentheses, abs(), min(), max().
    """
    expr = expression.strip()
    if not expr or len(expr) > 500:
        raise RuleConfigError("expression must be 1-500 characters")
    expr = re.sub(r"(?<![<>=!])=(?!=)", "==", expr)  # tolerate single '=' as equality
    expr = expr.replace("&&", " and ").replace("||", " or ")
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as exc:
        raise RuleConfigError(f"invalid expression syntax: {exc.msg}") from None

    def conv(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return conv(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (int, float, bool, str)) or node.value is None:
                return node.value
            raise RuleConfigError("unsupported constant")
        if isinstance(node, ast.Name):
            if node.id in ("true", "True"):
                return True
            if node.id in ("false", "False"):
                return False
            if node.id not in allowed_fields:
                raise RuleConfigError(f"unknown field '{node.id}'")
            return {"var": node.id}
        if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            return {_BINOPS[type(node.op)]: [conv(node.left), conv(node.right)]}
        if isinstance(node, ast.UnaryOp):
            if isinstance(node.op, ast.USub):
                return {"-": [conv(node.operand)]}
            if isinstance(node.op, ast.UAdd):
                return conv(node.operand)
            if isinstance(node.op, ast.Not):
                return {"!": [conv(node.operand)]}
        if isinstance(node, ast.BoolOp):
            op = "and" if isinstance(node.op, ast.And) else "or"
            return {op: [conv(v) for v in node.values]}
        if isinstance(node, ast.Compare):
            left = conv(node.left)
            parts = []
            for op, right_node in zip(node.ops, node.comparators):
                if type(op) not in _CMPOPS:
                    raise RuleConfigError("unsupported comparison operator")
                right = conv(right_node)
                parts.append({_CMPOPS[type(op)]: [left, right]})
                left = right
            return parts[0] if len(parts) == 1 else {"and": parts}
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
            name = node.func.id
            args = [conv(a) for a in node.args]
            if name == "abs" and len(args) == 1:
                x = args[0]
                return {"if": [{"<": [x, 0]}, {"-": [x]}, x]}
            if name in ("min", "max") and len(args) >= 2:
                return {name: args}
            raise RuleConfigError(f"unsupported function '{name}'")
        raise RuleConfigError(f"unsupported syntax: {type(node).__name__}")

    logic = conv(tree)
    validate_logic(logic, allowed_fields)
    return logic


def validate_logic(logic: Any, allowed_fields: set[str]) -> None:
    """Reject any JsonLogic tree using non-allowlisted operators or unknown vars."""
    counter = {"nodes": 0}

    def walk(node: Any, depth: int) -> None:
        counter["nodes"] += 1
        if depth > MAX_LOGIC_DEPTH or counter["nodes"] > MAX_LOGIC_NODES:
            raise RuleConfigError("formula is too large")
        if isinstance(node, list):
            for item in node:
                walk(item, depth + 1)
            return
        if isinstance(node, dict):
            if len(node) != 1:
                raise RuleConfigError("each JsonLogic object must have exactly one operator")
            op, args = next(iter(node.items()))
            if op not in ALLOWED_LOGIC_OPS:
                raise RuleConfigError(f"operator '{op}' is not allowed")
            if op == "var":
                name = args[0] if isinstance(args, list) and args else args
                if not isinstance(name, str) or name not in allowed_fields:
                    raise RuleConfigError(f"unknown field '{name}' in formula")
                return
            walk(args, depth + 1)
            return
        if node is None or isinstance(node, (bool, int, float, str)):
            return
        raise RuleConfigError("unsupported value in formula")

    walk(logic, 0)


def logic_vars(logic: Any) -> list[str]:
    found: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            for op, args in node.items():
                if op == "var":
                    name = args[0] if isinstance(args, list) and args else args
                    if isinstance(name, str) and name not in found:
                        found.append(name)
                else:
                    walk(args)

    walk(logic)
    return found


# ---------------------------------------------------------------------------
# Rule configuration validation (save time)
# ---------------------------------------------------------------------------
def prepare_rules(rules: list[dict[str, Any]], schema: list[dict[str, Any]]) -> tuple[list[dict], list[str]]:
    """Validate rules against the schema; compile formula expressions.

    Returns (prepared_rules, errors).  Errors are human-readable and keyed by rule id.
    """
    field_types = {f["name"]: f.get("type", "string") for f in schema}
    allowed = set(field_types)
    prepared: list[dict] = []
    errors: list[str] = []
    seen: set[str] = set()
    for raw in rules:
        rule = copy.deepcopy(raw)
        if rule.get("params") is None:
            rule["params"] = {}
        rule.setdefault("enabled", True)
        rule.setdefault("automation_blocker", False)
        rid = rule.get("id", "?")
        if rid in seen:
            errors.append(f"{rid}: duplicate rule id")
        seen.add(rid)
        try:
            _validate_one(rule, field_types, allowed)
        except RuleConfigError as exc:
            errors.append(f"{rid}: {exc}")
        prepared.append(rule)
    return prepared, errors


RULE_TYPES = ("required", "regex", "equals", "date_window", "formula", "csv_lookup", "dataset_row_compare")


def _validate_one(rule: dict, field_types: dict[str, str], allowed: set[str]) -> None:
    rtype, fname, params = rule["type"], rule.get("field"), rule["params"]
    if rtype not in RULE_TYPES:
        raise RuleConfigError(f"unknown rule type '{rtype}'")
    if rtype == "dataset_row_compare":
        if not params.get("dataset_id") and not params.get("dataset_name"):
            raise RuleConfigError("dataset_row_compare needs 'dataset_id' or 'dataset_name'")
        mappings = params.get("mappings")
        if not isinstance(mappings, list) or not mappings:
            raise RuleConfigError("dataset_row_compare needs at least one field mapping")
        mapped_fields: list[str] = []
        for idx, m in enumerate(mappings, start=1):
            if not isinstance(m, dict):
                raise RuleConfigError(f"mapping #{idx} must be an object")
            mf = m.get("field")
            mc = m.get("column")
            op = m.get("operator", "==")
            if mf not in allowed:
                raise RuleConfigError(f"mapping #{idx}: field '{mf}' is not in the queue schema")
            if not isinstance(mc, str) or not mc.strip():
                raise RuleConfigError(f"mapping #{idx}: dataset column is required")
            if op not in ("==", "!=", "<=", "<", ">=", ">", "contains"):
                raise RuleConfigError(f"mapping #{idx}: unsupported operator '{op}'")
            if mf not in mapped_fields:
                mapped_fields.append(mf)
        params["fields"] = mapped_fields
        rule["field"] = mapped_fields[0] if len(mapped_fields) == 1 else None
        return
    if rtype != "formula" and fname not in allowed:
        raise RuleConfigError(f"field '{fname}' is not in the queue schema")
    if rtype == "regex":
        pattern = params.get("pattern")
        if not isinstance(pattern, str) or not pattern:
            raise RuleConfigError("regex rule needs a 'pattern'")
        try:
            re.compile(pattern)
        except re.error as exc:
            raise RuleConfigError(f"invalid regex: {exc}") from None
    elif rtype == "equals":
        if "value" not in params and "other_field" not in params:
            raise RuleConfigError("equals rule needs 'value' or 'other_field'")
        if "other_field" in params and params["other_field"] not in allowed:
            raise RuleConfigError(f"unknown other_field '{params['other_field']}'")
    elif rtype == "date_window":
        for key in ("max_age_days", "max_future_days"):
            if params.get(key) is not None and (not isinstance(params[key], int) or params[key] < 0):
                raise RuleConfigError(f"'{key}' must be a non-negative integer")
    elif rtype == "formula":
        if params.get("expression"):
            params["logic"] = compile_expression(str(params["expression"]), allowed)
        elif params.get("logic") is not None:
            validate_logic(params["logic"], allowed)
        else:
            raise RuleConfigError("formula rule needs an 'expression' or 'logic'")
        vars_ = logic_vars(params["logic"])
        params["fields"] = [f for f in (params.get("fields") or vars_) if f in allowed] or vars_
        if fname and fname not in allowed:
            raise RuleConfigError(f"field '{fname}' is not in the queue schema")
        if not fname and params["fields"]:
            rule["field"] = params["fields"][-1]
    elif rtype == "csv_lookup":
        if not params.get("dataset_id") and not params.get("dataset_name"):
            raise RuleConfigError("csv_lookup needs 'dataset_id' or 'dataset_name'")
        thr = params.get("fuzzy_threshold", 85)
        if not isinstance(thr, (int, float)) or not 50 <= thr <= 100:
            raise RuleConfigError("fuzzy_threshold must be between 50 and 100")
        cmp_ = params.get("compare")
        if cmp_:
            if cmp_.get("field") not in allowed:
                raise RuleConfigError("compare.field must be a schema field")
            if cmp_.get("operator") not in ("<", "<=", ">", ">=", "==", "!="):
                raise RuleConfigError("compare.operator must be one of < <= > >= == !=")
            if not cmp_.get("column"):
                raise RuleConfigError("compare.column is required")


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------
class LookupProvider(Protocol):
    def lookup_for_rule(
        self, rule: dict[str, Any], value: Any, values: dict[str, Any]
    ) -> dict[str, Any]: ...

    def compare_first_row_for_rule(
        self, rule: dict[str, Any], values: dict[str, Any], schema: list[dict[str, Any]]
    ) -> dict[str, Any]: ...


@dataclass
class RuleContext:
    schema: list[dict[str, Any]]
    values: dict[str, Any]
    confidences: dict[str, float | None] = field(default_factory=dict)
    human_fields: set[str] = field(default_factory=set)
    min_confidence: float = 0.85
    preflight: dict[str, Any] = field(default_factory=dict)
    previous_results: list[dict[str, Any]] = field(default_factory=list)
    lookup: LookupProvider | None = None
    system_results: list[dict[str, Any]] = field(default_factory=list)
    today: date = field(default_factory=date.today)


@dataclass
class EvaluationResult:
    results: list[dict[str, Any]]
    lookups: dict[str, Any]


def _label(ctx: RuleContext, name: str | None) -> str:
    for f in ctx.schema:
        if f["name"] == name:
            return f.get("label") or name
    return name or ""


def _is_empty(v: Any) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


def _result(rule: dict, passed: bool, message: str = "", *, skipped: bool = False,
            details: dict | None = None, fields: list[str] | None = None, source: str = "rule") -> dict:
    return {
        "rule_id": rule["id"],
        "type": rule["type"],
        "field": rule.get("field"),
        "fields": fields if fields is not None else ([rule["field"]] if rule.get("field") else []),
        "passed": passed,
        "skipped": skipped,
        "severity": rule.get("severity", "error"),
        "automation_blocker": bool(rule.get("automation_blocker", False)),
        "message": "" if passed and not skipped else (message or rule.get("message") or rule.get("description", "")),
        "description": rule.get("description") or rule.get("message", ""),
        "details": details or {},
        "source": source,
    }


def _eval_required(rule: dict, ctx: RuleContext) -> dict:
    v = ctx.values.get(rule["field"])
    return _result(rule, not _is_empty(v), rule.get("message") or f"{_label(ctx, rule['field'])} is required")


def _eval_regex(rule: dict, ctx: RuleContext) -> dict:
    v = ctx.values.get(rule["field"])
    if _is_empty(v):
        return _result(rule, True, f"Skipped: {_label(ctx, rule['field'])} is empty", skipped=True)
    params = rule["params"]
    text = value_to_text(v) or ""
    text = text[:500]
    if params.get("ignore_whitespace"):
        text = re.sub(r"\s+", "", text)
    flags = re.IGNORECASE if params.get("case_insensitive") else 0
    ok = re.search(params["pattern"], text, flags) is not None
    return _result(rule, ok, details={"pattern": params["pattern"]})


def _eval_equals(rule: dict, ctx: RuleContext) -> dict:
    params = rule["params"]
    v = ctx.values.get(rule["field"])
    expected = ctx.values.get(params["other_field"]) if "other_field" in params else params.get("value")
    if v is None:
        return _result(rule, False, rule.get("message") or f"{_label(ctx, rule['field'])} has no value")
    if isinstance(expected, bool) or isinstance(v, bool):
        ok = bool(v) is bool(expected) if isinstance(v, bool) and isinstance(expected, bool) else False
    elif isinstance(v, (int, float)) and isinstance(expected, (int, float)):
        ok = abs(float(v) - float(expected)) <= float(params.get("tolerance", 1e-6))
    else:
        a, b = str(v).strip(), str(expected if expected is not None else "").strip()
        ok = a == b if params.get("case_sensitive") else a.casefold() == b.casefold()
    return _result(rule, ok)


def _eval_date_window(rule: dict, ctx: RuleContext) -> dict:
    params = rule["params"]
    raw = ctx.values.get(rule["field"])
    if _is_empty(raw):
        return _result(rule, True, f"Skipped: {_label(ctx, rule['field'])} is empty", skipped=True)
    d = parse_date(raw)
    if d is None:
        return _result(rule, False, f"{_label(ctx, rule['field'])} is not a readable date")
    today = ctx.today
    details = {"parsed_date": d.isoformat(), "today": today.isoformat()}
    future_allowance = int(params.get("max_future_days") or 0)
    if params.get("not_future", True) and d > today + timedelta(days=future_allowance):
        return _result(rule, False, rule.get("message") or f"{_label(ctx, rule['field'])} is in the future",
                       details=details)
    if params.get("max_age_days") is not None and (today - d).days > int(params["max_age_days"]):
        return _result(rule, False, rule.get("message")
                       or f"{_label(ctx, rule['field'])} is older than {params['max_age_days']} days",
                       details=details)
    for key, cmp in (("min_date", lambda x, y: x < y), ("max_date", lambda x, y: x > y)):
        bound = parse_date(params.get(key)) if params.get(key) else None
        if bound and cmp(d, bound):
            return _result(rule, False, rule.get("message") or f"{_label(ctx, rule['field'])} is outside the allowed window",
                           details=details)
    return _result(rule, True, details=details)


def evaluate_logic(logic: Any, data: dict[str, Any]) -> Any:
    return jsonLogic(logic, data)


def _eval_formula(rule: dict, ctx: RuleContext) -> dict:
    params = rule["params"]
    logic = params.get("logic")
    fields = params.get("fields") or logic_vars(logic)
    values = {name: ctx.values.get(name) for name in logic_vars(logic)}
    details = {"values": values, "expression": params.get("expression")}
    missing = [n for n, v in values.items() if v is None]
    if missing:
        labels = ", ".join(_label(ctx, m) for m in missing)
        return _result(rule, False, f"Cannot verify: {labels} missing", details=details, fields=fields)
    try:
        outcome = evaluate_logic(logic, values)
    except (TypeError, ValueError, ZeroDivisionError, ArithmeticError, KeyError):
        return _result(rule, False, "Formula could not be evaluated with these values", details=details, fields=fields)
    return _result(rule, bool(outcome), details=details, fields=fields)


def _eval_csv_lookup(rule: dict, ctx: RuleContext, lookups: dict[str, Any]) -> list[dict]:
    v = ctx.values.get(rule["field"])
    if _is_empty(v):
        return [_result(rule, True, f"Skipped: {_label(ctx, rule['field'])} is empty", skipped=True)]
    if ctx.lookup is None:
        return [_result(rule, True, "Skipped: master data unavailable", skipped=True)]
    outcome = ctx.lookup.lookup_for_rule(rule, v, ctx.values)
    if not outcome.get("skipped"):
        lookups[rule["id"]] = outcome
    results: list[dict] = []
    if outcome.get("skipped"):
        results.append(_result(rule, True, outcome.get("message", "Skipped"), skipped=True,
                               details={"dataset": outcome.get("dataset_name")}))
    else:
        ok = bool(outcome.get("passed"))
        fields = [rule["field"]]
        cmp_ = (rule["params"].get("compare") or {})
        if cmp_.get("field") and cmp_["field"] not in fields:
            fields.append(cmp_["field"])
        results.append(_result(rule, ok, outcome.get("message") or rule.get("message", ""), fields=fields,
                               details={"match_type": outcome.get("match_type"), "score": outcome.get("score"),
                                        "dataset": outcome.get("dataset_name")}))
    if outcome.get("stale"):
        stale_rule = {"id": f"{rule['id']}:stale", "type": "csv_lookup", "field": rule["field"],
                      "severity": "warning", "automation_blocker": False}
        results.append(_result(stale_rule, False,
                               f"Reference data '{outcome.get('dataset_name')}' was last updated "
                               f"{outcome.get('days_since_update', 0):.0f} days ago", source="system"))
    return results


def _eval_dataset_row_compare(rule: dict, ctx: RuleContext, lookups: dict[str, Any]) -> list[dict]:
    if ctx.lookup is None or not hasattr(ctx.lookup, "compare_first_row_for_rule"):
        return [_result(rule, True, "Skipped: client dataset unavailable", skipped=True)]
    outcome = ctx.lookup.compare_first_row_for_rule(rule, ctx.values, ctx.schema)
    if not outcome.get("skipped"):
        lookups[rule["id"]] = outcome
    results: list[dict] = []
    if outcome.get("skipped"):
        results.append(_result(rule, True, outcome.get("message", "Skipped"), skipped=True,
                               details={"dataset": outcome.get("dataset_name")}))
    else:
        ok = bool(outcome.get("passed"))
        mapped_fields = list(rule["params"].get("fields") or [])
        failed_fields = list(outcome.get("failed_fields") or [])
        fields = failed_fields if (not ok and failed_fields) else mapped_fields
        results.append(_result(
            rule,
            ok,
            outcome.get("message") or rule.get("message", ""),
            fields=fields,
            details={
                "dataset": outcome.get("dataset_name"),
                "comparisons": outcome.get("comparisons", []),
            },
        ))
    if outcome.get("stale"):
        stale_rule = {
            "id": f"{rule['id']}:stale",
            "type": "dataset_row_compare",
            "field": None,
            "severity": "warning",
            "automation_blocker": False,
        }
        results.append(_result(
            stale_rule,
            False,
            f"Reference data '{outcome.get('dataset_name')}' was last updated "
            f"{outcome.get('days_since_update', 0):.0f} days ago",
            source="system",
        ))
    return results


def confidence_results(ctx: RuleContext) -> list[dict]:
    out = []
    for f in ctx.schema:
        name = f["name"]
        conf = ctx.confidences.get(name)
        if name in ctx.human_fields or conf is None or _is_empty(ctx.values.get(name)):
            continue
        if conf < ctx.min_confidence:
            pseudo = {"id": f"confidence:{name}", "type": "confidence", "field": name,
                      "severity": "warning", "automation_blocker": True}
            out.append(_result(pseudo, False,
                               f"Low extraction confidence ({conf:.0%} < {ctx.min_confidence:.0%})",
                               details={"confidence": conf, "threshold": ctx.min_confidence},
                               source="confidence"))
    return out


def preflight_results(preflight: dict[str, Any]) -> list[dict]:
    out = []
    if preflight.get("duplicate_of"):
        rule = {"id": "system:duplicate", "type": "system", "field": None,
                "severity": "warning", "automation_blocker": True}
        out.append(_result(rule, False, "Identical file (same SHA-256) was already imported into this queue",
                           details={"duplicate_of": preflight["duplicate_of"]}, source="system"))
    meta = preflight.get("pdf_metadata") or {}
    if preflight.get("tamper_suspected"):
        rule = {"id": "system:tamper", "type": "system", "field": None,
                "severity": "warning", "automation_blocker": True}
        tools = ", ".join(meta.get("suspicious_tools") or []) or "an editing tool"
        out.append(_result(rule, False, f"File metadata indicates editing with {tools}",
                           details={"warnings": meta.get("warnings", [])}, source="system"))
    if preflight.get("extraction_error"):
        rule = {"id": "system:extraction", "type": "system", "field": None,
                "severity": "warning", "automation_blocker": True}
        out.append(_result(rule, False, preflight["extraction_error"], source="system"))
    return out


def evaluate_rules(rules: list[dict[str, Any]], ctx: RuleContext) -> EvaluationResult:
    lookups: dict[str, Any] = {}
    results: list[dict] = list(preflight_results(ctx.preflight)) + list(ctx.system_results)
    for rule in rules:
        if not rule.get("enabled", True):
            continue
        rtype = rule["type"]
        try:
            if rtype == "required":
                results.append(_eval_required(rule, ctx))
            elif rtype == "regex":
                results.append(_eval_regex(rule, ctx))
            elif rtype == "equals":
                results.append(_eval_equals(rule, ctx))
            elif rtype == "date_window":
                results.append(_eval_date_window(rule, ctx))
            elif rtype == "formula":
                results.append(_eval_formula(rule, ctx))
            elif rtype == "csv_lookup":
                results.extend(_eval_csv_lookup(rule, ctx, lookups))
            elif rtype == "dataset_row_compare":
                results.extend(_eval_dataset_row_compare(rule, ctx, lookups))
        except (KeyError, TypeError, re.error, RuleConfigError):
            results.append(_result(rule, False, "Rule is misconfigured and could not run", source="system"))
    results.extend(confidence_results(ctx))
    return EvaluationResult(results=results, lookups=lookups)


def failed(results: list[dict]) -> list[dict]:
    return [r for r in results if not r.get("passed") and not r.get("skipped")]


def blocking_errors(results: list[dict]) -> list[dict]:
    return [r for r in failed(results) if r.get("severity") == "error"]
