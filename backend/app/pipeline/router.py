"""Stage 5 — bounded self-repair (max 1 retry) and status routing."""
from __future__ import annotations

import copy
from typing import Any

from sqlalchemy.orm import Session

from ..audit import write_audit
from ..models import DocumentRun, Queue
from .extractor import BaseExtractor, finalize_field
from .master_data import DbLookupProvider
from .rules_engine import (
    EvaluationResult,
    RuleContext,
    blocking_errors,
    evaluate_rules,
    failed,
)

MAX_REPAIR_ATTEMPTS = 1
REPAIRABLE_TYPES = {"formula", "regex"}


def field_values(extracted: dict[str, Any]) -> dict[str, Any]:
    return {name: (f or {}).get("value") for name, f in extracted.items()}


def build_context(db: Session, run: DocumentRun, queue: Queue) -> RuleContext:
    """Rules see only what was read; every decision below is deterministic code."""
    extracted = dict(run.extracted_json or {})
    for f in queue.schema_json:
        extracted.setdefault(f["name"], {"value": None, "confidence": None, "source": "missing"})
    return RuleContext(
        schema=queue.schema_json,
        values=field_values(extracted),
        confidences={n: (f or {}).get("confidence") for n, f in extracted.items()},
        human_fields={n for n, f in extracted.items() if (f or {}).get("source") == "human"},
        min_confidence=queue.min_confidence,
        preflight=run.preflight_json or {},
        previous_results=run.rule_results_json or [],
        lookup=DbLookupProvider(db, queue.id),
    )


def validate_run(db: Session, run: DocumentRun, queue: Queue) -> EvaluationResult:
    return evaluate_rules(queue.rules_json, build_context(db, run, queue))


def compute_status(results: list[dict[str, Any]]) -> str:
    """NEEDS_REVIEW if any failed error, automation blocker or low-confidence field."""
    for r in failed(results):
        if r.get("severity") == "error" or r.get("automation_blocker") or r.get("type") == "confidence":
            return "NEEDS_REVIEW"
    return "APPROVED"


def blocking_messages(results: list[dict[str, Any]]) -> list[str]:
    return [r.get("message") or r.get("rule_id") for r in blocking_errors(results)]


def repair_candidates(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in failed(results) if r.get("type") in REPAIRABLE_TYPES and r.get("severity") == "error"]


def self_repair(
    db: Session,
    run: DocumentRun,
    queue: Queue,
    evaluation: EvaluationResult,
    *,
    extractor: BaseExtractor,
    page_images: list[bytes],
) -> EvaluationResult:
    """If a formula/regex error failed, ask the model ONCE to re-read those fields, then re-validate.

    The model only re-reads the page; the rules decide again whether the document passes."""
    targets = repair_candidates(evaluation.results)
    if not targets or run.retry_count >= MAX_REPAIR_ATTEMPTS:
        return evaluation
    run.retry_count += 1
    schema_by_name = {f["name"]: f for f in queue.schema_json}
    extracted = copy.deepcopy(run.extracted_json or {})
    try:
        raw = extractor.repair(queue.schema_json, page_images, run.ocr_words_json or [], targets,
                               field_values(extracted))
    except Exception as exc:  # noqa: BLE001 - a failed repair keeps the original extraction
        write_audit(db, "REPAIRED", run_id=run.id, queue_id=queue.id, details={
            "attempt": run.retry_count, "rules": [t["rule_id"] for t in targets],
            "changed_fields": [], "error": type(exc).__name__})
        return evaluation

    changed: list[str] = []
    page_count = len(run.page_images_json or []) or 1
    for name, raw_field in raw.items():
        spec = schema_by_name.get(name)
        if spec is None:
            continue
        new = finalize_field(raw_field, spec, run.ocr_words_json or [], page_count, source="repair")
        old = extracted.get(name) or {}
        if new["value"] != old.get("value"):
            new["original_value"] = new["value"]
            new["pre_repair_value"] = old.get("value")
            extracted[name] = new
            changed.append(name)
    run.extracted_json = extracted
    write_audit(db, "REPAIRED", run_id=run.id, queue_id=queue.id, details={
        "attempt": run.retry_count, "rules": [t["rule_id"] for t in targets],
        "fields_rechecked": sorted(raw.keys()), "changed_fields": changed})
    run.rule_results_json = evaluation.results
    return validate_run(db, run, queue)
