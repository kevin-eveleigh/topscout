"""The queues' watchdog (`watch_queues`): jobs a dead worker left `doing` are freed, a
backed-up queue alerts the owner, and a stuck queue holds one tick of a periodic task,
not hundreds (2026-11-04: a reboot left `news_tick` 114250 `doing` for 2.5 days)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from procrastinate import exceptions
from sqlalchemy import create_engine, text

from topscout.core import alerts
from topscout.core.db import session_scope
from topscout.worker import tasks
from topscout.worker.app import app as worker

NOW = datetime(2026, 11, 6, 17, 30, tzinfo=UTC)


def _sql(db_url: str, sql: str, **params):
    with create_engine(db_url).begin() as conn:
        result = conn.execute(text(sql), params)
        return result.scalar() if result.returns_rows else None


def _worker(db_url: str, beat_minutes_ago: float) -> int:
    return _sql(
        db_url,
        "INSERT INTO procrastinate_workers (last_heartbeat) "
        "VALUES (now() - make_interval(secs => :s)) RETURNING id",
        s=beat_minutes_ago * 60,
    )


def _job(
    db_url: str,
    task: str,
    *,
    queue: str = "news",
    status: str = "doing",
    lock: str | None = None,
    worker_id: int | None = None,
    started_minutes_ago: float | None = None,
    deferred_minutes_ago: float = 0,
    attempts: int = 0,
) -> int:
    job = _sql(
        db_url,
        "INSERT INTO procrastinate_jobs (queue_name, task_name, status, lock, worker_id, "
        "attempts) VALUES (:q, :t, CAST(:s AS procrastinate_job_status), :l, :w, :a) "
        "RETURNING id",
        q=queue, t=task, s=status, l=lock, w=worker_id, a=attempts,
    )  # fmt: skip
    # The insert trigger logged a `deferred` event at now(); move it back.
    _sql(
        db_url,
        "UPDATE procrastinate_events SET at = now() - make_interval(secs => :s) "
        "WHERE job_id = :j AND type = 'deferred'",
        j=job, s=deferred_minutes_ago * 60,
    )  # fmt: skip
    if started_minutes_ago is not None:
        _sql(
            db_url,
            "INSERT INTO procrastinate_events (job_id, type, at) "
            "VALUES (:j, 'started', now() - make_interval(secs => :s))",
            j=job, s=started_minutes_ago * 60,
        )  # fmt: skip
    return job


def _status(db_url: str, job: int) -> tuple[str, int]:
    with create_engine(db_url).begin() as conn:
        row = conn.execute(
            text("SELECT status, attempts FROM procrastinate_jobs WHERE id = :j"), {"j": job}
        ).one()
    return row.status, row.attempts


def _open(kind: str) -> list[tuple[str, str, str]]:
    with session_scope() as s:
        return [(a.key, a.severity, a.summary) for a in alerts.open_alerts(s, kind)]


def test_a_dead_workers_job_fails_and_frees_its_lock(session, db_url):
    """The incident: the worker died with the news tick running; the next tick waits
    behind its lock. Failing the dead one lets the waiting one run."""
    session.commit()
    dead = _worker(db_url, beat_minutes_ago=20)
    stuck = _job(db_url, "news_tick", lock="news", worker_id=dead, started_minutes_ago=20)
    waiting = _job(db_url, "news_tick", status="todo", lock="news", deferred_minutes_ago=1)
    blocked = "SELECT id FROM procrastinate_fetch_job_v2(ARRAY['news'], NULL)"
    assert _sql(db_url, blocked) is None  # nothing can run behind the lock

    out = tasks.watch(NOW)

    assert [(r.job_id, r.action) for r in out["recovered"]] == [(stuck, "failed")]
    assert _status(db_url, stuck) == ("failed", 1)
    assert _sql(db_url, blocked) == waiting
    [(key, severity, summary)] = _open("stalled_jobs")
    assert (key, severity) == ("workers", "info")
    assert f"news_tick #{stuck} (news, failed)" in summary


def test_a_job_without_a_worker_fails_once_it_started_long_ago(session, db_url):
    """A starting worker prunes the dead ones, which leaves their jobs without a worker."""
    session.commit()
    old = _job(db_url, "fetch_sportsgambler", queue="default", started_minutes_ago=60)
    recent = _job(db_url, "check_public_site", queue="alerts", started_minutes_ago=1)
    pre_v3 = _job(db_url, "heartbeat", queue="alerts")  # no `started` event at all
    tasks.watch(NOW)
    assert _status(db_url, old)[0] == "failed"
    assert _status(db_url, pre_v3)[0] == "failed"
    assert _status(db_url, recent)[0] == "doing"  # could still be running


def test_a_long_job_on_a_live_worker_is_left_alone(session, db_url):
    session.commit()
    alive = _worker(db_url, beat_minutes_ago=0.1)
    job = _job(db_url, "news_tick", lock="news", worker_id=alive, started_minutes_ago=90)
    assert tasks.watch(NOW)["recovered"] == []
    assert _status(db_url, job) == ("doing", 0)
    assert _open("stalled_jobs") == []


def test_an_idempotent_one_off_is_retried_once(session, db_url):
    """A parse holds the parse lock; nothing else would redo it. It goes back to `todo`
    once; if that run dies too, it fails."""
    session.commit()
    dead = _worker(db_url, beat_minutes_ago=30)
    first = _job(db_url, "parse_payload", queue="default", lock="parse", worker_id=dead,
                 started_minutes_ago=30)  # fmt: skip
    again = _job(db_url, "recommend_team", queue="solve", worker_id=dead,
                 started_minutes_ago=30, attempts=1)  # fmt: skip
    admin = _job(db_url, "news_resume", worker_id=dead, started_minutes_ago=30)
    tasks.watch(NOW)
    assert _status(db_url, first) == ("todo", 1)
    assert _status(db_url, again) == ("failed", 2)
    assert _status(db_url, admin) == ("failed", 1)


def test_the_stalled_notice_resolves_a_day_later(session, db_url):
    session.commit()
    _job(db_url, "news_tick", lock="news", started_minutes_ago=30)
    tasks.watch(NOW)
    tasks.watch(NOW + timedelta(hours=2))
    assert len(_open("stalled_jobs")) == 1
    tasks.watch(NOW + timedelta(days=1, minutes=1))
    assert _open("stalled_jobs") == []


def test_a_backed_up_queue_alerts_until_it_catches_up(session, db_url):
    session.commit()
    news = _job(db_url, "news_tick", status="todo", deferred_minutes_ago=12)
    _job(db_url, "recommend_team", queue="solve", status="todo", deferred_minutes_ago=1)

    assert tasks.watch(NOW)["backed_up"] == ["news"]
    [(key, severity, summary)] = _open("queue_backlog")
    assert (key, severity) == ("news", "warning")
    assert "news queue is backed up" in summary and "worker-news" in summary
    # The same summary while it lasts: the owner gets one message, not one a minute.
    tasks.watch(NOW + timedelta(minutes=1))
    assert _open("queue_backlog")[0][2] == summary

    _sql(db_url, "UPDATE procrastinate_jobs SET status = 'succeeded' WHERE id = :j", j=news)
    assert tasks.watch(NOW + timedelta(minutes=2))["backed_up"] == []
    assert _open("queue_backlog") == []


def test_every_periodic_task_keeps_at_most_one_tick_waiting():
    periodic = {p.task.name: p.task for p in worker.periodic_registry.periodic_tasks.values()}
    assert {"news_tick", "notify_tick", "heartbeat", "watch_queues"} <= set(periodic)
    for name, task in periodic.items():
        if name.startswith("procrastinate."):
            continue
        assert task.queueing_lock == name, name


def test_a_stuck_queue_holds_one_tick_not_hundreds(session):
    session.commit()
    with worker.open():
        tasks.news_tick.defer(timestamp=1_793_985_000)
        with pytest.raises(exceptions.AlreadyEnqueued):
            tasks.news_tick.defer(timestamp=1_793_985_300)
