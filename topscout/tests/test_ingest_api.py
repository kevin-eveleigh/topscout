"""POST /ingest (D7): the auth matrix, idempotency, rate limits and input checks; the
parse job it queues; the admin page's host wall; and staleness on a fake clock."""

from __future__ import annotations

import base64
import gzip
import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, text

from topscout.api import ingest as ingest_api
from topscout.api.app import app as api
from topscout.api.ratelimit import Buckets
from topscout.core import alerts, tokens
from topscout.core import models as m
from topscout.ingest import freshness
from topscout.ingest.sources.base import sha256

from conftest import run_parse_jobs
from payloads import load


@pytest.fixture
def client(session):
    ingest_api.reset_limits()
    return TestClient(api)


@pytest.fixture
def token(session):
    value = tokens.create(session, "laptop", ["scorito."])
    session.commit()
    return value


def upload(name: str = "market_structure", **override) -> dict:
    f = load(name)
    doc = {
        "adapter": f.adapter,
        "endpoint": f.endpoint,
        "params": f.params,
        "fetched_at": f.fetched_at.isoformat(),
        "content_type": f.content_type,
        "content_hash": sha256(f.body),
        "body_b64": base64.b64encode(f.body).decode(),
    }
    return {**doc, **override}


def post(client, token: str | None, doc: dict, *, gz: bool = True):
    data = json.dumps(doc).encode()
    headers = {"Content-Type": "application/json"}
    if gz:
        data, headers["Content-Encoding"] = gzip.compress(data), "gzip"
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    return client.post("/ingest", content=data, headers=headers)


# --- auth matrix -------------------------------------------------------------------------


def test_auth_matrix(client, token, session):
    doc = upload()
    assert post(client, None, doc).status_code == 401
    assert post(client, "not-a-token", doc).status_code == 401
    assert post(client, "tsi_" + "x" * 43, doc).status_code == 401  # well-formed, unknown
    assert (
        client.post("/ingest", content=b"{}", headers={"Authorization": token}).status_code == 401
    )

    res = post(client, token, doc)
    assert res.status_code == 201, res.text
    assert res.json()["status"] == "stored"

    # A token may only upload its own sources.
    odds = upload("odds_events")
    assert post(client, token, odds).status_code == 403

    # Revoked means revoked, immediately.
    assert tokens.revoke(session, "laptop")
    session.commit()
    assert post(client, token, doc).status_code == 401
    assert (
        client.get("/ingest/whoami", headers={"Authorization": f"Bearer {token}"}).status_code
        == 401
    )


def test_tokens_are_stored_hashed(session, token):
    row = session.scalar(select(m.IngestToken))
    assert row.token_hash == tokens.digest(token) and token not in row.token_hash
    assert tokens.verify(session, token).name == "laptop"


def test_whoami(client, token):
    res = client.get("/ingest/whoami", headers={"Authorization": f"Bearer {token}"})
    assert res.json() == {"token": "laptop", "sources": ["scorito."]}


# --- idempotency ------------------------------------------------------------------------


def test_same_content_is_idempotent(client, token, session):
    first = post(client, token, upload())
    again = post(client, token, upload(fetched_at=datetime.now(UTC).isoformat()))
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == {
        "status": "duplicate",
        "raw_payload_id": first.json()["raw_payload_id"],
        "parse": "already queued",  # the first parse hasn't run yet
    }
    assert session.scalar(select(func.count()).select_from(m.RawPayload)) == 1
    raw = session.scalar(select(m.RawPayload))
    assert raw.fetched_by == "agent:laptop" and raw.last_seen_at > raw.fetched_at
    queued = session.execute(text("SELECT task_name, lock FROM procrastinate_jobs")).all()
    assert queued == [("parse_payload", "ingest-parse")]  # one parse, not two


