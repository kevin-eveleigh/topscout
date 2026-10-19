"""Scorito endpoints, all unauthenticated (endpoint knowledge from the legacy Laravel
sources). The per-user `teamselection`/`weekselection` endpoints need a login and stay
out: users' teams arrive through the bookmarklet (slice 5).

Scorito sits behind Cloudflare, which challenges datacenter IPs, so only the residential
agent fetches these (design: Constraints, D17). Scorito's naive timestamps are UTC.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from topscout.ingest.sources.base import Request

PLATFORM = "https://platform.scorito.com"
MANAGER = "https://footballmanager-query.scorito.com"
# Scorito renamed football.scorito.com/footballGeneric/v2.0 to sports-football.scorito.com/v1
# (same JSON). The old host has served Cloudflare's block page to everyone since
# 2026-10-13; payloads stored from it stay valid, so it stays an allowed host.
FOOTBALL = "https://sports-football.scorito.com"
LEGACY_FOOTBALL = "https://football.scorito.com"
HOSTS = frozenset(
    h.removeprefix("https://") for h in (PLATFORM, MANAGER, FOOTBALL, LEGACY_FOOTBALL)
)

MARKET_STRUCTURE = "scorito.market_structure"
GAME_PHASES = "scorito.game_phases"
ROUND_ENRICHED = "scorito.round_enriched"
ROUND_MATCHES = "scorito.round_matches"
TEAMS = "scorito.teams"
TEAM_PLAYERS = "scorito.team_players"
PRICES = "scorito.prices"
MATCHES = "scorito.matches"
MATCH_OVERVIEW = "scorito.match_overview"
POINTS = "scorito.points"
AVAILABILITY = "scorito.availability"

ADAPTERS = (
    MARKET_STRUCTURE, GAME_PHASES, ROUND_ENRICHED, ROUND_MATCHES, TEAMS, TEAM_PLAYERS,
    PRICES, MATCHES, MATCH_OVERVIEW, POINTS, AVAILABILITY,
)  # fmt: skip

# 2026-27. A new season is a new market and event; the agent takes both as settings.
MARKET_ID = 312
EVENT_ID = 806


@dataclass(frozen=True)
class Season:
    market_id: int = MARKET_ID
    event_id: int = EVENT_ID

    @property
    def ids(self) -> dict[str, int]:
        return {"market_id": self.market_id, "event_id": self.event_id}


def market_structure(s: Season) -> Request:
    return Request(MARKET_STRUCTURE, f"{PLATFORM}/market/v2.0/marketstructure/{s.market_id}", s.ids)


def game_phases(s: Season) -> Request:
    return Request(GAME_PHASES, f"{MANAGER}/v1.0/gamePhase/{s.market_id}", s.ids)


def round_enriched(s: Season, round_id: int) -> Request:
    return Request(
        ROUND_ENRICHED,
        f"{MANAGER}/v1.0/marketroundenriched/{round_id}",
        {**s.ids, "market_round_id": round_id},
    )


def round_matches(s: Season, round_id: int) -> Request:
    return Request(
        ROUND_MATCHES,
        f"{MANAGER}/v1.0/marketroundmatch/{round_id}",
        {**s.ids, "market_round_id": round_id},
    )


def teams(s: Season) -> Request:
    return Request(TEAMS, f"{FOOTBALL}/v1/teams/event/{s.event_id}", s.ids)


def team_players(s: Season) -> Request:
    return Request(TEAM_PLAYERS, f"{FOOTBALL}/v1/teamplayer/event/{s.event_id}", s.ids)


def prices(s: Season) -> Request:
    return Request(PRICES, f"{MANAGER}/v1.0/teamplayerenriched/market/{s.market_id}", s.ids)


def matches(s: Season, round_id: int, match_ids: list[int]) -> Request:
    ids = sorted(match_ids)
    query = "&".join(f"matchIds={i}" for i in ids)
    return Request(
        MATCHES,
        f"{FOOTBALL}/v1/matches?{query}",
        {**s.ids, "market_round_id": round_id, "match_ids": ids},
    )


def match_overview(s: Season, round_id: int, match_id: int) -> Request:
    return Request(
        MATCH_OVERVIEW,
        f"{FOOTBALL}/v1/matchoverview/{match_id}",
        {**s.ids, "market_round_id": round_id, "match_id": match_id},
    )


def points(s: Season, round_id: int) -> Request:
    return Request(
        POINTS,
        f"{MANAGER}/v1.0/matchplayerpoints/marketround/{round_id}",
        {**s.ids, "market_round_id": round_id},
    )


def availability(s: Season, round_id: int) -> Request:
    """Not polled since 2026-10-16: it answered 404 for every round from 2026-09-23 on
    (the injury sites carry availability), and it stays on the old host's path."""
    return Request(
        AVAILABILITY,
        f"{LEGACY_FOOTBALL}/footballGeneric/v2.0/playeravailability/{s.market_id}/{round_id}",
        {**s.ids, "market_round_id": round_id},
    )


# --- reading just enough of a payload to plan the next fetches (agent side) --------------


def utc(value: str | None) -> datetime | None:
    """Scorito sends both naive UTC ('2026-08-07T18:00:00') and offset timestamps."""
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def content(body: bytes | str) -> Any:
    """The data of a response: football/platform wrap it in {ResultCode, Content}."""
    data = json.loads(body)
    if isinstance(data, dict) and "ResultCode" in data:
        if data["ResultCode"] != 0:
            raise ValueError(f"Scorito ResultCode {data['ResultCode']}: {data.get('ErrorMessage')}")
        return data.get("Content")
    return data


@dataclass(frozen=True)
class RoundInfo:
    id: int
    number: int
    deadline: datetime | None
    starts_at: datetime | None
    definitive_at: datetime | None


def rounds(structure_body: bytes | str) -> list[RoundInfo]:
    data = content(structure_body)
    rows = data.get("MarketRounds") or [
        r for phase in data.get("MarketPhases", []) for r in phase.get("MarketRounds", [])
    ]
    return sorted(
        (
            RoundInfo(
                id=int(r["Id"]),
                number=int(r["Order"]),
                deadline=utc(r.get("Deadline")),
                starts_at=utc(r.get("StartDateTime")),
                definitive_at=utc(r.get("DefinitiveCalculationDate")),
            )
            for r in rows
        ),
        key=lambda r: r.number,
    )


def match_ids(round_matches_body: bytes | str) -> list[int]:
    return sorted({int(r["matchId"]) for r in content(round_matches_body) if r.get("matchId")})


def has_lineups(overview_body: bytes | str) -> bool:
    """Whether a match overview shows both teams' lineups (Scorito publishes them 30-45
    minutes before kickoff; until then the lists are empty). At least 8 starters a side,
    the coverage rule `notify.lineups` reads them by."""
    data = content(overview_body)
    return isinstance(data, dict) and all(
        len((data.get(key) or {}).get("Lineup") or []) >= 8
        for key in ("HomeTeamLineup", "AwayTeamLineup")
    )


def kickoffs(matches_body: bytes | str) -> dict[int, tuple[datetime | None, bool]]:
    """Per match: kickoff and whether it has finished (status 2, phase 7 = full time)."""
    return {
        int(m["MatchId"]): (
            utc(m.get("MatchDate")),
            int(m.get("Status") or 0) == 2 and int(m.get("MatchPhaseType") or 0) == 7,
        )
        for m in content(matches_body)
    }
