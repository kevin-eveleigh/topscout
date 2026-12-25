"""Scorito adapters on real payloads (round 7 of 2026-27, fetched by the legacy app):
raw -> parse -> upserts with provenance, point-in-time listings, reparse (D4)."""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from sqlalchemy import func, select

from engine.ruleset import load_ruleset
from topscout.core import alerts
from topscout.core import models as m
from topscout.ingest import service
from topscout.ingest.parsers import PARSERS
from topscout.ingest.parsers.scorito_market import Prices

from payloads import ROUND7_MATCHES, SCORITO_ROUND7, body, ingest, load

UEDA = 39085  # left the market 2026-09-01 (design: Constraints)


def count(session, model, *where) -> int:
    return session.scalar(select(func.count()).select_from(model).where(*where))


def pool(session, at: datetime) -> set[int]:
    """Scorito player ids on the market at `at`: the draft pool's membership."""
    ml = m.MarketListing
    return set(
        session.scalars(
            select(m.Player.scorito_player_id)
            .join(ml, ml.player_id == m.Player.id)
            .where(ml.valid_from <= at, (ml.valid_to.is_(None)) | (ml.valid_to > at))
        )
    )


def test_a_round_ingests_end_to_end(session):
    reports = ingest(session, *SCORITO_ROUND7)
    assert all(r is not None for r in reports.values()), reports

    season = session.scalar(select(m.Season))
    assert (season.slug, season.scorito_market_id, season.scorito_event_id) == ("2026-27", 312, 806)
    rounds = {r.number: r for r in session.scalars(select(m.Round))}
    assert len(rounds) == 34
    assert rounds[8].deadline_at == datetime(2026, 10, 9, 18, tzinfo=UTC)
    assert rounds[22].deadline_at == datetime(2027, 2, 12, 19, tzinfo=UTC)
    assert (rounds[7].scorito_captain_factor, rounds[11].scorito_captain_factor) == (2, 3)
    assert rounds[7].scorito_match_of_week_id == 64627

    phases = {p.scorito_game_phase_id: p for p in session.scalars(select(m.GamePhase))}
    assert phases[1133].budget == 48_000_000 and phases[1134].budget == 50_000_000
    assert phases[1134].deadline_at == datetime(2027, 2, 5, 19, tzinfo=UTC)
    assert phases[1133].squad == {"GK": 2, "DEF": 5, "MID": 6, "FWD": 5}

    assert count(session, m.Club) == 18
    fixtures = session.scalars(select(m.Fixture)).all()
    assert len(fixtures) == 9
    assert {f.round_id for f in fixtures} == {rounds[7].id}
    assert all(f.status == "played" and f.home_score is not None for f in fixtures)

    # Every lineup player of every match, with Scorito's official points on those who played.
    apps = session.scalars(select(m.Appearance)).all()
    assert len(apps) > 9 * 22
    # Players off the Scorito market (youth, late signings) play but score no Scorito points.
    played = [a for a in apps if a.minutes > 0]
    scored = [a for a in played if a.points_total is not None]
    assert len(scored) / len(played) > 0.9
    assert not reports["points_7346"].pending  # every points row found its appearance
    assert sum(a.goals for a in apps) + sum(a.own_goals for a in apps) == sum(
        f.home_score + f.away_score for f in fixtures
    )
    breakdown = session.scalars(select(m.PointsBreakdown)).all()
    assert {b.points_type for b in breakdown} == set(range(1, 15))
    by_app: dict[int, int] = {}
    for b in breakdown:
        by_app[b.appearance_id] = by_app.get(b.appearance_id, 0) + b.points
    assert all(a.points_total == by_app[a.id] for a in apps if a.id in by_app)


