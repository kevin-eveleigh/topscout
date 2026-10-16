"""The signal audit (slice 6): each source's statement at the deadline against who played,
lineups against the actual starters, and flip-flops."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select, update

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


def test_a_match_without_its_minutes_yet_waits_and_rn_starts_at_round_n(session):
    """Round 8, 2026-10: Scorito had FEY-AZ, AJA-NEC and TEL-ADO played with points but every
    player at 0 minutes for days, and the audit read all their starters as unused (confirmed
    lineups 73% right instead of 100%). `--since r8` is round 7's deadline: round 7 never
    counts, its sources weren't collected yet."""
    world = pw.build(session, played_rounds=6)
    f = next(x for x in world.fixtures[6] if world.clubs[0].id in (x.home_club_id, x.away_club_id))
    session.execute(
        update(m.Appearance).where(m.Appearance.fixture_id == f.id).values(minutes=0, started=False)
    )
    seen = f.kickoff_at - timedelta(minutes=40)
    session.add(m.Lineup(fixture_id=f.id, source="sportsgambler", kind="confirmed",
                         observed_at=seen, last_seen_at=seen, content_hash="w",
                         provenance="sportsgambler"))  # fmt: skip
    session.flush()

    report = audit.run(session, pw.deadline(5), pw.deadline(8))
    assert report["accuracy"]["rounds"] == [6]
    assert report["accuracy"]["waiting"] == [f.id]
    per_club = len(world.players) // len(world.clubs)
    rows = {(r["source"], r["bucket"]): r for r in report["accuracy"]["rows"]}
    assert rows[("combined", "not listed")]["n"] == per_club * (len(world.clubs) - 2)
    assert f.id not in {r["fixture"] for r in report["lineups"]}
    assert len(report["lineups"]) == len(world.fixtures[6]) - 1
    assert "Left out until Scorito fills in their minutes (1)" in audit.render(report)


def test_a_name_scorito_took_off_the_market_is_not_unmatched(session):
    """Fortuna's Ramazan Bayram (2026-10): both sites list him, Scorito dropped him from the
    market on 2026-08-10. Nobody can pick him, so he isn't an unknown name."""
    world = pw.build(session, played_rounds=6)
    gone, club = world.players[(1, 5)], world.clubs[1]
    listing = session.scalar(select(m.MarketListing).where(m.MarketListing.player_id == gone.id))
    listing.valid_to = pw.deadline(5)
    at = pw.deadline(6) - timedelta(days=1)
    session.add_all([
        m.AvailabilitySignal(
            season_id=world.season.id, player_id=None, source="fcupdate", subject=name,
            source_player_name=name, club_id=club.id, status="out", observed_at=at,
            last_seen_at=at, content_hash=name, provenance="fcupdate",
        )
        for name in (gone.name, "Nobody Atall")
    ])  # fmt: skip
    session.flush()
    c = audit.run(session, SINCE, pw.deadline(8))["coverage"]["fcupdate"]
    assert c["off_market"] == [f"{gone.name} ({club.name})"]
    assert c["unmatched"] == [f"Nobody Atall ({club.name})"]
