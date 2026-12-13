"""Database auto-initialisation: pg_trgm extension, tables, indexes, optional demo queue.

    python -m app.init_db            # create extension + tables
    python -m app.init_db --seed     # ...and an "Algerian Invoices" demo queue if none exist
"""
from __future__ import annotations

import argparse
import uuid

from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from . import models  # noqa: F401 - registers tables on Base.metadata
from .database import Base, engine as default_engine
from .models import Queue
from .pipeline.rules_engine import prepare_rules
from .presets import get_preset


def init_db(engine: Engine | None = None, seed: bool = False) -> None:
    engine = engine or default_engine
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
    Base.metadata.create_all(engine)
    if seed:
        seed_demo_queue(engine)


def seed_demo_queue(engine: Engine) -> uuid.UUID | None:
    with Session(engine) as db:
        if db.scalar(select(Queue.id).limit(1)) is not None:
            return None
        preset = get_preset("algerian_invoice")
        rules, errors = prepare_rules(preset["rules"], preset["schema"])
        if errors:
            raise RuntimeError(f"preset rules invalid: {errors}")
        queue = Queue(id=uuid.uuid4(), name="Algerian Invoices", description=preset["description"],
                      schema_json=preset["schema"], rules_json=rules)
        db.add(queue)
        db.commit()
        return queue.id


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", action="store_true", help="create a demo queue when the database is empty")
    args = parser.parse_args()
    init_db(seed=args.seed)
    print("database initialised (pg_trgm + tables)" + (" + demo queue" if args.seed else ""))


if __name__ == "__main__":
    main()