def test_every_normalized_row_says_where_it_came_from(session):
    ingest(session, *SCORITO_ROUND7)
    for model in (m.Round, m.GamePhase, m.Club, m.Player, m.MarketListing, m.Fixture, m.Appearance):
        rows = session.scalars(select(model)).all()
        assert rows, model
        for row in rows:
            assert row.provenance == "scorito", model
            assert row.raw_payload_id is not None and row.parser_version.startswith("scorito."), (
                model
            )
    assert count(session, m.PointsBreakdown, m.PointsBreakdown.raw_payload_id.is_(None)) == 0
    raws = session.scalars(select(m.RawPayload)).all()
    assert all(r.parsed_at and r.parse_error is None and r.parser_version for r in raws)


def test_listings_are_point_in_time(session):
    """Ueda is in the pool at the old optimizer's last run (08-31) and gone at the lock."""
    ingest(session, *SCORITO_ROUND7)
    assert UEDA in pool(session, datetime(2026, 8, 31, 18, tzinfo=UTC))
    assert UEDA not in pool(session, datetime(2026, 9, 4, 18, tzinfo=UTC))
    listings = session.scalars(
        select(m.MarketListing)
        .join(m.Player)
        .where(m.Player.scorito_player_id == UEDA)
        .order_by(m.MarketListing.valid_from)
    ).all()
    # His price rise on 07-07 is a closed listing plus a new one, never an overwrite.
    assert [(x.price, x.valid_to is None) for x in listings] == [
        (5_500_000, False),
        (6_000_000, False),
    ]
    assert listings[1].valid_to == datetime(2026, 9, 1, 6, 57, 39, 508960, tzinfo=UTC)
    assert 400 < len(pool(session, datetime(2026, 9, 4, 18, tzinfo=UTC))) < 500


def test_the_result_does_not_depend_on_arrival_order(session):
    """Prices before the player list: pending first, filled in by the follow-up."""
    first = ingest(session, "market_structure", "teams", "prices_0903")
    assert first["prices_0903"].pending["player"] > 400
    assert count(session, m.MarketListing) == 0
    ingest(session, "team_players")
    assert count(session, m.MarketListing) == 740


def test_legacy_listings_are_claimed_not_duplicated(session):
    ingest(session, "market_structure", "teams", "team_players")
    season = session.scalar(select(m.Season))
    player = session.scalar(select(m.Player).where(m.Player.scorito_player_id == UEDA))
    club = session.scalar(select(m.Club).where(m.Club.scorito_team_id == 2))
    session.add(
        m.MarketListing(
            season_id=season.id, player_id=player.id, club_id=club.id, position="FWD",
            price=6_000_000, valid_from=datetime(2026, 7, 7, 9, 16, 26, tzinfo=UTC),
            provenance="legacy_import", legacy_id=4242,
        )
    )  # fmt: skip
    session.flush()
    ingest(session, "prices_0903")
    rows = session.scalars(
        select(m.MarketListing).where(m.MarketListing.player_id == player.id)
    ).all()
    assert len(rows) == 2
    claimed = next(r for r in rows if r.legacy_id == 4242)
    assert (claimed.provenance, claimed.scorito_contract_id) == ("scorito", 55877)
    assert claimed.valid_to is not None


def test_a_parse_failure_writes_nothing(session):
    ingest(session, "market_structure", "teams", "team_players")
    contracts = json.loads(load("prices_0903").body)
    contracts[-1]["price"] = 0  # one bad row at the very end
    bad = load("prices_0903", content=json.dumps(contracts).encode())
    stored = service.store(session, bad, "test")
    assert service.parse(session, stored.raw_payload_id) is None
    assert count(session, m.MarketListing) == 0
    raw = session.get(m.RawPayload, stored.raw_payload_id)
    assert "price 0" in raw.parse_error and raw.parser_version == "scorito.prices@1"
    assert [a.key for a in alerts.open_alerts(session, "parse_error")] == ["scorito.prices"]

    ingest(session, "prices_0903")  # the good payload resolves the alert
    assert count(session, m.MarketListing) == 740
    assert alerts.open_alerts(session, "parse_error") == []


def test_same_content_only_moves_last_seen(session):
    ingest(session, "market_structure")
    later = datetime(2026, 9, 22, tzinfo=UTC)
    again = service.store(session, load("market_structure", fetched_at=later), "test")
    assert (again.created, again.needs_parse) == (False, False)
    raw = session.get(m.RawPayload, again.raw_payload_id)
    assert raw.last_seen_at == later and raw.fetched_at < later


