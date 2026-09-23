"""Deferring a Procrastinate job inside the caller's SQLAlchemy transaction.

The ingest API stores a raw payload and queues its parse in one commit, so a job
exists exactly when a payload was stored. It calls the SQL function of the vendored
Procrastinate schema (migrations/sql, pinned to 3.9.*) rather than opening a second
connection pool in the API process.
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

DEFER = text(
    "SELECT unnest(procrastinate_defer_jobs_v1(ARRAY[ROW("
    ":queue, :task, 0, :lock, NULL, CAST(:args AS jsonb), NULL"
    ")::procrastinate_job_to_defer_v1]))"
)


QUEUED = text(
    "SELECT EXISTS (SELECT 1 FROM procrastinate_jobs WHERE task_name = :task "
    "AND status = 'todo' AND args = CAST(:args AS jsonb))"
)


def queued(session: Session, task: str, args: dict[str, Any]) -> bool:
    """Is this exact job already waiting?"""
    return bool(session.scalar(QUEUED, {"task": task, "args": json.dumps(args)}))


def defer(
    session: Session, queue: str, task: str, args: dict[str, Any], *, lock: str | None = None
) -> int:
    return session.scalar(
        DEFER, {"queue": queue, "task": task, "lock": lock, "args": json.dumps(args)}
    )
