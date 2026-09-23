"""One-time import of the legacy Laravel Topcoach SQLite into TopScout's Postgres.

Read-only on the source. Every row gets provenance `legacy_import`, its legacy id, and no
raw payload (the legacy app kept parsed rows only). The whole import is one transaction,
and `replace=True` deletes a previous legacy import first, so it can be re-run.

What comes over is what projections and backtests need (design Open Question 4): the
game (seasons, rounds, clubs, players, fixtures, appearances with points), the market as
point-in-time listings, odds as fetched, season-stat snapshots dated by when they were
fetched, and the legacy projection and backtest runs as the baseline (D3, T5). The old
app's per-user and optimizer tables stay behind.

Legacy caveats kept visible in the report: a listing's club is the player's registration
for that season (else his current club), and his position is his current one; the legacy
app kept no history of either.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import delete, insert, select
from sqlalchemy.orm import Session

from topscout.core import models as m

LEGACY = "legacy_import"
CHUNK = 5000


@dataclass
class ImportReport:
    counts: Counter = field(default_factory=Counter)
    skipped: Counter = field(default_factory=Counter)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"counts": dict(self.counts), "skipped": dict(self.skipped), "notes": self.notes}


class LegacyImportError(RuntimeError):
    pass


def ts(value: str | None) -> datetime | None:
    """Legacy datetimes are naive UTC strings ('2026-09-04 18:00:00')."""
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace(" ", "T"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def day(value: str | None) -> date | None:
    return date.fromisoformat(value[:10]) if value else None


def ext(row: sqlite3.Row, key: str) -> Any:
    raw = row["external_ids"]
    return json.loads(raw).get(key) if raw else None


def js(value: str | None) -> Any:
    return json.loads(value) if value else None


def num(value: Any) -> Decimal | None:
    return None if value is None else Decimal(str(value))


def chunks(rows: list[dict], size: int = CHUNK) -> Iterator[list[dict]]:
    for i in range(0, len(rows), size):
        yield rows[i : i + size]


def connect(path: Path) -> sqlite3.Connection:
    if not path.exists():
        raise LegacyImportError(f"legacy database not found: {path}")
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


class _Importer:
    def __init__(self, src: sqlite3.Connection, session: Session, report: ImportReport):
        self.src, self.session, self.report = src, session, report
        self.ids: dict[str, dict[int, int]] = {}

    def rows(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return self.src.execute(sql, tuple(params)).fetchall()

    def put(self, model: type[m.Base], rows: list[dict], *, name: str | None = None) -> None:
        """Insert rows; for tables with a legacy id, remember legacy id -> new id."""
        name = name or model.__tablename__
        mapping: dict[int, int] = {}
        for batch in chunks(rows):
            if hasattr(model, "legacy_id") and hasattr(model, "id"):
                stmt = insert(model).returning(
                    model.id, model.legacy_id, sort_by_parameter_order=True
                )
                for new_id, legacy_id in self.session.execute(stmt, batch):
                    mapping[legacy_id] = new_id
            else:
                self.session.execute(insert(model), batch)
        self.ids[name] = mapping
        self.report.counts[name] += len(rows)

    def ref(self, table: str, legacy_id: int | None) -> int | None:
        return None if legacy_id is None else self.ids[table].get(legacy_id)

    # --- the game -----------------------------------------------------------

    def seasons(self) -> None:
        markets = {
            r["season_id"]: int(r["name"]) for r in self.rows("select season_id, name from markets")
        }
        rows = [
            {
                "legacy_id": r["id"],
                "slug": f"{r['year_start']}-{str(r['year_end'])[2:]}",
                "name": r["name"],
                "year_start": r["year_start"],
                "scorito_event_id": r["scorito_event_id"],
                "scorito_market_id": markets.get(r["id"]) or r["scorito_market_id"],
                "provenance": LEGACY,
            }
            for r in self.rows("select * from seasons order by id")
        ]
        self.put(m.Season, rows)

    def rounds(self) -> None:
        rows = [
            {
                "legacy_id": r["id"],
                "season_id": self.ref("season", r["season_id"]),
                "number": r["order"],
                "name": r["name"],
                "deadline_at": ts(r["deadline_at"]),
                "starts_at": ts(r["starts_at"]),
                "scorito_market_round_id": ext(r, "scorito_market_round_id"),
                "scorito_captain_factor": r["captain_factor"],
                "provenance": LEGACY,
            }
            for r in self.rows("select * from market_rounds order by id")
        ]
        self.put(m.Round, rows)

    def clubs(self) -> None:
        rows = [
            {
                "legacy_id": r["id"],
                "name": r["name"],
                "short_name": r["short_name"],
                "scorito_team_id": ext(r, "scorito_team_id"),
                "aliases": js(r["aliases"]) or [],
                "provenance": LEGACY,
            }
            for r in self.rows("select * from clubs order by id")
        ]
        self.put(m.Club, rows)

    def players(self) -> None:
        rows = [
            {
                "legacy_id": r["id"],
                "name": r["name"],
                "display_name": r["display_name"],
                "birth_date": day(r["birth_date"]),
                "nationality": r["nationality_code"],
                "scorito_player_id": ext(r, "scorito_player_id"),
                "provenance": LEGACY,
            }
            for r in self.rows("select * from players order by id")
        ]
        self.put(m.Player, rows)

    def listings(self) -> None:
        season_of_market = {
            r["id"]: r["season_id"] for r in self.rows("select id, season_id from markets")
        }
        registered = {
            (r["season_id"], r["player_id"]): r["club_id"]
            for r in self.rows("select season_id, player_id, club_id from player_registrations")
        }
        players = {r["id"]: r for r in self.rows("select id, club_id, position from players")}
        rows, fallback_club = [], 0
        for r in self.rows("select * from player_price_history order by id"):
            season = season_of_market[r["market_id"]]
            player = players[r["player_id"]]
            club = registered.get((season, r["player_id"]))
            if club is None:
                club, fallback_club = player["club_id"], fallback_club + 1
            rows.append({
                "legacy_id": r["id"],
                "season_id": self.ref("season", season),
                "player_id": self.ref("player", r["player_id"]),
                "club_id": self.ref("club", club),
                "position": player["position"],
                "price": r["price"],
                "valid_from": ts(r["start_at"]),
                "valid_to": ts(r["end_at"]),
                "scorito_team_player_id": ext(r, "scorito_team_player_id"),
                "provenance": LEGACY,
            })  # fmt: skip
        self.put(m.MarketListing, rows)
        self.report.notes.append(
            f"market_listing: {fallback_club} listings took the player's current club "
            "(no registration for that season); every listing takes the current position."
        )

    def fixtures(self) -> None:
        round_of = {
            r["fixture_id"]: r["market_round_id"]
            for r in self.rows("select fixture_id, market_round_id from market_round_fixtures")
        }
        rows = [
            {
                "legacy_id": r["id"],
                "season_id": self.ref("season", r["season_id"]),
                "round_id": self.ref("round", round_of.get(r["id"])),
                "home_club_id": self.ref("club", r["home_club_id"]),
                "away_club_id": self.ref("club", r["away_club_id"]),
                "kickoff_at": ts(r["kickoff_at"]),
                "status": r["status"],
                "home_score": r["home_score"],
                "away_score": r["away_score"],
                "scorito_match_id": ext(r, "scorito_match_id"),
                "provenance": LEGACY,
            }
            for r in self.rows("select * from fixtures order by id")
        ]
        self.put(m.Fixture, rows)

    def appearances(self) -> None:
        rows = []
        for r in self.rows("select * from player_appearances order by id"):
            fixture = self.ref("fixture", r["fixture_id"])
            if fixture is None:
                self.report.skipped["appearance: unknown fixture"] += 1
                continue
            rows.append({
                "legacy_id": r["id"],
                "fixture_id": fixture,
                "player_id": self.ref("player", r["player_id"]),
                "club_id": self.ref("club", r["club_id"]),
                "minutes": r["minutes"],
                "started": bool(r["started"]),
                "goals": r["goals"],
                "assists": r["assists"],
                "own_goals": r["own_goals"],
                "penalties_scored": r["penalties_scored"],
                "penalties_missed": r["penalties_missed"],
                "penalties_saved": r["penalties_saved"],
                "yellow_cards": r["yellow_cards"],
                "red_cards": r["red_cards"],
                "clean_sheet": bool(r["clean_sheet"]),
                "goals_conceded": r["goals_conceded"],
                "xg": num(r["xg"]),
                "xa": num(r["xa"]),
                "points_total": r["scorito_points_total"],
                "provenance": LEGACY,
            })  # fmt: skip
        self.put(m.Appearance, rows)
        breakdown = []
        for r in self.rows("select * from appearance_points_breakdown order by id"):
            appearance = self.ref("appearance", r["appearance_id"])
            if appearance is None:
                self.report.skipped["points_breakdown: unknown appearance"] += 1
                continue
            breakdown.append(
                {
                    "appearance_id": appearance,
                    "points_type": r["points_type"],
                    "points": r["points"],
                }
            )
        self.put(m.PointsBreakdown, breakdown)

    def odds(self) -> None:
        rows = [
            {
                "legacy_id": r["id"],
                "fixture_id": self.ref("fixture", r["fixture_id"]),
                "source": r["source"],
                "bookmaker": r["bookmaker"],
                "market_type": r["market_type"],
                "selection": r["selection"],
                "line": num(r["line"]),
                "decimal_odds": num(r["decimal_odds"]),
                "fetched_at": ts(r["fetched_at"]),
                "provenance": LEGACY,
            }
            for r in self.rows("select * from fixture_market_quotes order by id")
        ]
        self.put(m.OddsQuote, rows)

    def season_stats(self) -> None:
        skip = {
            "id",
            "player_id",
            "club_id",
            "season_id",
            "source",
            "external_ids",
            "created_at",
            "updated_at",
        }

        def stats(r: sqlite3.Row) -> dict[str, Any]:
            # sqlite3.Row iterates values, not keys, so .keys() is needed here.
            return {k: r[k] for k in r.keys() if k not in skip and r[k] is not None}  # noqa: SIM118

        self.put(m.PlayerSeasonStat, [
            {
                "legacy_id": r["id"],
                "player_id": self.ref("player", r["player_id"]),
                "season_id": self.ref("season", r["season_id"]),
                "source": r["source"],
                "as_of": ts(r["updated_at"] or r["created_at"]),
                "stats": stats(r),
                "provenance": LEGACY,
            }
            for r in self.rows("select * from player_season_stats order by id")
        ])  # fmt: skip
        self.put(m.ClubSeasonStat, [
            {
                "legacy_id": r["id"],
                "club_id": self.ref("club", r["club_id"]),
                "season_id": self.ref("season", r["season_id"]),
                "source": r["source"] or "unknown",
                "as_of": ts(r["updated_at"] or r["created_at"]),
                "stats": stats(r),
                "provenance": LEGACY,
            }
            for r in self.rows("select * from club_season_stats order by id")
        ])  # fmt: skip

    # --- the baseline ---------------------------------------------------------

    def projections(self) -> None:
        self.put(m.ProjectionRun, [
            {
                "legacy_id": r["id"],
                "season_id": self.ref("season", r["season_id"]),
                "purpose": r["purpose"],
                "model": "legacy-laravel",
                "as_of": ts(r["as_of"]),
                "params": js(r["params"]) or {},
                "completed_at": ts(r["completed_at"]),
                "provenance": LEGACY,
            }
            for r in self.rows("select * from projection_runs order by id")
        ])  # fmt: skip
        rows = []
        for r in self.rows("select * from player_projections order by id"):
            rows.append({
                "projection_run_id": self.ref("projection_run", r["projection_run_id"]),
                "player_id": self.ref("player", r["player_id"]),
                "round_id": self.ref("round", r["market_round_id"]),
                "xp": num(r["round_xp"]),
                "band": num(r["xp_band"]),
                "expected_minutes": num(r["expected_minutes"]),
                "p_start": None,
                "p_play": None,
                "components": {
                    "cohort": r["cohort"],
                    "xp_per_90": str(r["xp_per_90"]),
                    "club_multiplier": str(r["club_multiplier"]),
                    "legacy": js(r["components"]),
                },
            })  # fmt: skip
        self.put(m.PlayerRoundProjection, rows)

    def backtests(self) -> None:
        self.put(m.BacktestRun, [
            {
                "legacy_id": r["id"],
                "season_id": self.ref("season", r["season_id"]),
                "policy_version": r["policy_version"],
                "params": js(r["params"]) or {},
                "metrics": js(r["metrics"]),
                "passed": None if r["passed"] is None else bool(r["passed"]),
                "completed_at": ts(r["completed_at"]),
                "provenance": LEGACY,
            }
            for r in self.rows("select * from projection_backtest_runs order by id")
        ])  # fmt: skip
        self.put(m.BacktestFold, [
            {
                "legacy_id": r["id"],
                "backtest_run_id": self.ref("backtest_run", r["projection_backtest_run_id"]),
                "round_id": self.ref("round", r["market_round_id"]),
                "projection_run_id": self.ref("projection_run", r["projection_run_id"]),
                "deadline_at": ts(r["deadline_at"]),
                "status": r["status"],
                "skip_reason": r["skip_reason"],
                "coverage": js(r["coverage"]),
            }
            for r in self.rows("select * from projection_backtest_folds order by id")
        ])  # fmt: skip


# Delete order for --replace: children before parents.
_LEGACY_TABLES = (
    m.BacktestFold, m.BacktestRun, m.PlayerRoundProjection, m.ProjectionRun,
    m.ClubSeasonStat, m.PlayerSeasonStat, m.OddsQuote, m.PointsBreakdown, m.Appearance,
    m.Fixture, m.MarketListing, m.Round, m.Player, m.Club, m.Season,
)  # fmt: skip


def _clear(session: Session) -> None:
    for model in _LEGACY_TABLES:
        if hasattr(model, "provenance"):
            session.execute(delete(model).where(model.provenance == LEGACY))
        elif model is m.BacktestFold:
            session.execute(delete(model).where(model.legacy_id.is_not(None)))
    # points_breakdown and player_round_projection go with their parents (ON DELETE CASCADE).


def run(sqlite_path: Path, session: Session, *, replace: bool = False) -> ImportReport:
    """Import everything in one transaction (the caller's session commits)."""
    if session.scalar(select(m.Season.id).where(m.Season.provenance == LEGACY).limit(1)):
        if not replace:
            raise LegacyImportError("a legacy import already exists; pass replace=True to redo it")
        claimed = [
            model.__tablename__
            for model in _LEGACY_TABLES
            if hasattr(model, "provenance")
            and session.scalar(
                select(model.id)
                .where(model.legacy_id.is_not(None), model.provenance != LEGACY)
                .limit(1)
            )
        ]
        if claimed:
            # Slice 3's parsers took these rows over (they keep their legacy_id); deleting
            # the import would leave them behind and a re-import would duplicate them.
            raise LegacyImportError(
                f"legacy rows were claimed by ingest ({', '.join(claimed)}); refusing to replace"
            )
        _clear(session)
    report = ImportReport()
    with connect(sqlite_path) as src:
        imp = _Importer(src, session, report)
        for step in (
            imp.seasons, imp.rounds, imp.clubs, imp.players, imp.listings, imp.fixtures,
            imp.appearances, imp.odds, imp.season_stats, imp.projections, imp.backtests,
        ):  # fmt: skip
            step()
    return report