def test_content_that_comes_back_is_parsed_again(session):
    """A, B, A: the third sighting must win, or the old B would stay in force."""
    ingest(session, "market_structure", "teams", "team_players")
    a = service.store(session, load("prices_0903"), "test")
    b = service.store(
        session, load("prices_0831", fetched_at=datetime(2026, 9, 5, tzinfo=UTC)), "test"
    )
    assert a.needs_parse and b.needs_parse
    service.parse(session, a.raw_payload_id)
    service.parse(session, b.raw_payload_id)
    back = service.store(
        session, load("prices_0903", fetched_at=datetime(2026, 9, 6, tzinfo=UTC)), "test"
    )
    assert (back.created, back.needs_parse) == (False, True)


class DoubledPrices(Prices):
    """A deliberately wrong parser: every price twice what Scorito says."""

    version = 1

    def parse(self, body, params):
        return [{**c, "price": c["price"] * 2} for c in super().parse(body, params)]


class FixedPrices(Prices):
    version = 2


def test_reparse_after_a_version_bump_corrects_the_rows(session, monkeypatch):
    monkeypatch.setitem(PARSERS, "scorito.prices", DoubledPrices())
    ingest(session, *SCORITO_ROUND7)
    ueda = select(m.MarketListing.price, m.MarketListing.parser_version).join(m.Player).where(
        m.Player.scorito_player_id == UEDA, m.MarketListing.valid_to.is_not(None)
    ).order_by(m.MarketListing.valid_from)  # fmt: skip
    assert session.execute(ueda).all()[-1] == (12_000_000, "scorito.prices@1")

    run = m.ProjectionRun(
        season_id=session.scalar(select(m.Season.id)), purpose="draft", model="v3-test",
        as_of=datetime(2026, 9, 10, tzinfo=UTC), provenance="topscout",
    )  # fmt: skip
    old = m.ProjectionRun(
        season_id=run.season_id, purpose="draft", model="v3-test",
        as_of=datetime(2026, 7, 1, tzinfo=UTC), provenance="topscout",
    )  # fmt: skip
    session.add_all([run, old])
    session.flush()

    monkeypatch.setitem(PARSERS, "scorito.prices", FixedPrices())
    report = service.reparse(session, "scorito.prices", since=datetime(2026, 8, 1, tzinfo=UTC))
    assert report["payloads"] == 2 and report["failed"] == 0
    assert session.execute(ueda).all()[-1] == (6_000_000, "scorito.prices@2")
    assert (
        count(session, m.MarketListing, m.MarketListing.parser_version != "scorito.prices@2") == 0
    )
    # Runs that could have read the re-parsed prices are flagged; the older one isn't.
    assert report["projection_runs_marked_stale"] == 1
    session.refresh(run)
    session.refresh(old)
    assert run.stale_since is not None and "scorito.prices" in run.stale_reason
    assert old.stale_since is None


def test_reparse_by_source_prefix_replays_everything(session):
    ingest(session, *SCORITO_ROUND7)
    before = count(session, m.Appearance)
    report = service.reparse(session, "scorito")
    assert report["failed"] == 0 and report["payloads"] == len(SCORITO_ROUND7)
    assert count(session, m.Appearance) == before


def test_unknown_source_is_refused(session):
    with pytest.raises(ValueError, match="unknown source"):
        service.reparse(session, "nope")


