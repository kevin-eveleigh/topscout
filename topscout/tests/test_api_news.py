"""Opstellingsnieuws on Deze week (slice 7): the switch-off contract (R22), groups and the
kickoff cut-off (DR3, R16), blocks, clashes (DR2, R27), history and withdrawn claims
(DR5), confirmed-lineup marks against the audit's rule (DR6, R19), counts and who sees it.

Round 5 of the coach world: the deadline (Friday 18:00 UTC) is C0–C4's kickoff, C5–C3
plays Saturday 14:00 UTC, C1–C2 Sunday 10:00 UTC."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from topscout.api import deps
from topscout.api.app import app
from topscout.coach import news_feed, selection
from topscout.coach.week import week_view
from topscout.core import auth
from topscout.core import models as m
from topscout.core.db import session_scope
from topscout.ingest import audit, news

import coach_world as cw
import projection_world as pw

DEADLINE = pw.deadline(5)
BEFORE = DEADLINE - timedelta(hours=30)  # Thursday


class Feed:
    def __init__(self, session, *, owner=False):
        self.session = session
        self.world = cw.build(session)
        self.user = cw.user(session, "vriend@example.nl", owner=owner)
        selection.set_squad(session, self.user.id, cw.squad_ids(self.world), pw.SEASON_START)
        self.fixtures = sorted(self.world.fixtures[5], key=lambda f: f.kickoff_at)
        self.friday, self.saturday, self.sunday = self.fixtures
        self.sources = {}
        self.n = 0
        for name, trust in (("1908.nl", "trusted"), ("VI", "watch"), ("ED", "watch")):
            src = m.NewsSource(
                name=name,
                base_url=f"https://www.{name.lower()}",
                kind="club_blog",
                discovery="rss",
                discovery_url=f"https://www.{name.lower()}/feed",
                enabled=True,
                trust=trust,
                created_at=pw.SEASON_START,
                updated_at=pw.SEASON_START,
                last_discovery_at=BEFORE,
            )
            session.add(src)
            session.flush()
            art = m.NewsArticle(
                source_id=src.id,
                url=f"https://www.{name.lower()}/nieuws/a",
                discovered_at=pw.SEASON_START,
            )
            session.add(art)
            session.flush()
            self.sources[name] = (src, art)

    def p(self, club: int, slot: int) -> int:
        return self.world.players[(club, slot)].id

    def claim(self, source, pid, fixture, value, at, **kw):
        src, art = self.sources[source]
        self.n += 1
        kind = "role" if value in ("start", "bench", "not_in_squad") else "availability"
        club = next(i for (i, _), p in self.world.players.items() if p.id == pid)
        c = m.NewsClaim(
            article_id=art.id,
            source_id=src.id,
            player_id=pid,
            club_id=self.world.clubs[club].id,
            fixture_id=fixture.id,
            kind=kind,
            value=value,
            quote=f"citaat {self.n}",
            observation_type="x",
            first_seen_at=at,
            available_at=at,
            ordering_at=at,
            extractor_version="t",
            claim_key=f"k{self.n}",
            created_at=at,
            **kw,
        )
        self.session.add(c)
        self.session.flush()
        return c

    def view(self, now):
        return week_view(self.session, self.user.id, now)


@pytest.fixture
def news_on(monkeypatch):
    s = news_feed.freshness.settings()
    monkeypatch.setattr(s, "news_enabled", True)
    monkeypatch.setattr(s, "news_feed", "everyone")
    monkeypatch.setattr(news, "blocked", lambda *a, **k: None)  # extraction runs


def shift_to_now(session, world):
    """Round 5's deadline two days from the wall clock (the API reads it)."""
    from datetime import UTC, datetime

    from sqlalchemy import update

    delta = datetime.now(UTC).replace(microsecond=0) + timedelta(days=2) - pw.deadline(5)
    for r in world.rounds.values():
        r.deadline_at += delta
    for fixtures in world.fixtures.values():
        for fx in fixtures:
            fx.kickoff_at += delta
    session.execute(update(m.MarketListing).values(valid_from=m.MarketListing.valid_from + delta))
    session.flush()


def sign_in(client, email="vriend@example.nl") -> None:
    with session_scope() as s:
        user = s.scalar(select(m.AppUser).where(m.AppUser.email == email))
        token = auth.start_session(s, user)
    client.cookies.set(deps.COOKIE, token)


# --- R22: the switch-off contract ---------------------------------------------------------------

