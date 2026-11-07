"""Deferring a Procrastinate job inside the caller's SQLAlchemy transaction.

The ingest API stores a raw payload and queues its parse in one commit, so a job
exists exactly when a payload was stored. It calls the SQL function of the vendored
Procrastinate schema (migrations/sql, pinned to 3.9.*) rather than opening a second
connection pool in the API process.
"""

from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import dataclass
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


# --- the queues' health: what /healthz reports and the alerts worker watches ------------------

# Oldest waiting job per queue: waiting since it was deferred, or since its scheduled time.
QUEUE_LAG = text(
    """
    SELECT j.queue_name,
           EXTRACT(EPOCH FROM max(now() - greatest(e.at, coalesce(j.scheduled_at, e.at))))
               AS wait_s,
           count(DISTINCT j.id) AS waiting
    FROM procrastinate_jobs j
    JOIN procrastinate_events e ON e.job_id = j.id AND e.type = 'deferred'
    WHERE j.status = 'todo' AND coalesce(j.scheduled_at, e.at) <= now()
    GROUP BY j.queue_name
    """
)


def queue_lag(conn) -> dict[str, tuple[float, int]]:
    """Per queue with a job due: (oldest wait in seconds, jobs waiting)."""
    return {r.queue_name: (float(r.wait_s), int(r.waiting)) for r in conn.execute(QUEUE_LAG)}


# A job left `doing` by a worker that is gone: its worker row was deleted (a worker that
# starts prunes the ones without a heartbeat for 30 s, and the job's worker_id turns
# NULL), or its worker stopped beating. A worker beats every 10 s while it runs, even
# during a long job (sync tasks run in a thread), so `after_s` is many missed beats. A
# job without a worker must also have started that long ago: the one way a live worker
# loses its row (another worker starting while it couldn't reach the database for 30 s)
# then still needs a job that long to look stalled.
STALLED = text(
    """
    SELECT j.id, j.task_name, j.queue_name, j.lock, j.attempts, j.worker_id
    FROM procrastinate_jobs j
    LEFT JOIN procrastinate_workers w ON w.id = j.worker_id
    WHERE j.status = 'doing'
      AND CASE WHEN w.id IS NOT NULL
               THEN w.last_heartbeat < now() - make_interval(secs => :after_s)
               ELSE coalesce((SELECT max(e.at) FROM procrastinate_events e
                              WHERE e.job_id = j.id AND e.type = 'started'), '-infinity')
                    < now() - make_interval(secs => :after_s)
          END
    ORDER BY j.id
    FOR UPDATE OF j SKIP LOCKED
    """
)
FAIL = text("SELECT procrastinate_finish_job_v1(:id, 'failed', false)")
RETRY = text("SELECT procrastinate_retry_job_v1(:id, now(), NULL, NULL, NULL)")


@dataclass(frozen=True)
class Recovered:
    job_id: int
    task: str
    queue: str
    action: str  # "retried" | "failed"

    def __str__(self) -> str:
        return f"{self.task} #{self.job_id} ({self.queue}, {self.action})"


def recover_stalled(
    session: Session, *, after_s: float, retry: Collection[str] = ()
) -> list[Recovered]:
    """Free the jobs a dead worker left `doing`, and with them their lock: a stalled
    `news_tick` held the `news` lock for 2.5 days (2026-11-04).

    A task in `retry` that never ran out (attempts 0) goes back to `todo`, at the head of
    its lock: its work is idempotent and nothing else would redo it. Everything else
    fails: a periodic task's next tick does the same work, and a one-off that is not
    known to be safe must not run twice. The rows stay locked until the caller commits,
    so a worker finishing one of them at the same moment waits, then finds it no longer
    `doing` (it logs that, and nothing runs twice)."""
    done = []
    for row in session.execute(STALLED, {"after_s": after_s}).all():
        again = row.task_name in retry and row.attempts == 0
        session.execute(RETRY if again else FAIL, {"id": row.id})
        done.append(Recovered(row.id, row.task_name, row.queue_name,
                              "retried" if again else "failed"))  # fmt: skip
    return done