def test_a_match_scorito_leaves_live_long_after_full_time_is_played(session):
    ingest(session, *SCORITO_ROUND7[:9])  # up to the round's matches
    data = json.loads(body("matches_7346"))
    stuck = data["Content"][0]
    stuck.update(Status=1, MatchPhaseType=3, PlayMinute="90 + 4'")
    kickoff = datetime.fromisoformat(stuck["MatchDate"]).replace(tzinfo=UTC)

    def status_seen_at(at: datetime) -> str:
        content = json.dumps(data).encode()
        stored = service.store(
            session, load("matches_7346", fetched_at=at, content=content), "test"
        )
        service.parse(session, stored.raw_payload_id, followups=False)
        fixture = session.scalar(
            select(m.Fixture).where(m.Fixture.scorito_match_id == stuck["MatchId"])
        )
        session.refresh(fixture)
        return fixture.status

    assert status_seen_at(kickoff + timedelta(hours=1, minutes=55)) == "live"  # stoppage time
    stuck["PlayMinute"] = "67'"
    assert status_seen_at(kickoff + timedelta(hours=18)) == "live"  # suspended, not over
    stuck["PlayMinute"] = "90 + 4'"
    assert status_seen_at(kickoff + timedelta(hours=18)) == "played"


def test_match_overview_stats(session):
    ingest(session, *SCORITO_ROUND7)
    fixture = session.scalar(select(m.Fixture).where(m.Fixture.scorito_match_id == 64724))
    assert (fixture.home_score, fixture.away_score) == (1, 1)
    apps = session.scalars(select(m.Appearance).where(m.Appearance.fixture_id == fixture.id)).all()
    starters = [a for a in apps if a.started]
    assert len(starters) == 22
    keepers_full = [a for a in starters if a.minutes == 90 and a.goals_conceded == 1]
    assert keepers_full  # a 1-1: whoever played it all conceded one
    assert not any(a.clean_sheet for a in starters if a.minutes == 90)
    assert len(ROUND7_MATCHES) == count(session, m.Fixture)


def test_ruleset_parity_reports_the_known_lock_mismatch(session):
    """Scorito's gamePhase says the second-half team deadline is 2027-02-05; the ruleset
    (from Scorito's info page and round data) says round 22's, 2027-02-12. Parity reports
    it, never overwrites. This September payload still says 50M for the second half, which
    Scorito lowered to 45M when the window opened (ruleset v3): parity flags that too."""
    from topscout.ingest import parity

    ingest(session, *SCORITO_ROUND7)
    results = {c.key: c for c in parity.run(session)}
    failing = sorted(k for k, c in results.items() if not c.ok)
    assert failing == ["second:budget", "second:lock_deadline", "second:lock_round"]
    assert "ruleset 45000000, Scorito 50000000" in results["second:budget"].summary
    assert "2027-02-05 19:00 UTC" in results["second:lock_deadline"].summary
    assert "ruleset 22 (deadline 2027-02-12 19:00 UTC)" in results["second:lock_round"].summary
    assert "no round's deadline" in results["second:lock_round"].summary
    assert results["first:lock_deadline"].ok and results["first:lock_round"].ok
    assert results["first:budget"].ok
    assert results["captain_factors"].ok  # rounds 7 and 11 are known in this fixture
    assert {a.key for a in alerts.open_alerts(session, "ruleset_parity")} == {
        "2026-27:second:budget", "2026-27:second:lock_deadline", "2026-27:second:lock_round",
    }  # fmt: skip

    # Amending the ruleset (a new version) leaves an accepted mismatch accepted.
    for a in alerts.open_alerts(session, "ruleset_parity"):
        alerts.acknowledge(session, a.id)
    amended = dataclasses.replace(load_ruleset("2026-27"), version=99)
    with patch.object(parity, "load_ruleset", lambda _slug: amended):
        parity.run(session)
    assert alerts.open_alerts(session, "ruleset_parity", unacknowledged=True) == []
    session.expire_all()  # raise_alert writes in SQL; reload the rows
    still_open = alerts.open_alerts(session, "ruleset_parity")
    assert all(a.details["ruleset_version"] == 99 for a in still_open)

    # A wrong captain factor from Scorito's side is caught too; fixed, it resolves.
    r7 = session.scalar(select(m.Round).where(m.Round.number == 7))
    r7.scorito_captain_factor = 3
    assert not {c.key: c for c in parity.run(session)}["captain_factors"].ok
    r7.scorito_captain_factor = 2
    parity.run(session)
    assert len(alerts.open_alerts(session, "ruleset_parity")) == 3
