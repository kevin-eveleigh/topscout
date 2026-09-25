"""The signal audit (slice 6): each source's statement at the deadline against who played,
lineups against the actual starters, and flip-flops."""

from __future__ import annotations

from datetime import timedelta

from topscout.core import models as m
from topscout.ingest import audit

import projection_world as pw

SINCE = pw.deadline(6) - timedelta(hours=1)


def signal(world, player, status, source, at, prob=None):
    return m.AvailabilitySignal(
        season_id=world.season.id, player_id=player.id, source=source, subject=str(player.id),
        status=status, play_probability=prob, observed_at=at, last_seen_at=at,
        content_hash=f"{player.id}{status}{source}{at}", provenance=source,
    )  # fmt: skip


def test_the_audit_scores_statements_lineups_and_flips(session):
    world = pw.build(session, played_rounds=6)
    starter, bench = world.players[(0, 9)], world.players[(0, 1)]
    before = pw.deadline(6) - timedelta(days=1)
    session.add_all([
        signal(world, starter, "doubtful", "blessuresenschorsingen", before, prob=0.75),
        signal(world, bench, "out", "fcupdate", before),
        # fcupdate flips the bench player back and forth after the deadline.
        signal(world, bench, "available", "fcupdate", before + timedelta(days=2)),
        signal(world, bench, "out", "fcupdate", before + timedelta(days=3)),
    ])  # fmt: skip
    f = next(x for x in world.fixtures[6] if world.clubs[0].id in (x.home_club_id, x.away_club_id))
    seen = f.kickoff_at - timedelta(minutes=50)
    lu = m.Lineup(fixture_id=f.id, source="sportsgambler", kind="confirmed", observed_at=seen,
                  last_seen_at=seen, content_hash="c", provenance="sportsgambler")  # fmt: skip
    session.add(lu)
    session.flush()
    for slot in pw.STARTERS:
        p = world.players[(0, slot)]
        session.add(m.LineupPlayer(lineup_id=lu.id, side="home", role="starting",
                                   player_id=p.id, name=p.name))  # fmt: skip
    session.flush()

    report = audit.run(session, SINCE, pw.deadline(8))
    rows = {(r["source"], r["bucket"]): r for r in report["accuracy"]["rows"]}
    assert report["accuracy"]["rounds"] == [6]
    doubtful = rows[("blessuresenschorsingen", "doubtful 75%")]
    assert (doubtful["n"], doubtful["started"]) == (1, 1)
    out = rows[("fcupdate", "out")]
    assert (out["n"], out["none"]) == (1, 1)
    assert rows[("combined", "not listed")]["n"] == len(world.players) // len(world.clubs) * 6 - 2
    confirmed = next(r for r in report["lineups"] if r["fixture"] == f.id)["confirmed"]
    assert (confirmed["right"], confirmed["first_seen_min"]) == (11, 50)
    assert [x["player"] for x in report["contradictions"]["flips"]] == [bench.name]

    text = audit.render(report)
    assert "| blessuresenschorsingen | doubtful 75% | 1 | 100% |" in text
    assert "confirmed**: 1 of" in text and "100% of named starters started" in text
