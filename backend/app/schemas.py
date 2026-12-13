"""API DTOs and tenant-configuration validation models (Pydantic v2)."""
from __future__ import annotations

import uuid
import warnings
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

FieldType = Literal["string", "number", "boolean"]
Severity = Literal["info", "warning", "error"]
RuleType = Literal[
    "required", "regex", "equals", "date_window", "formula", "csv_lookup", "dataset_row_compare"
]
RunStatus = Literal["IMPORTING", "REJECTED_PREFLIGHT", "NEEDS_REVIEW", "APPROVED", "EXPORTED", "PURGED"]

# `schema_json` is the spec-mandated column name; it shadows a deprecated BaseModel helper.
warnings.filterwarnings("ignore", message='Field name "schema_json"', category=UserWarning)

SECTION_ORDER = ["Basic Information", "Amounts & Tax", "Vendor & Compliance"]
_RESERVED_FIELD_NAMES = {"model_config", "model_fields", "schema", "json", "dict", "copy", "construct", "validate"}


# ---------------------------------------------------------------------------
# Tenant configuration (stored in JSONB)
# ---------------------------------------------------------------------------
class FieldSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")
    label: str = Field(min_length=1, max_length=120)
    section: str = Field(default="Basic Information", min_length=1, max_length=80)
    type: FieldType = "string"
    description: str = Field(default="", max_length=600)

    @field_validator("name")
    @classmethod
    def _not_reserved(cls, v: str) -> str:
        if v in _RESERVED_FIELD_NAMES or v.startswith("model_"):
            raise ValueError(f"'{v}' is a reserved field name")
        return v


