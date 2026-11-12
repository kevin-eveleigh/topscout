"""The signal audit (slice 6): each source's statement at the deadline against who played,
lineups against the actual starters, and flip-flops."""

from __future__ import annotations

from datetime import timedelta

import pytest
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


# --- news claims (slice 7): one outcome rule and the leaderboard ------------------------------

OUTCOME_TABLE = {
    # R23's table, with R24's not_starting column (a confirmed XI without a bench)
    "start": ("right", "wrong", "wrong", "undetermined", "wrong"),
    "bench": ("wrong", "right", "wrong", "undetermined", "undetermined"),
    "not_in_squad": ("wrong", "wrong", "right", "undetermined", "undetermined"),
    "out": ("wrong", "wrong", "right", "undetermined", "undetermined"),
    "available": ("right", "right", "wrong", "undetermined", "undetermined"),
    "doubtful": ("undetermined",) * 5,
}


@pytest.mark.parametrize(
    ("value", "squad", "expected"),
    [
        (value, squad, expected)
        for value, row in OUTCOME_TABLE.items()
        for squad, expected in zip(audit.SQUAD_STATES, row, strict=True)
    ],
)
def test_claim_outcome_follows_the_table(value, squad, expected):
    assert audit.claim_outcome(value, squad) == expected


def lineup(session, f, kind, at, starters, bench=(), side="home", listed=None):
    lu = m.Lineup(
        fixture_id=f.id,
        source="sportsgambler",
        kind=kind,
        observed_at=at,
        last_seen_at=at,
        content_hash=f"{kind}{at}",
        provenance="sportsgambler",
        bench_listed_home=listed if side == "home" else None,
        bench_listed_away=listed if side == "away" else None,
    )
    session.add(lu)
    session.flush()
    for role, players in (("starting", starters), ("bench", bench)):
        for p in players:
            session.add(
                m.LineupPlayer(lineup_id=lu.id, side=side, role=role, player_id=p.id, name=p.name)
            )
    session.flush()
    return lu


def test_a_confirmed_xi_proves_absence_only_with_its_bench(session):
    world = pw.build(session, played_rounds=4)
    f = next(x for x in world.fixtures[5] if world.clubs[0].id == x.home_club_id)
    xi = [world.players[(0, s)] for s in pw.STARTERS]
    at = f.kickoff_at - timedelta(minutes=40)
    lineup(session, f, "confirmed", at, xi)
    (view,) = audit.lineup_views(session, [f.id], "confirmed")[(f.id, "home")]
    keeper2 = world.players[(0, 1)]
    assert audit.lineup_squad(view, keeper2.id) == "not_starting"
    assert audit.lineup_squad(view, xi[0].id) == "start"
    lineup(session, f, "confirmed", at + timedelta(minutes=5), xi, [world.players[(0, 1)]])
    views = audit.lineup_views(session, [f.id], "confirmed")[(f.id, "home")]
    assert audit.lineup_squad(views[-1], keeper2.id) == "bench"
    assert audit.lineup_squad(views[-1], world.players[(1, 1)].id) == "absent"


def news_claim(session, world, source, player, f, value, at, **kw):
    kind = "role" if value in ("start", "bench", "not_in_squad") else "availability"
    c = m.NewsClaim(
        article_id=kw.pop("article_id"),
        source_id=source.id,
        player_id=player.id,
        club_id=kw.pop("club_id", world.club(0).id),
        fixture_id=f.id,
        kind=kind,
        value=value,
        quote="q",
        observation_type="x",
        first_seen_at=at,
        available_at=kw.pop("available_at", at),
        ordering_at=at,
        extractor_version="t",
        claim_key=f"{source.id}{player.id}{f.id}{value}{at}",
        created_at=at,
        **kw,
    )
    session.add(c)
    session.flush()
    return c


@pytest.fixture
def newsworld(session):
    import news_world as nw

    world = nw.build(session, played_rounds=6)
    art = nw.article(session, world.sources["1908"], "x", discovered=pw.deadline(5))
    vi = nw.article(session, world.sources["vi"], "y", discovered=pw.deadline(5))
    return world, art.id, vi.id