BEFORE_SLICE_7 = {
    "round", "deadline_at", "deadline_moved_from", "captain_factor", "has_team",
    "last_synced_at", "squad_updated_at", "recommendation", "selection", "availability",
    "last_round",
}  # fmt: skip


def test_switched_off_the_week_payload_is_exactly_as_before(session, monkeypatch):
    world = cw.build(session)
    shift_to_now(session, world)
    uid = cw.user(session, "vriend@example.nl").id
    selection.set_squad(session, uid, cw.squad_ids(world), pw.SEASON_START)
    p = world.players[(1, 9)].id
    session.add(m.AvailabilityState(player_id=p, status="out", reason="injury",
                                    changed_at=pw.SEASON_START))  # fmt: skip
    session.commit()
    deps.reset_limits()
    with TestClient(app, base_url="https://testserver") as client:
        sign_in(client)
        off = client.get("/api/week")
        s = news_feed.freshness.settings()
        monkeypatch.setattr(s, "news_enabled", True)  # on, but the feed is the owner's only
        on_for_owner = client.get("/api/week")
    assert off.status_code == 200
    body = off.json()
    assert set(body) == BEFORE_SLICE_7
    assert body["availability"][0].keys() == {
        "player_id",
        "name",
        "club",
        "status",
        "reason",
        "expected_return",
        "changed_at",
    }
    assert json.loads(on_for_owner.content) == body  # a friend sees nothing new


def test_with_news_on_the_payload_gains_the_feed_and_counts_only_with_reports(session, news_on):
    f = Feed(session)
    empty = f.view(BEFORE)["news"]
    assert empty == {"checked_at": BEFORE, "stale": False, "counts": {}, "groups": []}
    f.claim("VI", f.p(1, 9), f.sunday, "bench", BEFORE - timedelta(hours=2))
    assert f.view(BEFORE)["news"]["counts"] == {str(f.p(1, 9)): 1}


def test_the_feed_is_the_owners_alone_until_it_opens(session, monkeypatch):
    s = news_feed.freshness.settings()
    monkeypatch.setattr(s, "news_enabled", True)
    friend = Feed(session)
    assert "news" not in friend.view(BEFORE)
    friend.user.is_owner = True
    session.flush()
    assert "news" in friend.view(BEFORE)


# --- groups, blocks and the kickoff cut-off -----------------------------------------------------


def test_before_the_deadline_one_group_after_it_the_rest_of_the_round_and_the_next(
    session, news_on
):
    f = Feed(session)
    sat_player, sun_player = f.p(3, 9), f.p(2, 9)
    f.claim("VI", sat_player, f.saturday, "bench", BEFORE - timedelta(hours=1))
    f.claim("1908.nl", sun_player, f.sunday, "start", BEFORE - timedelta(hours=3))
    groups = f.view(BEFORE)["news"]["groups"]
    assert [(g["round"], g["ongoing"]) for g in groups] == [(5, False)]
    assert [b["player_id"] for b in groups[0]["blocks"]] == [sat_player, sun_player]  # newest first
    # A Saturday claim about Sunday's match, after Friday's deadline (R16).
    after = DEADLINE + timedelta(hours=16)  # Saturday 10:00 UTC
    f.claim("ED", sun_player, f.sunday, "not_in_squad", after - timedelta(hours=1))
    nxt = next(
        x for x in f.world.fixtures[6] if f.world.clubs[0].id in (x.home_club_id, x.away_club_id)
    )
    f.claim("VI", f.p(0, 9), nxt, "bench", after - timedelta(hours=2))
    groups = f.view(after)["news"]["groups"]
    assert [(g["round"], g["ongoing"]) for g in groups] == [(5, True), (6, False)]
    assert [b["fixture_id"] for b in groups[0]["blocks"]] == [f.sunday.id, f.saturday.id]
    # Each block leaves at its own kickoff; the round's group when its last match starts.
    groups = f.view(f.saturday.kickoff_at)["news"]["groups"]
    assert [b["fixture_id"] for b in groups[0]["blocks"]] == [f.sunday.id]
    groups = f.view(f.sunday.kickoff_at)["news"]["groups"]
    assert [(g["round"], g["ongoing"]) for g in groups] == [(6, False)]


