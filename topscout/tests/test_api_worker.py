"""/healthz and the dead-man-switch heartbeat (D5), against the real test database."""

from __future__ import annotations

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from topscout.api.app import app as api
from topscout.worker import tasks
from topscout.worker.app import app as worker

NEW_JOB = text(
    "INSERT INTO procrastinate_jobs (queue_name, task_name, status) "
    "VALUES (:q, :t, :s) RETURNING id"
)
EVENT = text(
    "INSERT INTO procrastinate_events (job_id, type, at) "
    "VALUES (:j, CAST(:type AS procrastinate_job_event_type), now() - make_interval(mins => :m))"
)


def _job(
    db_url: str, queue: str, minutes_ago: int, task: str = "noop", status: str = "todo"
) -> None:
    with create_engine(db_url).begin() as conn:
        job = conn.execute(NEW_JOB, {"q": queue, "t": task, "s": status}).scalar()
        conn.execute(EVENT, {"j": job, "type": "deferred", "m": minutes_ago})
        if status == "succeeded":
            conn.execute(EVENT, {"j": job, "type": "succeeded", "m": minutes_ago})


def test_healthz_ok_with_an_empty_queue(session):
    res = TestClient(api).get("/healthz")
    assert res.status_code == 200
    assert res.json() == {
        "status": "ok",
        "checks": {"db": "ok", "queues": {}, "heartbeat_age_s": None},
    }


def test_healthz_degrades_when_a_queue_backs_up(session, db_url):
    _job(db_url, "solve", minutes_ago=1)
    _job(db_url, "alerts", minutes_ago=10)
    res = TestClient(api).get("/healthz")
    assert res.status_code == 503
    queues = res.json()["checks"]["queues"]
    assert queues["solve"]["ok"] is True
    assert queues["alerts"]["ok"] is False and queues["alerts"]["oldest_wait_s"] >= 590


def test_healthz_reports_the_last_heartbeat(session, db_url):
    _job(db_url, "alerts", minutes_ago=3, task="heartbeat", status="succeeded")
    age = TestClient(api).get("/healthz").json()["checks"]["heartbeat_age_s"]
    assert 170 <= age <= 200


def test_ping_never_raises():
    ok = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200)))
    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    assert tasks.ping("https://hc.example/abc", ok) is True
    assert tasks.ping("https://hc.example/abc", down) is False


def test_the_alerts_worker_runs_the_heartbeat(session, monkeypatch):
    pinged: list[str] = []
    monkeypatch.setattr(tasks, "ping", lambda url, client=None: pinged.append(url) or True)
    monkeypatch.setattr(tasks.settings(), "healthchecks_ping_url", "https://hc.example/abc")
    with worker.open():
        tasks.heartbeat.defer(timestamp=1_790_000_000)
        worker.run_worker(queues=["alerts"], wait=False, install_signal_handlers=False)
    # The deferred beat, plus the one the worker's periodic scheduler defers on start.
    assert pinged and set(pinged) == {"https://hc.example/abc"}
    age = TestClient(api).get("/healthz").json()["checks"]["heartbeat_age_s"]
    assert age is not None and age < 60
