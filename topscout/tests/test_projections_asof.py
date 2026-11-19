"""The as-of layer never lets a later listing, signal, lineup, odds quote or appearance
into a fold (slice 4: leakage tests)."""

from __future__ import annotations

from datetime import timedelta

from topscout.core import models as m
from topscout.projections.asof import build_inputs

import projection_world as pw

CUTOFF = pw.deadline(4)  # round 4's deadline: rounds 1-3 are history
LATER = CUTOFF + timedelta(minutes=1)
EARLIER = CUTOFF - timedelta(hours=1)


def world(session):
    return pw.build(session, played_rounds=6)


def signal(w, player, status, at, **kw):
    return m.AvailabilitySignal(
        season_id=w.season.id,
        player_id=player.id,
        source="blessuresenschorsingen",
        subject=str(player.id),
        status=status,
        observed_at=at,
        last_seen_at=kw.pop("last_seen_at", at),
        content_hash=f"{player.id}-{status}-{at}",
        provenance="blessuresenschorsingen",
        **kw,
    )


def lineup(fixture, kind, at):
    return m.Lineup(
        fixture_id=fixture.id,
        source="sportsgambler",
        kind=kind,
        observed_at=at,
        last_seen_at=at,
        content_hash=f"{fixture.id}-{kind}-{at}",
        provenance="sportsgambler",
    )


def test_only_matches_played_before_the_cutoff_are_history(session):
    w = world(session)
    inputs = build_inputs(session, w.season, CUTOFF, (4,))
    seen = {a.fixture_id for a in inputs.appearances}
    before = {f.id for n in (1, 2, 3) for f in w.fixtures[n]}
    assert seen == before  # round 4 kicks off at the cutoff itself; 5-6 are later
    results = {f.id: f.played for f in inputs.fixtures}
    assert all(results[f.id] for f in w.fixtures[3])
    # Rounds 4-6 were played too, but after the cutoff: their scores stay hidden.
    assert not any(results[f.id] for n in (4, 5, 6) for f in w.fixtures[n])
    assert all(f.home_score is None for f in inputs.fixtures if f.round_number >= 4)
    assert {f.round_number for f in inputs.fixtures} == set(range(1, 35))  # the schedule


def test_listings_are_the_market_at_the_cutoff(session):
    w = world(session)
    newcomer = m.Player(name="Signed later", provenance="manual")
    departed = m.Player(name="Left before", provenance="manual")
    session.add_all([newcomer, departed])
    session.flush()
    repriced = w.players[(0, 9)]
    moved = w.players[(5, 10)]
    old = session.query(m.MarketListing).filter_by(player_id=repriced.id).one()
    old.valid_to = LATER
    moved_old = session.query(m.MarketListing).filter_by(player_id=moved.id).one()
    moved_old.valid_to = EARLIER
    session.add_all([
        m.MarketListing(season_id=w.season.id, player_id=newcomer.id, club_id=w.clubs[0].id,
                        position="MID", price=1_000_000, valid_from=LATER, provenance="manual"),
        m.MarketListing(season_id=w.season.id, player_id=departed.id, club_id=w.clubs[0].id,
                        position="MID", price=1_000_000, valid_from=pw.SEASON_START,
                        valid_to=EARLIER, provenance="manual"),
        m.MarketListing(season_id=w.season.id, player_id=repriced.id, club_id=w.clubs[0].id,
                        position="FWD", price=9_000_000, valid_from=LATER, provenance="manual"),
        m.MarketListing(season_id=w.season.id, player_id=moved.id, club_id=w.clubs[1].id,
                        position="FWD", price=2_000_000, valid_from=EARLIER, provenance="manual"),
    ])  # fmt: skip
    session.flush()
    listings = {x.player_id: x for x in build_inputs(session, w.season, CUTOFF, (4,)).listings}
    assert newcomer.id not in listings and departed.id not in listings
    assert listings[repriced.id].price == old.price  # the later price change is invisible
    assert listings[moved.id].club_id == w.clubs[1].id
    assert listings[moved.id].club_since == EARLIER  # a new spell at his new club
    assert listings[w.players[(0, 0)].id].club_since == pw.SEASON_START - timedelta(days=30)
    assert len(listings) == 72


