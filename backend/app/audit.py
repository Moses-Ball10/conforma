"""Audit-log helper. Details must be sanitized metadata only (no document content)."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from .models import AUDIT_ACTIONS, AuditLog


def write_audit(db: Session, action: str, *, run_id: uuid.UUID | None = None,
                queue_id: uuid.UUID | None = None, details: dict[str, Any] | None = None) -> AuditLog:
    if action not in AUDIT_ACTIONS:
        raise ValueError(f"unknown audit action {action}")
    entry = AuditLog(id=uuid.uuid4(), run_id=run_id, queue_id=queue_id, action=action, details_json=details or {},
                     created_at=datetime.now(timezone.utc))
    db.add(entry)
    return entry
