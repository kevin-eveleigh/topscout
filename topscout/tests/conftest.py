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


@pytest.fixture
def session(db_url):
    with session_scope(db_url) as s:
        yield s
    tables = ", ".join(t.name for t in reversed(Base.metadata.sorted_tables))
    eng = create_engine(db_url)
    with eng.begin() as conn:
        queue = "procrastinate_jobs, procrastinate_events"
        conn.execute(text(f"TRUNCATE {tables}, {queue} RESTART IDENTITY CASCADE"))
    eng.dispose()