def test_signals_lineups_odds_and_stats_by_observation_time(session):
    w = world(session)
    p, q = w.players[(0, 9)], w.players[(1, 9)]
    fixture = w.fixtures[4][0]
    session.add_all([
        signal(w, p, "doubtful", EARLIER, last_seen_at=LATER, play_probability=0.5),
        signal(w, p, "out", LATER),  # the injury is news after the deadline
        signal(w, q, "out", LATER),
    ])  # fmt: skip
    early = lineup(fixture, "predicted", EARLIER - timedelta(days=1))
    late = lineup(fixture, "confirmed", LATER)
    session.add_all([early, late])
    session.flush()
    club0 = [w.players[(0, slot)] for slot in pw.STARTERS]  # p among them
    session.add_all([
        *(m.LineupPlayer(lineup_id=lu.id, side="home", role="starting", player_id=x.id, name="x")
          for lu in (early, late) for x in club0 if not (lu is late and x is p)),
        m.LineupPlayer(lineup_id=late.id, side="home", role="bench", player_id=p.id, name="p"),
        m.OddsQuote(fixture_id=fixture.id, source="odds-api", market_type="h2h", selection="home",
                    decimal_odds=1.8, fetched_at=EARLIER, provenance="odds_api"),
        m.OddsQuote(fixture_id=fixture.id, source="odds-api", market_type="h2h", selection="home",
                    decimal_odds=1.2, fetched_at=LATER, provenance="odds_api"),
        m.ClubSeasonStat(club_id=w.clubs[0].id, season_id=w.season.id, source="scorito",
                         as_of=LATER, stats={}, provenance="scorito"),
    ])  # fmt: skip
    session.flush()
    inputs = build_inputs(session, w.season, CUTOFF, (4,))
    assert [(s.player_id, s.status) for s in inputs.signals] == [(p.id, "doubtful")]
    assert [(x.kind, x.verdict(p.id)) for x in inputs.lineups] == [("predicted", "starting")]
    assert [o.decimal_odds for o in inputs.odds] == [1.8]
    assert inputs.club_stats == ()
    # A minute later all of it is known.
    after = build_inputs(session, w.season, LATER, (4,))
    assert {(s.player_id, s.status) for s in after.signals} >= {(p.id, "out"), (q.id, "out")}
    assert [(x.kind, x.verdict(p.id)) for x in after.lineups] == [
        ("predicted", "starting"),  # every covering version: the model picks (core.lineups)
        ("confirmed", "bench"),
    ]
    assert len(after.odds) == 2 and len(after.club_stats) == 1


def test_the_prior_season_is_history_too(session):
    prior = pw.build(session, played_rounds=34, slug="2025-26", year=2025)
    w = world(session)
    inputs = build_inputs(session, w.season, CUTOFF, (4,))
    assert inputs.prior_season_id == prior.season.id
    seasons = {a.season_id for a in inputs.appearances}
    assert seasons == {prior.season.id, w.season.id}
    # The prior season's schedule is not a target: only its played matches come along.
    assert all(f.played for f in inputs.fixtures if f.season_id == prior.season.id)


def test_components_follow_scoritos_breakdown(session):
    w = world(session)
    inputs = build_inputs(session, w.season, CUTOFF, (4,))
    striker = w.players[(0, 9)].id
    rows = [a for a in inputs.appearances if a.player_id == striker]
    assert rows and all(sum(v for _, v in a.components) == a.points for a in rows)
    assert any(dict(a.components).get("attack", 0) > 0 for a in rows)


def test_expected_goals_only_for_matches_before_the_cutoff(session):
    w = world(session)
    pw.add_xg(session, w, range(1, 7))
    inputs = build_inputs(session, w.season, CUTOFF, (4,))
    with_xg = {f.round_number for f in inputs.fixtures if f.home_xg is not None}
    assert with_xg == {1, 2, 3}  # rounds 4-6 have xG in the table, but after the cutoff
    assert all(a.xg is not None and a.xa is not None for a in inputs.appearances)