def test_a_block_shows_each_sources_latest_claim_per_kind_roles_first_with_history(
    session, news_on
):
    f = Feed(session)
    pid = f.p(2, 9)
    old = f.claim("VI", pid, f.sunday, "start", BEFORE - timedelta(hours=10))
    new = f.claim("VI", pid, f.sunday, "bench", BEFORE - timedelta(hours=5))
    old.status, old.superseded_by_id = "superseded", new.id
    f.claim("VI", pid, f.sunday, "available", BEFORE - timedelta(hours=2))
    session.flush()
    (block,) = f.view(BEFORE)["news"]["groups"][0]["blocks"]
    assert [(c["kind"], c["value"]) for c in block["claims"]] == [
        ("role", "bench"),
        ("availability", "available"),
    ]
    assert [(h["value"], h["at"]) for h in block["history"]] == [("start", old.ordering_at)]
    assert block["clash"] is False  # fit again, but on the bench: no clash
    assert block["claims"][0]["trusted"] is False  # VI is still on watch: "gerucht"


def test_a_withdrawn_claim_stays_struck_and_no_older_one_takes_its_place(session, news_on):
    f = Feed(session)
    pid = f.p(2, 9)
    old = f.claim("VI", pid, f.sunday, "start", BEFORE - timedelta(hours=10))
    new = f.claim("VI", pid, f.sunday, "bench", BEFORE - timedelta(hours=5))
    old.status, old.superseded_by_id = "superseded", new.id
    new.status, new.withdrawn_at = "withdrawn", BEFORE - timedelta(hours=1)
    session.flush()
    news = f.view(BEFORE)["news"]
    (block,) = news["groups"][0]["blocks"]
    assert [(c["value"], c["withdrawn_at"]) for c in block["claims"]] == [
        ("bench", BEFORE - timedelta(hours=1))
    ]
    assert news["counts"] == {}  # nothing current to link to


@pytest.mark.parametrize(
    ("a", "b", "clashes"),
    [
        ("start", "bench", True),  # same kind
        ("start", "out", True),  # in the squad and out of it (R27)
        ("not_in_squad", "available", True),
        ("bench", "available", False),  # "traint weer mee" + "op de bank"
        ("start", "doubtful", False),  # doubtful never clashes with a role claim
        ("doubtful", "out", True),  # but it does with another availability value
        ("bench", "bench", False),
    ],
)
def test_the_clash_rule(a, b, clashes):
    kind = lambda v: "role" if v in ("start", "bench", "not_in_squad") else "availability"  # noqa: E731
    assert news_feed.clash([(kind(a), a), (kind(b), b)]) is clashes


def test_a_confirmed_lineup_marks_each_claim_with_the_audits_verdict(session, news_on):
    f = Feed(session)
    pid = f.p(2, 9)  # C2's forward, on the bench in the confirmed lineup
    f.claim("VI", pid, f.sunday, "bench", BEFORE)
    f.claim("ED", pid, f.sunday, "out", BEFORE, reason="injury")
    f.claim("1908.nl", pid, f.sunday, "doubtful", BEFORE)
    at = f.sunday.kickoff_at - timedelta(minutes=45)
    lu = m.Lineup(fixture_id=f.sunday.id, source="scorito", kind="confirmed", observed_at=at,
                  last_seen_at=at, content_hash="c", provenance="scorito",
                  bench_listed_home=True, bench_listed_away=True)  # fmt: skip
    session.add(lu)
    session.flush()
    for (i, slot), p in f.world.players.items():
        club = f.world.clubs[i].id
        if club in (f.sunday.home_club_id, f.sunday.away_club_id):
            role = (
                "bench" if p.id == pid or slot == 1 else "starting" if slot in pw.STARTERS else None
            )
            if role:
                side = "home" if club == f.sunday.home_club_id else "away"
                session.add(m.LineupPlayer(lineup_id=lu.id, side=side, role=role,
                                           player_id=p.id, name=p.name))  # fmt: skip
    session.flush()
    (block,) = f.view(at + timedelta(minutes=1))["news"]["groups"][0]["blocks"]
    assert block["confirmed"] == "bench"
    marks = {c["value"]: c["mark"] for c in block["claims"]}
    assert marks == {"bench": "right", "out": "wrong", "doubtful": None}
    for value, mark in marks.items():  # the same rule the leaderboard scores with
        verdict = audit.claim_outcome(value, "bench")
        assert (verdict if verdict != "undetermined" else None) == mark


def test_stale_and_blocked_show_in_the_feed(session, news_on, monkeypatch):
    f = Feed(session)
    monkeypatch.setattr(news, "blocked", lambda *a, **k: "waiting_key")
    feed = f.view(BEFORE)["news"]
    assert feed["stale"] is True and feed["checked_at"] == BEFORE  # no key: extraction waits
