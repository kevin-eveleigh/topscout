"""Fixtures, results, appearances and official points.

- `matches` owns the fixture row: teams, kickoff, status, score. Its params say which
  market round the batch belongs to, so the round link never depends on parse order.
- `match_overview` owns appearances: lineups, minutes and the match events.
  `goals_conceded` counts goals against the player's side while he was on the pitch, and
  `clean_sheet` is derived as none conceded over at least 60 minutes. Both are derived
  values: change them with a parser version bump and a reparse.
- `points` owns `points_breakdown` (Scorito's official points per category) and sets
  `appearance.points_total` to its sum.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import bindparam, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.ingest.parsers.base import (
    Context,
    ParseError,
    Parser,
    Report,
    id_map,
    need,
    season_for,
    upsert,
)
from topscout.ingest.parsers.lineups import Slot, write_lineup
from topscout.ingest.parsers.scorito_game import _content
from topscout.ingest.sources import scorito, web
from topscout.ingest.sources.scorito import utc

ROUND_KEYS = ("market_id", "market_round_id")

# MatchEventType codes (legacy ScoritoMatchSyncPipeline, checked on 2025-27 payloads).
GOAL, YELLOW, SECOND_YELLOW, RED, SUBSTITUTION, PENALTY_MISSED = 1, 2, 3, 4, 5, 6
OWN_GOAL, PENALTY = 17, 15  # MatchEventReasonType on a goal
CLEAN_SHEET_MINUTES = 60


def fixture_status(status: Any, phase: Any) -> str:
    status, phase = int(status or 0), int(phase or 0)
    if status == 2 and phase == 7:
        return "played"
    return "live" if status == 1 else "scheduled"


# Scorito sometimes leaves a finished match live for days with its clock at 90+ (round 8,
# 2026-10: FEY-AZ, AJA-NEC and TEL-ADO still live a day after the round). Past 90
# minutes and three hours after kickoff it has ended: the score stands. Its lineups may
# still have every player at 0 minutes until Scorito processes it; the model leaves
# such a match out of who plays, and the agent keeps fetching its lineups and points.
ENDED_AFTER = timedelta(hours=3)


def ended(minute: Any, kickoff: datetime, observed: datetime) -> bool:
    played = re.match(r"\s*(\d+)", str(minute or ""))
    return played is not None and int(played.group(1)) >= 90 and observed >= kickoff + ENDED_AFTER


class Matches(Parser):
    adapter = scorito.MATCHES
    # 2: a match stuck live long after full time is played. 3: reverted, as its
    # lineups (every player 0 minutes) made the model read its starters as dropped.
    # 4: again, now that the model leaves a match without minutes out (e7f0193).
    version = 4
    followups = (scorito.MATCH_OVERVIEW,)
    followup_keys = ROUND_KEYS
    # New kickoffs: re-check them against sportsgambler's latest calendar.
    followup_any = (web.SPORTSGAMBLER_LIST,)

    def parse(self, body: bytes, params: dict[str, Any]) -> list[dict[str, Any]]:
        data = _content(body)
        if not isinstance(data, list):
            raise ParseError("expected a list of matches")
        rows = []
        for match in data:
            kickoff = utc(match.get("MatchDate"))
            if kickoff is None:
                raise ParseError(f"match {match.get('MatchId')} has no date")
            rows.append(
                {
                    "match_id": int(need(match, "MatchId")),
                    "home": int(need(match, "HomeTeamId")),
                    "away": int(need(match, "AwayTeamId")),
                    "kickoff_at": kickoff,
                    "status": fixture_status(match.get("Status"), match.get("MatchPhaseType")),
                    "home_score": match.get("HomeScore"),
                    "away_score": match.get("AwayScore"),
                    "minute": match.get("PlayMinute"),
                }
            )
        return rows

    def apply(self, session: Session, parsed, ctx: Context) -> Report:
        report = Report()
        season = season_for(session, ctx.params)
        clubs = id_map(session, m.Club.scorito_team_id)
        round_id = session.scalar(
            select(m.Round.id).where(
                m.Round.scorito_market_round_id == ctx.params.get("market_round_id")
            )
        )
        rows = []
        for f in parsed:
            home, away = clubs.get(f["home"]), clubs.get(f["away"])
            if home is None or away is None:
                report.pending["club"] += 1
                continue
            row = {
                "scorito_match_id": f["match_id"],
                "season_id": season.id,
                "home_club_id": home,
                "away_club_id": away,
                "kickoff_at": f["kickoff_at"],
                "status": "played"
                if f["status"] == "live"
                and ended(f.get("minute"), f["kickoff_at"], ctx.observed_at)
                else f["status"],
                "home_score": f["home_score"],
                "away_score": f["away_score"],
                **ctx.stamp(),
            }
            if round_id is not None:
                row["round_id"] = round_id
            rows.append(row)
        # Rows with and without a round must not share one INSERT (different columns).
        for with_round in (True, False):
            batch = [r for r in rows if ("round_id" in r) is with_round]
            upsert(session, m.Fixture, batch, ["scorito_match_id"])
        report.counts["fixtures"] = len(rows)
        return report


@dataclass
class Overview:
    match_id: int
    lines: list[Line]
    started: bool
    formations: tuple[str | None, str | None]


@dataclass
class Line:
    player: int
    side: str
    started: bool
    minutes: int
    name: str = ""
    stats: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    goals_conceded: int = 0


class MatchOverview(Parser):
    adapter = scorito.MATCH_OVERVIEW
    version = 1
    followups = (scorito.POINTS,)
    followup_keys = ROUND_KEYS

    def parse(self, body: bytes, params: dict[str, Any]) -> Overview:
        data = _content(body)
        match_id = int(need(data, "Id"))
        kicked_off = int(data.get("MatchStatus") or 0) != 0
        formations = tuple(
            (need(data, key).get("Team") or {}).get("Formation") or None
            for key in ("HomeTeamLineup", "AwayTeamLineup")
        )
        lines: dict[int, Line] = {}
        for side, key in (("home", "HomeTeamLineup"), ("away", "AwayTeamLineup")):
            team = need(data, key)
            for started, group in ((True, "Lineup"), (False, "Substitutes")):
                for p in team.get(group) or []:
                    pid = int(need(p, "Id"))
                    name = str(p.get("NameShort") or p.get("LastName") or pid)
                    lines[pid] = Line(pid, side, started, int(p.get("MinutesPlayed") or 0), name)
        if not lines or not kicked_off:
            # Before kickoff Scorito shows the lineups (~30-45 min ahead): a lineup, not
            # appearances. Earlier still, there are none.
            return Overview(match_id, list(lines.values()), kicked_off, formations)

        end = max(90, int(data.get("PlayMinuteTotal") or 90))
        on = {pid: 0 for pid, line in lines.items() if line.started}
        off: dict[int, int] = {}
        goals: list[tuple[int, str]] = []  # (minute, side that conceded)
        home = away = 0
        for e in sorted(data.get("MatchEvents") or [], key=lambda e: e.get("PlayMinuteSort") or 0):
            kind, reason = (
                int(e.get("MatchEventType") or 0),
                int(e.get("MatchEventReasonType") or 0),
            )
            minute = int(e.get("PlayMinuteSort") or 0)
            who, other = e.get("PlayerId"), e.get("SecondaryPlayerId")
            line = lines.get(int(who)) if who else None
            second = lines.get(int(other)) if other else None
            if kind == GOAL:
                h, a = e.get("HomeScore"), e.get("AwayScore")
                if h is not None and a is not None:
                    if int(h) > home:
                        goals.append((minute, "away"))
                    elif int(a) > away:
                        goals.append((minute, "home"))
                    home, away = int(h), int(a)
                if line:
                    if reason == OWN_GOAL:
                        line.stats["own_goals"] += 1
                    else:
                        line.stats["goals"] += 1
                        if reason == PENALTY:
                            line.stats["penalties_scored"] += 1
                if second and reason != OWN_GOAL:
                    second.stats["assists"] += 1
            elif kind == YELLOW and line:
                line.stats["yellow_cards"] += 1
            elif kind in (SECOND_YELLOW, RED) and line:
                line.stats["red_cards"] += 1
                if kind == SECOND_YELLOW:  # as the legacy data: the red replaces the yellow
                    line.stats["yellow_cards"] = max(0, line.stats["yellow_cards"] - 1)
                off[line.player] = minute
            elif kind == SUBSTITUTION:
                if line:  # PlayerId comes on, SecondaryPlayerId goes off
                    on[line.player] = minute
                if second:
                    off[second.player] = minute
            elif kind == PENALTY_MISSED:
                if line:
                    line.stats["penalties_missed"] += 1
                if second:
                    second.stats["penalties_saved"] += 1
        for pid, line in lines.items():
            if pid not in on:
                continue
            start, stop = on[pid], off.get(pid, end)
            line.goals_conceded = sum(
                1 for minute, side in goals if side == line.side and start < minute <= stop
            )
        return Overview(match_id, list(lines.values()), kicked_off, formations)

    def apply(self, session: Session, parsed: Overview, ctx: Context) -> Report:
        match_id, lines = parsed.match_id, parsed.lines
        report = Report()
        if not lines:
            report.counts["appearances"] = 0
            return report
        fixture = session.scalar(select(m.Fixture).where(m.Fixture.scorito_match_id == match_id))
        if fixture is None:
            report.pending["fixture"] += 1
            return report
        ids = [ln.player for ln in lines]
        players = id_map(session, m.Player.scorito_player_id, m.Player.scorito_player_id.in_(ids))
        new = [ln for ln in lines if ln.player not in players]
        if new:
            # Lineups can name a player the team list hasn't brought in yet. Keep the
            # appearance: add him under his short name; the team list fills in the rest.
            session.execute(
                insert(m.Player)
                .values(
                    [{"scorito_player_id": ln.player, "name": ln.name, **ctx.stamp()} for ln in new]
                )
                .on_conflict_do_nothing(index_elements=["scorito_player_id"])
            )
            players = id_map(
                session, m.Player.scorito_player_id, m.Player.scorito_player_id.in_(ids)
            )
            report.counts["players_added"] = len(new)
        if not parsed.started:
            slots = [
                Slot(ln.side, "starting" if ln.started else "bench", ln.name, players[ln.player])
                for ln in lines
            ]
            status = write_lineup(
                session, fixture.id, "scorito", "confirmed", parsed.formations, slots, ctx
            )
            report.counts[f"lineup_{status}"] = 1
            return report
        rows = []
        for line in lines:
            player = players[line.player]
            stats = {
                k: line.stats.get(k, 0)
                for k in (
                    "goals", "assists", "own_goals", "penalties_scored", "penalties_missed",
                    "penalties_saved", "yellow_cards", "red_cards",
                )
            }  # fmt: skip
            rows.append(
                {
                    "fixture_id": fixture.id,
                    "player_id": player,
                    "club_id": fixture.home_club_id
                    if line.side == "home"
                    else fixture.away_club_id,
                    "minutes": line.minutes,
                    "started": line.started,
                    **stats,
                    "goals_conceded": line.goals_conceded,
                    "clean_sheet": line.minutes >= CLEAN_SHEET_MINUTES and line.goals_conceded == 0,
                    **ctx.stamp(),
                }
            )
        upsert(session, m.Appearance, rows, ["fixture_id", "player_id"])
        report.counts["appearances"] = len(rows)
        return report


class Points(Parser):
    adapter = scorito.POINTS
    version = 1
    followup_keys = ROUND_KEYS

    def parse(self, body: bytes, params: dict[str, Any]) -> dict[tuple[int, int], dict[int, int]]:
        data = _content(body)
        if not isinstance(data, list):
            raise ParseError("expected a list of player points")
        by_line: dict[tuple[int, int], dict[int, int]] = defaultdict(dict)
        for r in data:
            key = (int(need(r, "matchId")), int(need(r, "playerId")))
            by_line[key][int(need(r, "pointsType"))] = int(need(r, "points"))
        return dict(by_line)

    def apply(self, session: Session, parsed, ctx: Context) -> Report:
        report = Report()
        match_ids = sorted({mid for mid, _ in parsed})
        fixtures = id_map(
            session, m.Fixture.scorito_match_id, m.Fixture.scorito_match_id.in_(match_ids)
        )
        players = id_map(session, m.Player.scorito_player_id)
        appearances = {
            (f, p): a
            for a, f, p in session.execute(
                select(m.Appearance.id, m.Appearance.fixture_id, m.Appearance.player_id).where(
                    m.Appearance.fixture_id.in_(fixtures.values())
                )
            )
        }
        breakdown, totals = [], []
        for (match_id, player_id), types in parsed.items():
            appearance = appearances.get((fixtures.get(match_id), players.get(player_id)))
            if appearance is None:
                # Most rows are players who didn't play: all zeros, nothing to store.
                if any(types.values()):
                    report.pending["appearance"] += 1
                continue
            for points_type, points in types.items():
                breakdown.append(
                    {
                        "appearance_id": appearance,
                        "points_type": points_type,
                        "points": points,
                        "raw_payload_id": ctx.raw.id,
                        "parser_version": ctx.parser_version,
                    }
                )
            totals.append({"aid": appearance, "total": sum(types.values())})
        if breakdown:
            table = m.PointsBreakdown.__table__
            for i in range(0, len(breakdown), 2000):
                stmt = insert(table).values(breakdown[i : i + 2000])
                session.execute(
                    stmt.on_conflict_do_update(
                        index_elements=["appearance_id", "points_type"],
                        set_={
                            c: stmt.excluded[c]
                            for c in ("points", "raw_payload_id", "parser_version")
                        },
                    )
                )
            atable = m.Appearance.__table__
            session.execute(
                update(atable)
                .where(atable.c.id == bindparam("aid"))
                .values(points_total=bindparam("total")),
                totals,
            )
        report.counts["appearances_scored"] = len(totals)
        report.counts["breakdown_rows"] = len(breakdown)
        return report
