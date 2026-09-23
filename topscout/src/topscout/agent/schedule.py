"""What the agent fetches, and when: a pure function of its state and the clock.

Scorito's terms likely forbid automated extraction, so volume stays modest: each
endpoint has a TTL, tightened only near a deadline (48 h) and while a round is being
played. Results are fetched for the current round and the two before it; older rounds
are never fetched again. In a normal week that is a few dozen requests a day.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from topscout.agent.state import State
from topscout.ingest.sources import scorito
from topscout.ingest.sources.base import Request
from topscout.ingest.sources.scorito import RoundInfo

H = timedelta(hours=1)
D = timedelta(days=1)
NEAR = 48 * H  # "near a deadline"
RESULTS_WINDOW = 2  # completed rounds whose results we still refresh
# Scorito corrects points until the round's DefinitiveCalculationDate; one more fetch
# after it (with this margin) makes the stored points final.
SETTLE = 2 * H


@dataclass(frozen=True)
class Due:
    request: Request
    ttl: timedelta | None  # None: fetch once and never again
    why: str


def _round_windows(rounds: list[RoundInfo], now: datetime):
    """The next round (next deadline), the round being played, and recent ones."""
    upcoming = [r for r in rounds if r.deadline and r.deadline > now]
    past = [r for r in rounds if r.deadline and r.deadline <= now]
    nxt = upcoming[0] if upcoming else None
    after = upcoming[1] if len(upcoming) > 1 else None
    current = past[-1] if past else None
    recent = past[-1 - RESULTS_WINDOW : -1] if len(past) > 1 else []
    return nxt, after, current, recent


def plan(state: State, season: scorito.Season, now: datetime) -> list[Due]:
    """Every request that is due now, most important first."""
    out: list[Due] = []

    def add(request: Request, ttl: timedelta | None, why: str) -> None:
        last = state.last_fetch(request.key)
        if last is None or (ttl is not None and now - last >= ttl):
            out.append(Due(request, ttl, why))

    def once_after(request: Request, moment: datetime | None, why: str) -> None:
        """Due once when `moment` has passed and we haven't fetched since."""
        if moment is None or now < moment:
            return
        last = state.last_fetch(request.key)
        if last is None or last < moment:
            out.append(Due(request, None, why))

    rounds = state.rounds
    nxt, after, current, recent = _round_windows(rounds, now)
    near = nxt is not None and nxt.deadline - now <= NEAR

    # The calendar first: every other decision reads it.
    add(scorito.market_structure(season), 2 * H if near else 12 * H, "deadlines")
    if not rounds:
        return out  # nothing else can be planned before the structure is known

    add(scorito.game_phases(season), D, "ruleset parity")
    add(scorito.teams(season), 7 * D, "clubs")
    add(scorito.team_players(season), D, "players")
    add(scorito.prices(season), 3 * H if near else 12 * H, "prices")

    # The rounds that matter now come first; the weekly sweep of all rounds comes last,
    # because a run stops at its request cap.
    now_rounds = [x for x in (nxt, after, current, *recent) if x is not None]
    for r in now_rounds:
        soon = r in (nxt, after)
        add(scorito.round_enriched(season, r.id), (6 * H if near else D) if soon else 7 * D,
            "captain factor")  # fmt: skip
        add(scorito.round_matches(season, r.id), D, "fixtures")

    if nxt is not None:
        add(scorito.availability(season, nxt.id), 2 * H if near else 12 * H, "availability")
        ids = state.round_matches.get(nxt.id)
        if ids:
            add(scorito.matches(season, nxt.id, ids), 3 * H if near else D, "kickoffs")

    # Results: the round being played and the two before it.
    for r in [x for x in (*recent, current) if x is not None]:
        ids = state.round_matches.get(r.id)
        if not ids:
            continue
        settled = r.definitive_at is not None and now >= r.definitive_at + SETTLE
        matches = scorito.matches(season, r.id, ids)
        points = scorito.points(season, r.id)
        if settled:
            once_after(matches, r.definitive_at + SETTLE, "final results")
            once_after(points, r.definitive_at + SETTLE, "final points")
        else:
            add(matches, 3 * H, "results")
            add(points, 6 * H, "points")
        for match_id in ids:
            kickoff, finished = state.kickoff(match_id)
            if kickoff is None or now < kickoff + 2 * H:
                continue
            overview = scorito.match_overview(season, r.id, match_id)
            if settled:
                once_after(overview, r.definitive_at + SETTLE, "final lineups")
            elif finished:
                add(overview, D, "lineups")
            else:
                add(overview, 3 * H, "lineups (live)")

    for r in rounds:
        if r not in now_rounds:
            add(scorito.round_enriched(season, r.id), 7 * D, "captain factor (sweep)")
            add(scorito.round_matches(season, r.id), 7 * D, "fixtures (sweep)")
    seen: set[str] = set()
    return [d for d in out if not (d.request.key in seen or seen.add(d.request.key))]