def board(session, world, window="lineup"):
    rows = audit.leaderboard(session, world.pw.season.id, pw.deadline(8), window)
    return {r["name"]: r for r in rows}


def test_an_unused_substitute_makes_an_out_claim_wrong(session, newsworld):
    world, art, _ = newsworld
    f = next(
        x for x in world.pw.fixtures[5] if world.club(0).id in (x.home_club_id, x.away_club_id)
    )
    keeper2 = world.pw.players[(0, 1)]
    # An injury site covers the club (it lists someone else), so the baseline is known.
    at = pw.deadline(5) - timedelta(days=4)
    session.add(signal(world.pw, world.pw.players[(0, 11)], "out", "fcupdate", at))
    session.add(
        m.Appearance(
            fixture_id=f.id,
            player_id=keeper2.id,
            club_id=world.club(0).id,
            minutes=0,
            started=False,
            provenance="manual",
        )
    )
    news_claim(
        session,
        world,
        world.sources["1908"],
        keeper2,
        f,
        "out",
        pw.deadline(5) - timedelta(days=2),
        article_id=art,
        reason="injury",
    )
    row = board(session, world)["1908.nl"]
    assert (row["scored"], row["wrong"], row["gain"]) == (1, 1, -1)


def test_an_early_right_call_gains_and_a_late_one_does_not(session, newsworld):
    world, art, _ = newsworld
    f = next(
        x for x in world.pw.fixtures[5] if world.club(0).id in (x.home_club_id, x.away_club_id)
    )
    keeper2 = world.pw.players[(0, 1)]  # never in the squad: absent
    signal_at = pw.deadline(5) - timedelta(days=1)
    xi = [world.pw.players[(0, s)] for s in pw.STARTERS]
    side = "home" if f.home_club_id == world.club(0).id else "away"
    lineup(session, f, "predicted", signal_at - timedelta(days=3), xi, [keeper2], side=side)
    news_claim(
        session,
        world,
        world.sources["1908"],
        keeper2,
        f,
        "not_in_squad",
        signal_at - timedelta(days=1),
        article_id=art,
    )
    # A second source says the same after an injury site already listed him out.
    session.add(signal(world.pw, keeper2, "out", "fcupdate", signal_at))
    session.flush()
    news_claim(
        session,
        world,
        world.sources["vi"],
        keeper2,
        f,
        "not_in_squad",
        signal_at + timedelta(hours=1),
        article_id=_,
        club_id=world.club(0).id,
    )
    rows = board(session, world)
    assert (rows["1908.nl"]["gain"], rows["1908.nl"]["first"]) == (1, 1)
    assert rows["VI"]["gain"] == 0 and rows["VI"]["agreeing"] == 1


def test_earliness_runs_on_when_the_claim_reached_us_not_its_published_time(session, newsworld):
    """R8 (the owner, 2026-11-12): published before the confirmed lineup but in our hands
    only after it, a call is no longer early; it still counts as right."""
    world, art, _ = newsworld
    f = next(
        x for x in world.pw.fixtures[5] if world.club(0).id in (x.home_club_id, x.away_club_id)
    )
    keeper2 = world.pw.players[(0, 1)]
    xi = [world.pw.players[(0, s)] for s in pw.STARTERS]
    side = "home" if f.home_club_id == world.club(0).id else "away"
    lineup(session, f, "predicted", f.kickoff_at - timedelta(days=2), xi, [keeper2], side=side)
    lineup(session, f, "confirmed", f.kickoff_at - timedelta(minutes=40), xi, side=side)
    news_claim(
        session,
        world,
        world.sources["1908"],
        keeper2,
        f,
        "not_in_squad",
        f.kickoff_at - timedelta(minutes=60),
        available_at=f.kickoff_at - timedelta(minutes=20),
        article_id=art,
    )
    row = board(session, world, "captain")["1908.nl"]
    assert (row["scored"], row["right"], row["gain"], row["first"]) == (1, 1, 0, 0)


