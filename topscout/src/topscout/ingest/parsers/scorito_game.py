"""Scorito's game structure: the season's market, its rounds, game phases, per-round
enrichment (captain factor, match of the week) and which matches each round holds.

Each table has one owning adapter that stamps provenance on its rows: `round` is owned
by the market structure. Round enrichment and round-match links only fill their own
columns, so they never pretend to be the source of a row's other fields.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from topscout.core import alerts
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
from topscout.ingest.sources import scorito, web
from topscout.ingest.sources.scorito import content, utc


def _ams(at: datetime) -> str:
    return at.astimezone(ZoneInfo("Europe/Amsterdam")).strftime("%a %d %b %H:%M")


def _content(body: bytes) -> Any:
    try:
        return content(body)
    except ValueError as exc:
        raise ParseError(str(exc)) from exc


@dataclass(frozen=True)
class RoundRow:
    id: int
    number: int
    name: str
    deadline: datetime | None
    starts_at: datetime | None
    definitive_at: datetime | None
    phase_id: int | None


class MarketStructure(Parser):
    adapter = scorito.MARKET_STRUCTURE
    version = 1
    # New deadlines: re-check them against sportsgambler's latest calendar.
    followup_any = (web.SPORTSGAMBLER_LIST,)

    def parse(self, body: bytes, params: dict[str, Any]) -> tuple[int, list[RoundRow]]:
        data = _content(body)
        market_id = int(need(data, "Id"))
        rows = [
            RoundRow(
                id=int(need(r, "Id")),
                number=int(need(r, "Order")),
                name=str(r.get("Name") or need(r, "Order")),
                deadline=utc(r.get("Deadline")),
                starts_at=utc(r.get("StartDateTime")),
                definitive_at=utc(r.get("DefinitiveCalculationDate")),
                phase_id=int(phase["Id"]),
            )
            for phase in need(data, "MarketPhases")
            for r in phase.get("MarketRounds", [])
        ]
        if not rows:
            raise ParseError("market structure without rounds")
        if len({r.number for r in rows}) != len(rows):
            raise ParseError("duplicate round numbers in market structure")
        return market_id, rows

    def apply(self, session: Session, parsed, ctx: Context) -> Report:
        market_id, rows = parsed
        season = session.scalar(select(m.Season).where(m.Season.scorito_market_id == market_id))
        report = Report()
        if season is None:
            first = min(r.starts_at or r.deadline for r in rows if r.starts_at or r.deadline)
            year = first.year
            season = m.Season(
                slug=f"{year}-{str(year + 1)[2:]}",
                name=f"{year}-{year + 1}",
                year_start=year,
                scorito_market_id=market_id,
                scorito_event_id=ctx.params.get("event_id"),
                **ctx.stamp(),
            )
            session.add(season)
            session.flush()
            report.counts["seasons_created"] += 1
        elif season.scorito_event_id is None and ctx.params.get("event_id"):
            season.scorito_event_id = ctx.params["event_id"]
        before = {
            sid: (rid, deadline)
            for rid, sid, deadline in session.execute(
                select(m.Round.id, m.Round.scorito_market_round_id, m.Round.deadline_at).where(
                    m.Round.scorito_market_round_id.in_([r.id for r in rows])
                )
            )
        }
        upsert(
            session,
            m.Round,
            [
                {
                    "scorito_market_round_id": r.id,
                    "season_id": season.id,
                    "number": r.number,
                    "name": r.name,
                    "deadline_at": r.deadline,
                    "starts_at": r.starts_at,
                    "definitive_at": r.definitive_at,
                    "scorito_market_phase_id": r.phase_id,
                    **ctx.stamp(),
                }
                for r in rows
            ],
            ["scorito_market_round_id"],
        )
        report.counts["rounds"] = len(rows)
        report.counts["deadlines_moved"] = self._moves(session, rows, before, ctx)
        return report

    @staticmethod
    def _moves(session: Session, rows: list[RoundRow], before: dict, ctx: Context) -> int:
        """A postponed first match moves the round's deadline to the next first match.
        Record it (slice 5 re-plans reminders on it) and tell the owner once."""
        moved = 0
        for r in rows:
            round_id, previous = before.get(r.id, (None, None))
            if previous is None or r.deadline is None or previous == r.deadline:
                continue
            moved += 1
            session.add(
                m.RoundDeadlineChange(
                    round_id=round_id,
                    previous_at=previous,
                    deadline_at=r.deadline,
                    observed_at=ctx.observed_at,
                    **ctx.stamp(),
                )
            )
            if r.deadline > ctx.observed_at or previous > ctx.observed_at:
                alerts.raise_alert(
                    session,
                    "deadline_moved",
                    f"round:{r.number}",
                    f"Round {r.number} deadline moved: {_ams(previous)} -> {_ams(r.deadline)} "
                    "(Amsterdam time)",
                    severity="info",
                    details={"round": r.number, "previous": previous.isoformat(),
                             "deadline": r.deadline.isoformat()},
                    now=ctx.observed_at,
                )  # fmt: skip
        return moved


class GamePhases(Parser):
    adapter = scorito.GAME_PHASES
    version = 1

    def parse(self, body: bytes, params: dict[str, Any]) -> list[dict[str, Any]]:
        data = _content(body)
        if not isinstance(data, list) or not data:
            raise ParseError("expected a non-empty list of game phases")
        return [
            {
                "scorito_game_phase_id": int(need(p, "id")),
                "budget": int(need(p, "transferBudget")),
                "squad": {
                    "GK": int(need(p, "amountOfGoalKeepers")),
                    "DEF": int(need(p, "amountOfDefenders")),
                    "MID": int(need(p, "amountOfMidfielders")),
                    "FWD": int(need(p, "amountOfForwards")),
                },
                "max_per_club": int(need(p, "maxPlayersPerTeam")),
                "opens_at": utc(p.get("teamSelectionOpensAt")),
                "deadline_at": utc(p.get("teamSelectionDeadline")),
                "golden_subs": int(p.get("goldenSubstituteAmount") or 0),
                "golden_sub_bonus": int(p.get("goldenSubstituteBonusPoints") or 0),
                "scorito_market_phase_ids": [int(i) for i in p.get("marketPhaseIds") or []],
            }
            for p in data
        ]

    def apply(self, session: Session, parsed, ctx: Context) -> Report:
        season = season_for(session, ctx.params)
        rows = [{**p, "season_id": season.id, **ctx.stamp()} for p in parsed]
        upsert(session, m.GamePhase, rows, ["scorito_game_phase_id"])
        return Report(counts={"game_phases": len(rows)})


class RoundEnriched(Parser):
    """Scorito's captain factor per round (x3 in the super-captain rounds), its game
    phase and match of the week. Kept for the ruleset parity check (D8)."""

    adapter = scorito.ROUND_ENRICHED
    version = 1

    def parse(self, body: bytes, params: dict[str, Any]) -> dict[str, int | None]:
        data = _content(body)
        factor = int(need(data, "captainFactor"))
        if factor not in (1, 2, 3):
            raise ParseError(f"unexpected captain factor {factor}")
        return {
            "round_id": int(need(data, "marketRoundId")),
            "captain_factor": factor,
            "game_phase_id": int(data["gamePhaseId"]) if data.get("gamePhaseId") else None,
            "match_of_week_id": int(data["matchOfWeekId"]) if data.get("matchOfWeekId") else None,
        }

    def apply(self, session: Session, parsed, ctx: Context) -> Report:
        done = session.execute(
            update(m.Round)
            .where(m.Round.scorito_market_round_id == parsed["round_id"])
            .values(
                scorito_captain_factor=parsed["captain_factor"],
                scorito_game_phase_id=parsed["game_phase_id"],
                scorito_match_of_week_id=parsed["match_of_week_id"],
            )
        ).rowcount
        report = Report()
        if done:
            report.counts["rounds"] = done
        else:
            report.pending["round"] += 1
        return report


class RoundMatches(Parser):
    """Which matches a round holds: links fixtures to rounds (a postponed match can move)."""

    adapter = scorito.ROUND_MATCHES
    version = 1

    def parse(self, body: bytes, params: dict[str, Any]) -> tuple[int, list[int]]:
        data = _content(body)
        if not isinstance(data, list):
            raise ParseError("expected a list of round matches")
        round_ids = {int(need(r, "marketRoundId")) for r in data}
        if len(round_ids) > 1:
            raise ParseError(f"matches from several rounds: {sorted(round_ids)}")
        round_id = round_ids.pop() if round_ids else int(params["market_round_id"])
        return round_id, sorted({int(need(r, "matchId")) for r in data})

    def apply(self, session: Session, parsed, ctx: Context) -> Report:
        round_scorito_id, match_ids = parsed
        report = Report()
        round_id = session.scalar(
            select(m.Round.id).where(m.Round.scorito_market_round_id == round_scorito_id)
        )
        if round_id is None:
            report.pending["round"] += 1
            return report
        fixtures = id_map(
            session, m.Fixture.scorito_match_id, m.Fixture.scorito_match_id.in_(match_ids)
        )
        if fixtures:
            session.execute(
                update(m.Fixture)
                .where(m.Fixture.id.in_(fixtures.values()))
                .values(round_id=round_id)
            )
        report.counts["fixtures_linked"] = len(fixtures)
        missing = len(match_ids) - len(fixtures)
        if missing:
            report.pending["fixture"] += missing
        return report