def test_the_queued_parse_runs_on_the_default_worker(client, token, session):
    post(client, token, upload())
    assert run_parse_jobs(session) == 1
    raw = session.scalar(select(m.RawPayload))
    assert raw.parsed_at is not None and raw.parse_error is None
    assert session.scalar(select(func.count()).select_from(m.Round)) == 34


# --- input checks -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("override", "status"),
    [
        ({"endpoint": "https://evil.example/market/v2.0/marketstructure/312"}, 422),
        ({"endpoint": "http://platform.scorito.com/market/v2.0/marketstructure/312"}, 422),
        ({"adapter": "scorito.nope"}, 422),
        ({"content_hash": "0" * 64}, 422),
        ({"fetched_at": "2030-01-01T00:00:00+00:00"}, 422),
        ({"fetched_at": "2026-09-01T00:00:00"}, 422),
        ({"body_b64": "not base64!"}, 422),
    ],
)
def test_bad_uploads_are_refused(client, token, override, status):
    assert post(client, token, upload(**override)).status_code == status


def test_size_is_capped(client, token, monkeypatch):
    monkeypatch.setattr(ingest_api.settings(), "ingest_max_bytes", 1000)
    assert post(client, token, upload()).status_code == 413
    assert post(client, token, upload(), gz=False).status_code == 413


# --- rate limits ------------------------------------------------------------------------