def test_a_claim_that_reached_us_after_the_window_closed_is_not_in_it(session, newsworld):
    world, art, _ = newsworld
    f = next(
        x for x in world.pw.fixtures[5] if world.club(0).id in (x.home_club_id, x.away_club_id)
    )
    keeper2 = world.pw.players[(0, 1)]
    xi = [world.pw.players[(0, s)] for s in pw.STARTERS]
    side = "home" if f.home_club_id == world.club(0).id else "away"
    lineup(session, f, "predicted", f.kickoff_at - timedelta(days=2), xi, [keeper2], side=side)
    news_claim(
        session,
        world,
        world.sources["1908"],
        keeper2,
        f,
        "not_in_squad",
        f.kickoff_at - timedelta(minutes=30),
        available_at=f.kickoff_at + timedelta(minutes=10),
        article_id=art,
    )
    for window in audit.WINDOWS:
        row = board(session, world, window)["1908.nl"]
        assert (row["scored"], row["pending"]) == (0, 0), window


def test_a_bench_call_against_a_prediction_without_a_bench_has_an_unknown_baseline(
    session, newsworld
):
    world, art, _ = newsworld
    f = next(x for x in world.pw.fixtures[5] if world.club(0).id == x.home_club_id)
    xi = [world.pw.players[(0, s)] for s in pw.STARTERS[1:]] + [world.pw.players[(0, 1)]]
    lineup(session, f, "predicted", pw.deadline(5) - timedelta(days=3), xi)  # no bench listed
    starter = world.pw.players[(0, 0)]  # predicted out of the XI, started
    news_claim(
        session,
        world,
        world.sources["1908"],
        starter,
        f,
        "bench",
        pw.deadline(5) - timedelta(days=2),
        article_id=art,
    )
    row = board(session, world)["1908.nl"]
    assert row["scored"] == 1 and row["informative"] == 0 and row["unknown_baseline"] == 1


def test_a_warning_is_scored_on_its_own_and_a_wrong_one_lowers_the_gain(session, newsworld):
    world, art, _ = newsworld
    f = next(
        x for x in world.pw.fixtures[5] if world.club(0).id in (x.home_club_id, x.away_club_id)
    )
    captain = world.pw.players[(0, 9)]  # he started
    bench = news_claim(
        session,
        world,
        world.sources["1908"],
        captain,
        f,
        "bench",
        f.kickoff_at - timedelta(hours=20),
        article_id=art,
    )
    session.add(
        m.Notification(
            kind="captain_news",
            key="captain_news:1",
            due_at=f.kickoff_at,
            created_at=f.kickoff_at,
            sent_at=f.kickoff_at - timedelta(hours=19),
            context={
                "claim": {
                    "claim_id": bench.id,
                    "source_id": world.sources["1908"].id,
                    "player_id": captain.id,
                    "club_id": world.club(0).id,
                    "fixture_id": f.id,
                    "value": "bench",
                }
            },
        )
    )
    # The source corrects itself before kickoff: its run is right now, the warning stays wrong.
    news_claim(
        session,
        world,
        world.sources["1908"],
        captain,
        f,
        "start",
        f.kickoff_at - timedelta(hours=2),
        article_id=art,
    )
    row = board(session, world, "captain")["1908.nl"]
    assert (row["warnings_sent"], row["warnings_right"]) == (1, 0)
    assert row["right"] == 1 and row["gain"] == -1  # the start call was no news; the warning was


def test_the_report_gets_a_news_section_only_with_claims(session, newsworld):
    world, art, _ = newsworld
    since = pw.deadline(4)
    assert "## News sources" not in audit.render(audit.run(session, since, pw.deadline(8)))
    f = next(
        x for x in world.pw.fixtures[5] if world.club(0).id in (x.home_club_id, x.away_club_id)
    )
    news_claim(
        session,
        world,
        world.sources["1908"],
        world.pw.players[(0, 1)],
        f,
        "out",
        pw.deadline(5) - timedelta(days=2),
        article_id=art,
        reason="injury",
    )
    text = audit.render(audit.run(session, since, pw.deadline(8)))
    assert "## News sources" in text and "| 1908.nl | watch | 1 |" in text
