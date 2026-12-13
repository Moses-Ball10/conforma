"""Celery application, pipeline task and TTL purge beat schedule.

Start (from backend/):
    celery -A app.worker worker --loglevel=INFO --concurrency=1 -B

Broker payloads only ever contain run IDs — never document bytes or values.
"""
from __future__ import annotations

import logging
import threading
import uuid

from celery import Celery
from kombu.exceptions import OperationalError

from .config import get_settings
from .database import session_scope
from .ollama_adapter import OllamaUnavailableError
from .pipeline.export_purge import purge_expired
from .pipeline.orchestrator import mark_extraction_failed, process_run
from .storage import get_storage

settings = get_settings()
log = logging.getLogger("conforma.worker")

# Application loggers (metadata only: ids, counters, timings, exception class names).
_app_logger = logging.getLogger("conforma")
if not _app_logger.handlers:
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("[%(asctime)s: %(levelname)s/%(name)s] %(message)s"))
    _app_logger.addHandler(_handler)
    _app_logger.setLevel(logging.INFO)
    _app_logger.propagate = False

celery_app = Celery("conforma", broker=settings.redis_url, backend=settings.redis_url)
celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_track_started=True,
    result_expires=3600,
    broker_connection_retry_on_startup=True,
    worker_hijack_root_logger=False,
    timezone="UTC",
    beat_schedule_filename=str(settings.storage_dir / "celerybeat-schedule"),
    beat_schedule={
        "purge-expired-documents": {
            "task": "conforma.purge_expired",
            "schedule": max(1, settings.purge_sweep_minutes) * 60.0,
        }
    },
)

MAX_RETRIES = 3


@celery_app.task(name="conforma.process_run", bind=True, max_retries=MAX_RETRIES)
def process_run_task(self, run_id: str) -> dict:
    rid = uuid.UUID(run_id)
    try:
        status = process_run(rid)
        return {"run_id": run_id, "status": status}
    except OllamaUnavailableError as exc:
        if self.request.retries < MAX_RETRIES:
            log.warning("ollama_unavailable run_id=%s retry=%s", run_id, self.request.retries + 1)
            raise self.retry(countdown=20 * (self.request.retries + 1), exc=OllamaUnavailableError(str(exc)))
        mark_extraction_failed(rid, str(exc))
        return {"run_id": run_id, "status": "NEEDS_REVIEW"}
    except Exception as exc:  # noqa: BLE001 - never leak document content into broker/logs
        log.error("pipeline_failed run_id=%s error=%s", run_id, type(exc).__name__)
        mark_extraction_failed(rid, f"internal error: {type(exc).__name__}")
        return {"run_id": run_id, "status": "NEEDS_REVIEW"}


@celery_app.task(name="conforma.purge_expired")
def purge_expired_task() -> dict:
    with session_scope() as db:
        receipts = purge_expired(db, get_storage())
    return {"purged": len(receipts)}


def _inline_worker(run_id: uuid.UUID) -> None:
    try:
        process_run(run_id)
    except OllamaUnavailableError as exc:
        mark_extraction_failed(run_id, str(exc))
    except Exception as exc:  # noqa: BLE001
        log.error("inline_pipeline_failed run_id=%s error=%s", run_id, type(exc).__name__)
        mark_extraction_failed(run_id, f"internal error: {type(exc).__name__}")


def enqueue_run(run_id: uuid.UUID) -> None:
    """Send to Celery; if the broker is down, process in a local background thread."""
    try:
        process_run_task.apply_async(args=[str(run_id)], retry=False)
    except (OperationalError, ConnectionError, OSError):
        log.warning("broker_unavailable run_id=%s fallback=inline_thread", run_id)
        threading.Thread(target=_inline_worker, args=(run_id,), daemon=True).start()
