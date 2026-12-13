"""Stage 1 — intake: validate, hash, de-duplicate, store, enqueue."""
from __future__ import annotations

import hashlib
import re
import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePath

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..audit import write_audit
from ..config import get_settings
from ..models import DocumentRun, Queue
from ..storage import StorageAdapter, original_key

ALLOWED_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}
_MAGIC = {
    "application/pdf": lambda b: b"%PDF-" in b[:1024],
    "image/png": lambda b: b.startswith(b"\x89PNG\r\n\x1a\n"),
    "image/jpeg": lambda b: b.startswith(b"\xff\xd8\xff"),
}


class IntakeError(ValueError):
    pass


@dataclass
class IntakeResult:
    run: DocumentRun
    duplicate_of: uuid.UUID | None


def sanitize_filename(name: str) -> str:
    base = PurePath(name.replace("\\", "/")).name or "document"
    base = unicodedata.normalize("NFC", base)
    base = re.sub(r"[\x00-\x1f\x7f]", "", base).strip() or "document"
    if len(base) > 200:
        stem, dot, ext = base.rpartition(".")
        base = (stem[: 190] + dot + ext) if dot else base[:200]
    return base


def detect_type(filename: str, data: bytes) -> tuple[str, str]:
    ext = PurePath(filename.lower()).suffix
    if ext not in ALLOWED_TYPES:
        raise IntakeError("unsupported file type; allowed: .pdf, .png, .jpg, .jpeg")
    content_type = ALLOWED_TYPES[ext]
    if not _MAGIC[content_type](data):
        raise IntakeError(f"file content does not match its {ext} extension")
    return ext if ext != ".jpeg" else ".jpg", content_type


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def intake_file(
    db: Session,
    queue: Queue,
    filename: str,
    data: bytes,
    storage: StorageAdapter,
    enqueue: Callable[[uuid.UUID], None] | None = None,
) -> IntakeResult:
    settings = get_settings()
    filename = sanitize_filename(filename)
    if not data:
        raise IntakeError("file is empty")
    if len(data) > settings.max_upload_bytes:
        raise IntakeError(f"file exceeds {settings.max_upload_mb} MB")
    ext, content_type = detect_type(filename, data)
    digest = sha256_hex(data)

    duplicate_of = db.scalar(
        select(DocumentRun.id)
        .where(DocumentRun.queue_id == queue.id, DocumentRun.sha256_hash == digest)
        .order_by(DocumentRun.created_at.asc())
        .limit(1)
    )

    run_id = uuid.uuid4()
    key = storage.save(original_key(run_id, ext), data)
    run = DocumentRun(
        id=run_id,
        queue_id=queue.id,
        filename=filename,
        content_type=content_type,
        file_size=len(data),
        storage_key=key,
        sha256_hash=digest,
        status="IMPORTING",
        status_detail="Queued for processing",
        preflight_json={"duplicate_of": str(duplicate_of) if duplicate_of else None},
    )
    db.add(run)
    db.flush()  # the run row must exist before its audit entry (FK, no ORM relationship)
    write_audit(db, "UPLOADED", run_id=run_id, queue_id=queue.id, details={
        "content_type": content_type,
        "size_bytes": len(data),
        "sha256": digest,
        "duplicate_of": str(duplicate_of) if duplicate_of else None,
    })
    try:
        db.commit()
    except Exception:
        db.rollback()
        storage.hard_delete(key)
        raise
    if enqueue is not None:
        enqueue(run_id)
    return IntakeResult(run=run, duplicate_of=duplicate_of)
