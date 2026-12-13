"""FastAPI application: CORS, privacy-safe access logging, routers, health.

Run (from backend/):
    uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-access-log
"""
from __future__ import annotations

import json
import logging
import re
import time
import uuid
from contextlib import asynccontextmanager

import redis
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .config import get_settings
from .database import SessionLocal, session_scope
from .init_db import init_db
from .ollama_adapter import OllamaAdapter, OllamaError
from .pipeline.export_purge import purge_expired
from .routers import datasets, queues, runs, stats
from .storage import get_storage

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
# uvicorn's access log prints full URLs (query strings can carry master-data
# lookups); our middleware below replaces it with a sanitized record.
logging.getLogger("uvicorn.access").disabled = True
access_log = logging.getLogger("conforma.access")
error_log = logging.getLogger("conforma.errors")

_UUID = r"[0-9a-fA-F-]{36}"
_QUEUE_RE = re.compile(rf"/queues/({_UUID})")
_RUN_RE = re.compile(rf"/runs/({_UUID})")


class SanitizedLoggingMiddleware:
    """Logs ONLY {request_id, queue_id, run_id, status, latency_ms}.

    Never logs bodies, file bytes, prompts, query strings or field values. Unhandled
    exceptions are converted to a generic 500 here so no traceback (which could
    contain document values) is printed by the server.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = uuid.uuid4().hex[:16]
        started = time.perf_counter()
        state = {"status": 500, "started": False}

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                state["status"], state["started"] = message["status"], True
                MutableHeaders(scope=message).append("X-Request-ID", request_id)
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:  # noqa: BLE001
            error_log.error(json.dumps({"request_id": request_id, "error": type(exc).__name__}))
            if not state["started"]:
                body = json.dumps({"detail": "internal error", "request_id": request_id}).encode()
                await send({"type": "http.response.start", "status": 500,
                            "headers": [(b"content-type", b"application/json"),
                                        (b"x-request-id", request_id.encode())]})
                await send({"type": "http.response.body", "body": body})
                state["status"] = 500
        finally:
            params = scope.get("path_params") or {}
            path = scope.get("path", "")
            queue_id = params.get("queue_id") or ((m := _QUEUE_RE.search(path)) and m.group(1))
            run_id = params.get("run_id") or ((m := _RUN_RE.search(path)) and m.group(1))
            access_log.info(json.dumps({
                "request_id": request_id,
                "queue_id": str(queue_id) if queue_id else None,
                "run_id": str(run_id) if run_id else None,
                "status": state["status"],
                "latency_ms": round((time.perf_counter() - started) * 1000, 2),
            }))


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db(seed=True)
    get_storage()
    yield


settings = get_settings()
app = FastAPI(
    title="Conforma",
    version="1.0.0",
    description="100% local document extraction, deterministic validation and human review.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID", "Content-Disposition"],
)
app.add_middleware(SanitizedLoggingMiddleware)

app.include_router(queues.router)
app.include_router(runs.router)
app.include_router(datasets.router)
app.include_router(stats.router)


@app.get("/api/health")
def health() -> dict:
    out: dict = {"database": False, "redis": False, "storage_dir": str(settings.storage_dir)}
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
            out["pg_trgm"] = bool(db.scalar(text("SELECT count(*) FROM pg_extension WHERE extname='pg_trgm'")))
        out["database"] = True
    except Exception as exc:  # noqa: BLE001
        out["database_error"] = type(exc).__name__
    try:
        out["redis"] = bool(redis.Redis.from_url(settings.redis_url, socket_timeout=2).ping())
    except Exception as exc:  # noqa: BLE001
        out["redis_error"] = type(exc).__name__
    try:
        out["ollama"] = OllamaAdapter().health()
    except OllamaError as exc:
        out["ollama"] = {"reachable": False, "error": str(exc)}
    out["privacy"] = {
        "ollama_loopback_only": settings.ollama_is_local,
        "cloud_models_refused": True,
        "access_log_fields": ["request_id", "queue_id", "run_id", "status", "latency_ms"],
    }
    return out


@app.post("/api/admin/purge-expired")
def admin_purge_expired() -> dict:
    with session_scope() as db:
        receipts = purge_expired(db, get_storage())
    return {"purged": len(receipts), "receipt_ids": [r["receipt_id"] for r in receipts]}