class RuleSpec(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str = Field(pattern=r"^[A-Za-z0-9_\-:.]{1,80}$")
    type: RuleType
    field: str | None = None
    enabled: bool = True
    severity: Severity = "error"
    automation_blocker: bool = False
    description: str = Field(default="", max_length=400)
    message: str = Field(default="", max_length=400)
    params: dict[str, Any] = Field(default_factory=dict)


def validate_schema_fields(fields: list[FieldSpec]) -> list[FieldSpec]:
    seen: set[str] = set()
    for f in fields:
        if f.name in seen:
            raise ValueError(f"duplicate field name '{f.name}'")
        seen.add(f.name)
    return fields


# ---------------------------------------------------------------------------
# Queues
# ---------------------------------------------------------------------------
class QueueCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    preset: str | None = None


class QueueUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None
    schema_json: list[FieldSpec] | None = None
    rules_json: list[RuleSpec] | None = None
    min_confidence: float | None = Field(default=None, ge=0, le=1)
    zero_retention_mode: bool | None = None
    auto_purge_ttl_hours: int | None = Field(default=None, ge=0, le=24 * 365)


class QueueCounts(BaseModel):
    importing: int = 0
    to_review: int = 0
    approved: int = 0
    exported: int = 0
    rejected: int = 0
    purged: int = 0
    total: int = 0


class QueueOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    description: str
    schema_json: list[dict[str, Any]]
    rules_json: list[dict[str, Any]]
    min_confidence: float
    zero_retention_mode: bool
    auto_purge_ttl_hours: int
    created_at: datetime
    updated_at: datetime
    counts: QueueCounts = Field(default_factory=QueueCounts)


class ApplyPresetRequest(BaseModel):
    preset: str
    mode: Literal["replace", "merge"] = "replace"


class PresetOut(BaseModel):
    key: str
    name: str
    description: str
    field_count: int
    rule_count: int


class CompileExpressionRequest(BaseModel):
    expression: str = Field(min_length=1, max_length=500)


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------
class UploadResult(BaseModel):
    run_id: uuid.UUID | None
    filename: str
    status: RunStatus | None
    duplicate_of: uuid.UUID | None = None
    error: str | None = None


class RunSummary(BaseModel):
    id: uuid.UUID
    queue_id: uuid.UUID
    filename: str
    status: RunStatus
    status_detail: str | None
    created_at: datetime
    updated_at: datetime
    preview: dict[str, Any]
    error_count: int
    warning_count: int
    duplicate: bool
    page_count: int
    has_export: bool


class RunDetail(BaseModel):
    id: uuid.UUID
    queue_id: uuid.UUID
    filename: str
    content_type: str
    status: RunStatus
    status_detail: str | None
    sha256_hash: str
    preflight_json: dict[str, Any]
    page_images_json: list[dict[str, Any]]
    extracted_json: dict[str, Any]
    rule_results_json: list[dict[str, Any]]
    lookup_matches_json: dict[str, Any]
    retry_count: int
    processing_ms: int | None
    created_at: datetime
    updated_at: datetime
    confirmed_at: datetime | None
    queue: QueueOut
    can_confirm: bool
    blocking_errors: list[str]


class FieldEdit(BaseModel):
    value: Any = None
    page: int | None = None
    bbox: list[float] | None = None


class RevalidateRequest(BaseModel):
    fields: dict[str, FieldEdit] = Field(default_factory=dict)


class RevalidateOut(BaseModel):
    extracted_json: dict[str, Any]
    rule_results_json: list[dict[str, Any]]
    lookup_matches_json: dict[str, Any]
    can_confirm: bool
    blocking_errors: list[str]
    projected_status: RunStatus
    latency_ms: float


class ConfirmOut(BaseModel):
    run: RunSummary
    export: dict[str, Any]
    export_csv: str
    purged: bool
    deletion_receipt: dict[str, Any] | None = None


class NextReviewOut(BaseModel):
    run_id: uuid.UUID | None
    position: int
    total: int


# ---------------------------------------------------------------------------
# Master data
# ---------------------------------------------------------------------------
class DatasetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    queue_id: uuid.UUID
    name: str
    primary_key_column: str
    columns_json: list[dict[str, Any]]
    row_count: int
    created_at: datetime
    updated_at: datetime
    days_since_update: float = 0
    stale: bool = False


class DatasetPreviewOut(BaseModel):
    upload_token: str
    filename: str
    columns: list[dict[str, Any]]
    preview_rows: list[dict[str, Any]]
    row_count: int
    suggested_key: str | None


class DatasetCommitRequest(BaseModel):
    upload_token: str = Field(pattern=r"^[a-f0-9]{32}$")
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,62}$")
    primary_key_column: str
    mode: Literal["replace", "upsert"] = "replace"
    dataset_id: uuid.UUID | None = None


class DatasetCommitOut(BaseModel):
    dataset: DatasetOut
    inserted: int
    updated: int
    deleted: int
    skipped_empty_keys: int
    duplicate_keys_collapsed: int


class LookupCandidate(BaseModel):
    key: str
    score: float
    row: dict[str, Any]


class LookupTestOut(BaseModel):
    query: str
    normalized: str
    match_type: Literal["exact", "fuzzy", "ambiguous", "none"]
    best: LookupCandidate | None
    candidates: list[LookupCandidate]
    latency_ms: float
    stale: bool


# ---------------------------------------------------------------------------
# Audit & stats
# ---------------------------------------------------------------------------
class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    run_id: uuid.UUID | None
    queue_id: uuid.UUID | None
    action: str
    details_json: dict[str, Any]
    created_at: datetime


class StatsOut(BaseModel):
    queue_id: uuid.UUID
    totals: dict[str, int]
    processed: int
    straight_through: int
    straight_through_rate: float
    avg_processing_ms: float | None
    top_failing_rules: list[dict[str, Any]]
    field_accuracy: list[dict[str, Any]]
    corrections_total: int
    # G50 headline (queues with an `amount_tva` field): TVA on invoices that failed a
    # supplier-identity or TVA check when they arrived, out of all TVA read.
    tva_checked_da: float | None = None
    tva_at_risk_da: float | None = None
    tva_documents: int = 0
    tva_at_risk_documents: int = 0