def test_uploads_are_rate_limited_per_token(client, token, monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(ingest_api, "per_token", Buckets(3, 0.5, clock=lambda: clock[0]))
    codes = [post(client, token, upload()).status_code for _ in range(4)]
    assert codes == [201, 200, 200, 429]
    res = post(client, token, upload())
    assert res.status_code == 429 and int(res.headers["Retry-After"]) >= 1
    clock[0] += 2.0  # one token back
    assert post(client, token, upload()).status_code == 200


def test_bad_credentials_are_rate_limited_per_address(client, monkeypatch):
    monkeypatch.setattr(ingest_api, "per_address", Buckets(2, 0.01, clock=lambda: 0.0))
    codes = [post(client, "tsi_guess", upload()).status_code for _ in range(3)]
    assert codes == [401, 401, 429]


# --- admin wall -------------------------------------------------------------------------


def test_admin_answers_only_on_admin_hosts(client, session):
    assert client.get("/admin").status_code == 200  # testserver is a dev host
    assert client.get("/admin", headers={"host": "topscout.keyup.nl"}).status_code == 404
    ok = client.get("/admin", headers={"host": "topscout.tail1234.ts.net"})
    assert ok.status_code == 200 and "Owner alerts" in ok.text


# --- staleness on a fake clock ------------------------------------------------------------


def test_agent_staleness_on_a_fake_clock(client, token, session):
    t0 = (datetime.now(UTC) - timedelta(days=10)).replace(minute=0, second=0, microsecond=0)
    post(client, token, upload(fetched_at=t0.isoformat()))
    session.commit()

    def agent(now):
        result = {f.key: f for f in freshness.check(session, now)}
        return result["agent"], {a.key for a in alerts.open_alerts(session, "stale")}

    fresh, open_ = agent(t0 + timedelta(hours=47))
    assert not fresh.stale and "agent" not in open_ and "scorito.market_structure" not in open_
    stale, open_ = agent(t0 + timedelta(hours=49))
    assert stale.stale and {"agent", "scorito.market_structure"} <= open_
    alert = next(a for a in alerts.open_alerts(session, "stale") if a.key == "agent")
    assert alert.severity == "critical" and f"{t0:%Y-%m-%d %H:%M}" in alert.summary

    # The agent comes back: the alert resolves itself, and "as of" moves.
    back = t0 + timedelta(hours=50)
    post(client, token, upload(fetched_at=back.isoformat()))
    session.commit()
    _, open_ = agent(back + timedelta(minutes=5))
    assert "agent" not in open_ and "scorito.market_structure" not in open_
    assert freshness.as_of(session) == back


def test_each_scorito_host_has_its_own_staleness(client, token, session):
    """The round deadlines (platform.scorito.com) kept "agent" fresh while Cloudflare
    blocked football.scorito.com for days (2026-10-13 on)."""
    t0 = (datetime.now(UTC) - timedelta(days=10)).replace(minute=0, second=0, microsecond=0)
    post(client, token, upload(fetched_at=t0.isoformat()))
    session.commit()
    result = {f.key: f for f in freshness.check(session, t0 + timedelta(hours=1))}
    assert not result["agent"].stale
    assert result["agent:sports-football.scorito.com"].stale
    assert result["agent:footballmanager-query.scorito.com"].stale
    open_ = {a.key: a for a in alerts.open_alerts(session, "stale")}
    assert open_["agent:sports-football.scorito.com"].severity == "critical"
    assert "sports-football.scorito.com" in open_["agent:sports-football.scorito.com"].summary


def report(client, token, **override):
    doc = {"adapter": "scorito.teams", "host": "football.scorito.com",
           "error": "scorito.teams: HTTP 403 challenge from football.scorito.com",
           "until": "2026-10-16T12:08:00+00:00", **override}  # fmt: skip
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post("/ingest/blocked", json=doc, headers=headers)


def test_a_reported_block_opens_one_owner_alert_per_host(client, token, session):
    assert report(client, None).status_code == 401
    assert report(client, token, host="evil.example").status_code == 422
    assert report(client, token, adapter="nope.x").status_code == 403
    assert report(client, token, until="2026-10-16T12:08:00").status_code == 422
    other = tokens.create(session, "box", ["fotmob."])
    session.commit()
    assert report(client, other).status_code == 403

    assert report(client, token).json() == {"status": "alerted"}
    # Six hours later, blocked again on another endpoint of the same host: still one
    # alert, the same summary (so Telegram doesn't hear it twice), the new details.
    again = report(client, token, adapter="scorito.team_players",
                   until="2026-10-16T18:08:00+00:00")  # fmt: skip
    assert again.status_code == 200
    session.commit()
    [alert] = alerts.open_alerts(session, "agent_blocked")
    assert alert.key == "football.scorito.com" and alert.severity == "critical"
    assert alert.summary.startswith("Scorito blocks the laptop agent on football.scorito.com")
    assert alert.details["adapter"] == "scorito.team_players"

    # A payload from another host leaves it open; one from that host resolves it.
    post(client, token, upload())  # market_structure: platform.scorito.com
    session.commit()
    assert len(alerts.open_alerts(session, "agent_blocked")) == 1
    post(client, token, upload("teams"))
    session.commit()
    assert alerts.open_alerts(session, "agent_blocked") == []


def test_acknowledged_alerts_stop_failing_the_owner_check(session, monkeypatch):
    from topscout.worker import tasks

    pings: list[tuple[str, str | None]] = []
    monkeypatch.setattr(
        tasks, "ping", lambda url, client=None, body=None: pings.append((url, body))
    )
    monkeypatch.setattr(tasks.settings(), "healthchecks_alerts_ping_url", "https://hc.example/x")
    alerts.raise_alert(session, "ruleset_parity", "lock", "gamePhase says 2027-02-05")
    session.commit()

    tasks.notify_owner(timestamp=0)
    assert pings[-1][0] == "https://hc.example/x/fail" and "2027-02-05" in pings[-1][1]

    alert = alerts.open_alerts(session)[0]
    assert alerts.acknowledge(session, alert.id)
    session.commit()
    tasks.notify_owner(timestamp=0)
    assert pings[-1] == ("https://hc.example/x", None)  # acknowledged: the check is up

    # The same finding again stays acknowledged; a changed one alerts again.
    alerts.raise_alert(session, "ruleset_parity", "lock", "gamePhase says 2027-02-05")
    session.commit()
    tasks.notify_owner(timestamp=0)
    assert pings[-1] == ("https://hc.example/x", None)
    alerts.raise_alert(session, "ruleset_parity", "lock", "gamePhase says 2027-02-12")
    session.commit()
    tasks.notify_owner(timestamp=0)
    assert pings[-1][0] == "https://hc.example/x/fail" and "2027-02-12" in pings[-1][1]


# --- the news watch and status (slice 7: T20, T34, R25) -----------------------------------------


def news_source(session, name, *, last=None, failing=None, enabled=True):
    at = datetime(2026, 10, 1, tzinfo=UTC)
    src = m.NewsSource(
        name=name,
        base_url=f"https://www.{name}",
        kind="club_blog",
        discovery="rss",
        discovery_url=f"https://www.{name}/feed",
        enabled=enabled,
        created_at=at,
        updated_at=at,
        last_discovery_at=last,
        discovery_failing_since=failing,
    )
    session.add(src)
    session.flush()
    return src


def news_payload(session, at):
    session.add(
        m.RawPayload(
            source="news.listing",
            endpoint="https://www.1908.nl/feed",
            params_hash="p",
            content_hash=str(at),
            body=b"x",
            fetched_by="worker",
            fetched_at=at,
            last_seen_at=at,
        )
    )
    session.flush()


def test_the_news_watch_exists_only_while_news_is_on_and_collecting(session, monkeypatch):
    t0 = datetime(2026, 10, 20, 12, tzinfo=UTC)
    news_source(session, "1908.nl", last=t0)
    news_payload(session, t0)
    assert "news" not in {f.key for f in freshness.check(session, t0)}
    monkeypatch.setattr(freshness.settings(), "news_enabled", True)
    assert not {f.key: f for f in freshness.check(session, t0 + timedelta(hours=5))}["news"].stale
    freshness.check(session, t0 + timedelta(hours=7))
    (alert,) = [a for a in alerts.open_alerts(session, "stale") if a.key == "news"]
    assert alert.severity == "warning"
    session.expire_all()
    freshness.check(session, t0 + timedelta(hours=25))
    (alert,) = [a for a in alerts.open_alerts(session, "stale") if a.key == "news"]
    assert alert.severity == "critical"


def test_bronnen_bekeken_om_is_the_oldest_discovery_and_one_failing_source_makes_it_stale(
    session, monkeypatch
):
    monkeypatch.setattr(freshness.settings(), "news_enabled", True)
    monkeypatch.setattr(freshness.settings(), "anthropic_api_key", "")
    now = datetime(2026, 10, 20, 14, 5, tzinfo=UTC)
    news_source(session, "1908.nl", last=now - timedelta(minutes=20))
    news_source(session, "vi.nl", last=now - timedelta(minutes=40))
    status = freshness.news_status(session, now)
    assert status.checked_at == now - timedelta(minutes=40)
    assert status.blocked == "waiting_key" and status.stale  # no key: extraction blocked
    monkeypatch.setattr(freshness.settings(), "anthropic_api_key", "sk")
    from topscout.ingest import news

    monkeypatch.setattr(news, "blocked", lambda *a, **k: None)
    assert not freshness.news_status(session, now).stale
    news_source(session, "ed.nl", last=now - timedelta(hours=9), failing=now - timedelta(hours=7))
    status = freshness.news_status(session, now)
    assert status.stale and status.checked_at == now - timedelta(hours=9)


def test_a_paused_source_has_no_staleness_watch(session, monkeypatch):
    """fcupdate.nl, behind a Cloudflare check for everyone since 2026-11-17, is paused:
    no stale alert, and the one already open resolves."""
    now = datetime.now(UTC)
    freshness.check(session, now)
    assert "fcupdate" in {a.key for a in alerts.open_alerts(session, "stale")}
    monkeypatch.setattr(freshness.settings(), "paused_sources", "fcupdate")
    assert "fcupdate" not in {f.key for f in freshness.check(session, now)}
    assert "fcupdate" not in {a.key for a in alerts.open_alerts(session, "stale")}
    assert "blessuresenschorsingen" in {a.key for a in alerts.open_alerts(session, "stale")}
