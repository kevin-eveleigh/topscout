"""Database tests run against a real Postgres 16 (`docker compose up -d db` locally, a
service container in CI). Without one, they skip rather than fail."""

from __future__ import annotations

import os

TEST_URL = os.environ.get(
    "TOPSCOUT_TEST_DATABASE_URL",
    "postgresql+psycopg://topscout:topscout@127.0.0.1:5433/topscout_test",
)
# Before any topscout import: the worker app binds its connection string at import time.
os.environ["TOPSCOUT_DATABASE_URL"] = TEST_URL
# A worker started by a test runs the periodic tasks too; they must never hit the network.
os.environ["TOPSCOUT_FETCH_SOURCES"] = "false"
# Tests seed fcupdate statements on purpose; pausing is tested with monkeypatch.
os.environ["TOPSCOUT_PAUSED_SOURCES"] = ""

import pytest  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.exc import OperationalError  # noqa: E402

from topscout.core.db import session_scope  # noqa: E402
from topscout.core.migrate import upgrade  # noqa: E402
from topscout.core.models import Base  # noqa: E402


def reset_schema(url: str) -> None:
    eng = create_engine(url)
    with eng.begin() as conn:
        conn.execute(text("DROP SCHEMA public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    eng.dispose()


@pytest.fixture(scope="session")
def db_url() -> str:
    try:
        create_engine(TEST_URL).connect().close()
    except OperationalError:
        pytest.skip("no test database: run `docker compose up -d db`")
    reset_schema(TEST_URL)
    upgrade(TEST_URL)
    return TEST_URL


def run_parse_jobs(session) -> int:
    """Run the queued parse jobs in order, as the default worker would (without starting
    one, so no periodic task runs)."""
    from topscout.worker import tasks

    session.commit()
    ids = session.execute(
        text(
            "SELECT id, (args->>'raw_payload_id')::bigint FROM procrastinate_jobs "
            "WHERE task_name = 'parse_payload' AND status = 'todo' ORDER BY id"
        )
    ).all()
    for job_id, raw_id in ids:
        tasks.parse_payload(raw_payload_id=raw_id)
        session.execute(
            text("UPDATE procrastinate_jobs SET status = 'succeeded' WHERE id = :i"), {"i": job_id}
        )
    session.commit()
    session.expire_all()
    return len(ids)


@pytest.fixture
def session(db_url):
    with session_scope(db_url) as s:
        yield s
    tables = ", ".join(t.name for t in reversed(Base.metadata.sorted_tables))
    eng = create_engine(db_url)
    with eng.begin() as conn:
        queue = "procrastinate_jobs, procrastinate_events, procrastinate_workers"
        conn.execute(text(f"TRUNCATE {tables}, {queue} RESTART IDENTITY CASCADE"))
    eng.dispose()
