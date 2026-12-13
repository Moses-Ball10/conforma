"""SQLAlchemy 2.0 ORM models.

Tenant configuration (field schema + rules) and master-data rows live in JSONB;
no client-specific logic exists in code.  `reference_rows.lookup_key_norm` is
indexed with both a B-tree (exact match) and a pg_trgm GIN index (fuzzy).
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base

RUN_STATUSES = (
    "IMPORTING",
    "REJECTED_PREFLIGHT",
    "NEEDS_REVIEW",
    "APPROVED",
    "EXPORTED",
    "PURGED",
)

AUDIT_ACTIONS = (
    "UPLOADED",
    "PREFLIGHT_REJECTED",
    "EXTRACTED",
    "EXTRACTION_FAILED",
    "REPAIRED",
    "FIELD_EDITED",
    "CONFIRMED",
    "EXPORTED",
    "PURGED",
)


def _uuid() -> uuid.UUID:
    return uuid.uuid4()


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Queue(TimestampMixin, Base):
    __tablename__ = "queues"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    schema_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    rules_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    min_confidence: Mapped[float] = mapped_column(Float, default=0.85, nullable=False)
    zero_retention_mode: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    auto_purge_ttl_hours: Mapped[int] = mapped_column(Integer, default=24, nullable=False)
    # AI reads documents only; every judgement (rules, lookups, routing) is deterministic code.

    runs: Mapped[list["DocumentRun"]] = relationship(
        back_populates="queue", cascade="all, delete-orphan", passive_deletes=True
    )
    datasets: Mapped[list["ReferenceDataset"]] = relationship(
        back_populates="queue", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (
        CheckConstraint("min_confidence >= 0 AND min_confidence <= 1", name="ck_queue_min_conf"),
        CheckConstraint("auto_purge_ttl_hours >= 0", name="ck_queue_ttl"),
    )


class ReferenceDataset(Base):
    __tablename__ = "reference_datasets"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    queue_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("queues.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    primary_key_column: Mapped[str] = mapped_column(String(120), nullable=False)
    columns_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    row_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    queue: Mapped[Queue] = relationship(back_populates="datasets")
    rows: Mapped[list["ReferenceRow"]] = relationship(
        back_populates="dataset", cascade="all, delete-orphan", passive_deletes=True
    )

    __table_args__ = (Index("uq_dataset_queue_name", "queue_id", "name", unique=True),)


class ReferenceRow(Base):
    __tablename__ = "reference_rows"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    dataset_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("reference_datasets.id", ondelete="CASCADE"), nullable=False
    )
    lookup_key_raw: Mapped[str] = mapped_column(Text, nullable=False)
    lookup_key_norm: Mapped[str] = mapped_column(Text, nullable=False)
    row_data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)

    dataset: Mapped[ReferenceDataset] = relationship(back_populates="rows")

    __table_args__ = (
        Index("ix_refrows_dataset_key", "dataset_id", "lookup_key_norm"),
        Index(
            "ix_refrows_key_trgm",
            "lookup_key_norm",
            postgresql_using="gin",
            postgresql_ops={"lookup_key_norm": "gin_trgm_ops"},
        ),
    )


class DocumentRun(TimestampMixin, Base):
    __tablename__ = "document_runs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    queue_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("queues.id", ondelete="CASCADE"), nullable=False
    )
    filename: Mapped[str] = mapped_column(String(512), nullable=False)
    content_type: Mapped[str] = mapped_column(String(100), default="application/pdf", nullable=False)
    file_size: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    sha256_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="IMPORTING", nullable=False)
    status_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    preflight_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    page_images_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    ocr_words_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    extracted_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    rule_results_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, nullable=False)
    lookup_matches_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    processing_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    queue: Mapped[Queue] = relationship(back_populates="runs")

    __table_args__ = (
        Index("ix_runs_queue_sha", "queue_id", "sha256_hash"),
        Index("ix_runs_queue_status_created", "queue_id", "status", "created_at"),
        CheckConstraint(
            "status IN (" + ",".join(f"'{s}'" for s in RUN_STATUSES) + ")", name="ck_run_status"
        ),
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("document_runs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    queue_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("queues.id", ondelete="SET NULL"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True
    )

    __table_args__ = (
        CheckConstraint(
            "action IN (" + ",".join(f"'{a}'" for a in AUDIT_ACTIONS) + ")", name="ck_audit_action"
        ),
    )


class Correction(Base):
    __tablename__ = "corrections"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=_uuid)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("document_runs.id", ondelete="CASCADE"), nullable=False, index=True
    )
    queue_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("queues.id", ondelete="CASCADE"), nullable=False, index=True
    )
    field_name: Mapped[str] = mapped_column(String(120), nullable=False)
    original_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    corrected_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (Index("uq_correction_run_field", "run_id", "field_name", unique=True),)
