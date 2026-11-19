"""What a club's lineup says about its players (core.lineups): the one rule the model, the
alerts, the news feed and the signal audit read."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from topscout.core import lineups
from topscout.core import models as m
from topscout.core.lineups import ABSENT, BENCH, NOT_STARTING, STARTING, Lineups, Side

import projection_world as pw

T0 = datetime(2026, 11, 22, 13, 0, tzinfo=UTC)


def side(lid, *, kind="confirmed", minutes=0, starters=11, listed=True, roles=None, s="home"):
    return Side(
        lineup_id=lid, fixture_id=1, side=s, source="sportsgambler", kind=kind,
        observed_at=T0 + timedelta(minutes=minutes), starters=starters, bench_listed=listed,
        roles=roles if roles is not None else {7: STARTING, 8: BENCH},
    )  # fmt: skip


def test_the_verdict_on_a_player():
    assert side(1).verdict(7) == STARTING and side(1).verdict(8) == BENCH
    assert side(1).verdict(9) == ABSENT  # the bench is listed and he is not on it
    assert side(1, listed=False).verdict(9) == NOT_STARTING  # an XI alone proves no absence


def test_a_side_is_covered_by_eight_named_starters_unmatched_names_included():
    # 8 starters named, only one of them matched to a player: still the club's XI.
    few_matched = side(1, starters=8, roles={7: STARTING})
    assert few_matched.covered and Lineups([few_matched]).latest(1, "home", "confirmed")
    assert Lineups([side(2, starters=7)]).latest(1, "home", "confirmed") is None


def test_confirmed_beats_predicted_and_the_newest_covering_version_counts():
    predicted = side(1, kind="predicted", minutes=30)
    first, second = side(2, minutes=0), side(3, minutes=10, roles={8: STARTING})
    partial = side(4, minutes=20, starters=5)  # newer, but covers too little to count
    lu = Lineups([predicted, first, second, partial])
    assert lu.counting(1, "home") == second
    assert lu.counting(1, "home", at=T0 + timedelta(minutes=5)) == first  # as of a time
    assert lu.counting(1, "home", at=T0 - timedelta(minutes=1)) is None
    assert lu.latest(1, "home", "predicted") == predicted
    assert lu.counting(1, "away") is None
    assert lu.confirmed_fixtures() == {1}
    assert lu.confirmed_fixtures(at=T0 - timedelta(minutes=1)) == set()


def stored(session, f, kind, at, starters, bench=(), *, listed=None, unmatched=0):
    lu = m.Lineup(
        fixture_id=f.id, source="sportsgambler", kind=kind, observed_at=at, last_seen_at=at,
        content_hash=f"{kind}{at}", provenance="sportsgambler", bench_listed_home=listed,
    )  # fmt: skip
    session.add(lu)
    session.flush()
    for role, players in (("starting", starters), ("bench", bench)):
        for p in players:
            session.add(
                m.LineupPlayer(lineup_id=lu.id, side="home", role=role, player_id=p.id, name=p.name)
            )
    for i in range(unmatched):
        session.add(
            m.LineupPlayer(lineup_id=lu.id, side="home", role="starting", name=f"Youth {i}")
        )
    session.flush()
    return lu


def test_stored_lineups_load_per_side_with_their_bench(session):
    world = pw.build(session, played_rounds=4)
    f = next(x for x in world.fixtures[5] if world.clubs[0].id == x.home_club_id)
    xi = [world.players[(0, s)] for s in pw.STARTERS]
    keeper2 = world.players[(0, 1)]
    at = f.kickoff_at - timedelta(minutes=40)
    stored(session, f, "confirmed", at, xi)
    lu = lineups.load(session, [f.id])
    assert lu.latest(f.id, "home", "confirmed").verdict(keeper2.id) == NOT_STARTING
    assert lu.latest(f.id, "away", "confirmed") is None  # the version names no away side
    stored(session, f, "confirmed", at + timedelta(minutes=5), xi, [keeper2])
    lu = lineups.load(session, [f.id])
    newest = lu.latest(f.id, "home", "confirmed")
    assert newest.verdict(keeper2.id) == BENCH and newest.verdict(xi[0].id) == STARTING
    assert newest.verdict(world.players[(1, 1)].id) == ABSENT  # a bench row lists the bench
    then = lineups.load(session, [f.id], until=at).latest(f.id, "home", "confirmed")
    assert then.verdict(keeper2.id) == NOT_STARTING  # as of the first version
    # Four starters we couldn't name still make the club's XI.
    stored(session, f, "predicted", at, xi[:7], unmatched=4, listed=False)
    predicted = lineups.load(session, [f.id]).latest(f.id, "home", "predicted")
    assert predicted.starters == 11 and predicted.verdict(xi[8].id) == NOT_STARTING
