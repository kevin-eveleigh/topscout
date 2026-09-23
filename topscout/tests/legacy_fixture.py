"""A tiny synthetic legacy database on the real legacy schema (fixtures/legacy_schema.sql)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = Path(__file__).parent / "fixtures" / "legacy_schema.sql"


def build(path: Path) -> Path:
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA.read_text())

    def ins(table: str, **row) -> None:
        cols = ", ".join(f'"{c}"' for c in row)
        conn.execute(
            f'insert into "{table}" ({cols}) values ({", ".join("?" * len(row))})',
            tuple(row.values()),
        )

    ext = json.dumps
    ins(
        "seasons",
        id=1,
        league_id=1,
        name="2025-2026",
        slug="2025-2026",
        year_start=2025,
        year_end=2026,
        scorito_event_id=746,
    )
    ins(
        "seasons",
        id=2,
        league_id=1,
        name="2026-2027",
        slug="2026-2027",
        year_start=2026,
        year_end=2027,
        scorito_event_id=806,
        scorito_market_id=312,
    )
    ins("markets", id=1, season_id=1, name="291")
    ins("markets", id=2, season_id=2, name="312")
    for rid, market, season, order, deadline, factor in (
        (10, 1, 1, 33, "2026-05-08 18:00:00", 2),
        (11, 1, 1, 34, "2026-05-15 18:00:00", 3),
        (20, 2, 2, 5, "2026-09-04 18:00:00", 2),
    ):
        ins(
            "market_rounds",
            id=rid,
            market_id=market,
            season_id=season,
            order=order,
            name=str(order),
            captain_factor=factor,
            deadline_at=deadline,
            external_ids=ext({"scorito_market_round_id": 7000 + rid}),
        )
    for cid, short in ((1, "PSV"), (2, "AJA"), (3, "FEY")):
        ins(
            "clubs",
            id=cid,
            league_id=1,
            name=short,
            short_name=short,
            external_ids=ext({"scorito_team_id": cid}),
        )
    for pid, club, pos in ((1, 1, "FWD"), (2, 2, "MID"), (3, 3, "DEF"), (4, 1, "GK")):
        ins(
            "players",
            id=pid,
            club_id=club,
            name=f"Player {pid}",
            position=pos,
            price=1_000_000,
            external_ids=ext({"scorito_player_id": 900 + pid}),
        )
    # Player 1 played for AJA in 2025-26 (now PSV); players 3 and 4 are registered for 2026-27.
    ins("player_registrations", season_id=1, player_id=1, club_id=2)
    ins("player_registrations", season_id=2, player_id=3, club_id=3)
    ins("player_registrations", season_id=2, player_id=4, club_id=1)
    # Player 1 changes price in January; player 2 leaves the market; 3 and 4 are open.
    for hid, pid, market, price, start, end in (
        (1, 1, 1, 2_000_000, "2025-06-27 12:00:00", "2026-01-01 00:00:00"),
        (2, 1, 1, 2_500_000, "2026-01-01 00:00:00", None),
        (3, 2, 1, 1_500_000, "2025-06-27 12:00:00", "2026-02-01 00:00:00"),
        (4, 3, 2, 3_000_000, "2026-07-01 08:00:00", None),
        (5, 4, 2, 500_000, "2026-07-01 08:00:00", None),
    ):
        ins(
            "player_price_history",
            id=hid,
            player_id=pid,
            market_id=market,
            price=price,
            start_at=start,
            end_at=end,
            external_ids=ext({"scorito_team_player_id": 5000 + hid}),
        )
    ins(
        "fixtures",
        id=100,
        league_id=1,
        season_id=1,
        round=34,
        home_club_id=1,
        away_club_id=2,
        kickoff_at="2026-05-16 16:00:00",
        status="played",
        home_score=2,
        away_score=1,
        external_ids=ext({"scorito_match_id": 62676}),
    )
    ins("market_round_fixtures", market_round_id=11, fixture_id=100)
    ins(
        "player_appearances",
        id=1,
        player_id=1,
        season_id=1,
        fixture_id=100,
        club_id=1,
        minutes=90,
        goals=1,
        scorito_points_total=87,
        topcoach_points=87,
    )
    ins(
        "player_appearances",
        id=2,
        player_id=2,
        season_id=1,
        fixture_id=100,
        club_id=2,
        minutes=62,
        started=1,
        scorito_points_total=12,
        topcoach_points=12,
    )
    for aid, ptype, points in ((1, 1, 40), (1, 2, 47), (2, 1, 12)):
        ins("appearance_points_breakdown", appearance_id=aid, points_type=ptype, points=points)
    # One quote before round 34's deadline, one after it.
    for qid, fetched in ((1, "2026-05-14 10:00:00"), (2, "2026-05-16 15:00:00")):
        ins(
            "fixture_market_quotes",
            id=qid,
            fixture_id=100,
            season_id=1,
            source="odds-api",
            bookmaker="x",
            market_type="h2h",
            selection="home",
            decimal_odds=1.8,
            fetched_at=fetched,
        )
    ins(
        "player_season_stats",
        id=1,
        player_id=1,
        season_id=1,
        source="footystats",
        minutes=2800,
        xg=14.2,
        created_at="2026-07-18 15:00:00",
        updated_at="2026-07-18 15:35:05",
    )
    ins(
        "club_season_stats",
        id=1,
        season_id=2,
        club_id=1,
        source="scorito",
        wins=3,
        created_at="2026-09-21 16:00:00",
        updated_at="2026-09-21 16:26:56",
    )
    ins(
        "projection_runs",
        id=5,
        season_id=1,
        purpose="backtest",
        as_of="2026-05-15 18:00:00",
        params=ext({"data_mode": "historical_as_of"}),
        completed_at="2026-07-17 14:00:00",
    )
    ins(
        "projection_runs",
        id=6,
        season_id=2,
        purpose="draft",
        params=ext({"cutoff_round": 5}),
        completed_at="2026-08-29 09:55:51",
    )
    ins(
        "player_projections",
        projection_run_id=5,
        player_id=1,
        market_round_id=11,
        cohort="full_history",
        expected_minutes=85,
        xp_per_90=10.5,
        club_multiplier=1.1,
        round_xp=12.34,
        xp_band=1.85,
        components=ext({"base": 11.2}),
    )
    ins(
        "player_projections",
        projection_run_id=6,
        player_id=3,
        market_round_id=20,
        cohort="prior_only",
        expected_minutes=70,
        xp_per_90=6.1,
        club_multiplier=0.95,
        round_xp=4.4,
        xp_band=2.2,
    )
    ins(
        "projection_backtest_runs",
        id=1,
        season_id=1,
        market_id=1,
        status="completed",
        policy_version="rolling-origin-v1",
        params=ext({"rolling_origin": {"fold_size": 1}}),
        passed=1,
    )
    ins(
        "projection_backtest_folds",
        id=1,
        projection_backtest_run_id=1,
        market_round_id=11,
        projection_run_id=5,
        round_order=34,
        deadline_at="2026-05-15 18:00:00",
        status="completed",
    )
    conn.commit()
    conn.close()
    return path
