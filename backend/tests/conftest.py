"""Pytest fixtures.

Environment is redirected BEFORE importing the app: tests use the separate
`<database>_test` database and a temporary storage directory, never real data.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from dotenv import dotenv_values

_ENV = {**dotenv_values(Path(__file__).resolve().parents[2] / ".env"), **os.environ}
_MAIN_DB = _ENV.get("DATABASE_URL") or "postgresql+psycopg://conforma:conforma@localhost:5432/conforma"
_TMP_STORAGE = Path(tempfile.mkdtemp(prefix="conforma_test_storage_"))
os.environ["DATABASE_URL"] = _ENV.get("TEST_DATABASE_URL") or (_MAIN_DB.rsplit("/", 1)[0] + "/"
                                                               + _MAIN_DB.rsplit("/", 1)[1] + "_test")
os.environ["STORAGE_DIR"] = str(_TMP_STORAGE)
os.environ["RECEIPT_SIGNING_KEY"] = "test-signing-key-0123456789"
os.environ.setdefault("OLLAMA_BASE_URL", "http://localhost:11434")

import pytest  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402


def _ensure_test_database(url: str) -> bool:
    target = make_url(url)
    admin = target.set(database="postgres")
    try:
        engine = create_engine(admin, isolation_level="AUTOCOMMIT")
        with engine.connect() as conn:
            exists = conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": target.database})
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{target.database}"'))
        engine.dispose()
        return True
    except OperationalError:
        return False


DB_AVAILABLE = _ensure_test_database(os.environ["DATABASE_URL"])


@pytest.fixture(scope="session")
def engine():
    if not DB_AVAILABLE:
        pytest.skip("PostgreSQL test database not reachable (run: docker compose up -d)")
    from app.database import engine as app_engine
    from app.init_db import init_db

    init_db(app_engine)
    yield app_engine


@pytest.fixture()
def db(engine):
    from app.database import SessionLocal

    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
        with engine.begin() as conn:
            conn.execute(text("TRUNCATE corrections, audit_logs, document_runs, reference_rows, "
                              "reference_datasets, queues CASCADE"))


@pytest.fixture()
def storage():
    from app.storage import LocalStorageAdapter

    root = Path(tempfile.mkdtemp(prefix="conforma_store_"))
    yield LocalStorageAdapter(root)
    shutil.rmtree(root, ignore_errors=True)


def pytest_sessionfinish(session, exitstatus):  # noqa: ARG001
    shutil.rmtree(_TMP_STORAGE, ignore_errors=True)
