"""What the agent fetches, and when: a pure function of its state and the clock.

Scorito's terms likely forbid automated extraction, so volume stays modest: each
endpoint has a TTL, tightened only near a deadline and while a round is being played.

- Last 48 h before a deadline: prices every 3 h, the calendar every 2 h.
- First 6 h after a deadline: prices 5 minutes after it, then every hour. Scorito reprices
  right at a deadline (the winter break: 297 new prices 3 s after round 17's in 2025-26;
  rounds 19-22 of the second half too), and the next deadline is often days away, where
  the 12 h cadence would leave the free rounds on old prices overnight.
- Last 2 h: the calendar and the round's kickoffs every 30 min (a
  postponed first match moves the deadline).
- From 60 minutes before each kickoff of the next round and the round being played: that
  match's overview every run (5 minutes) until it shows both lineups. Scorito publishes
  them 40-48 minutes ahead (rounds 8-9), sportsgambler often only 10-20; the T-30 alert
  and the captain alert read them. About 4 requests a match, some 35 a round.
- Results for the round being played and the two before it; a settled round is fetched
  once more, then never, except for stragglers: a match played weeks or months late is
  followed until it has been played, then fetched once with its round's points.
- After each finished match, its lineups and the round's points once more from 3 h
  after kickoff: a copy taken around the final whistle has every player at 0 minutes
  and 0 points (Scorito fills them in when it processes the match), and the regular
  refetch is a day (lineups) or 6 h (points) away.

launchd wakes the agent every 5 minutes; most runs find nothing due.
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
M = timedelta(minutes=1)
NEAR = 48 * H  # "near a deadline"
FINAL = 2 * H  # the last stretch before a deadline
LINEUPS_FROM = 60 * M  # Scorito shows lineups 40-48 minutes before kickoff
# Every run: launchd wakes the agent every 5 minutes, and a 5-minute TTL measured from a
# fetch a few seconds into the previous run would skip every other one.
LINEUPS_EVERY = 4 * M
RESULTS_WINDOW = 2  # completed rounds whose results we still refresh
# Scorito corrects points until the round's DefinitiveCalculationDate; one more fetch
# after it (with this margin) makes the stored points final.
SETTLE = 2 * H
# A match is surely over and processed by then (2026-10-10: FOR-TWE's lineups taken at
# kickoff + 2 h still said "live, minute 94", with every player at 0 minutes).
AFTER_MATCH = 3 * H
# Prices right after a deadline: once this long after it, then hourly for the window.
REPRICE_AFTER = 5 * M
REPRICE_WINDOW = 6 * H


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
    final = nxt is not None and nxt.deadline - now <= FINAL

    # The calendar first: every other decision reads it.
    calendar_ttl = 30 * M if final else 2 * H if near else 12 * H
    add(scorito.market_structure(season), calendar_ttl, "deadlines")
    if not rounds:
        return out  # nothing else can be planned before the structure is known

    add(scorito.game_phases(season), D, "ruleset parity")
    add(scorito.teams(season), 7 * D, "clubs")
    add(scorito.team_players(season), D, "players")
    prices = scorito.prices(season)
    reprice = current is not None and current.deadline + REPRICE_AFTER <= now
    reprice = reprice and now <= current.deadline + REPRICE_WINDOW
    last_prices = state.last_fetch(prices.key)
    if reprice and (last_prices is None or last_prices < current.deadline + REPRICE_AFTER):
        out.append(Due(prices, H, "prices (just after a deadline)"))
    else:
        add(prices, H if final or reprice else 3 * H if near else 12 * H, "prices")

    # The rounds that matter now come first; the weekly sweep of all rounds comes last,
    # because a run stops at its request cap.
    now_rounds = [x for x in (nxt, after, current, *recent) if x is not None]
    for r in now_rounds:
        soon = r in (nxt, after)
        add(scorito.round_enriched(season, r.id), (6 * H if near else D) if soon else 7 * D,
            "captain factor")  # fmt: skip
        add(scorito.round_matches(season, r.id), D, "fixtures")

    if nxt is not None:
        # Scorito's playeravailability is not polled: it answered 404 for every round
        # from 2026-09-23 to 2026-10-16, about 37 wasted requests a round.
        ids = state.round_matches.get(nxt.id)
        if ids:
            add(scorito.matches(season, nxt.id, ids), 30 * M if final else 3 * H if near else D,
                "kickoffs")  # fmt: skip
    # Each match about to kick off: poll its lineups until both are out.
    for r in [x for x in (nxt, current) if x is not None]:
        for match_id in state.round_matches.get(r.id) or []:
            kickoff = state.kickoff(match_id)[0]
            if kickoff is None or match_id in state.lineups:
                continue
            if kickoff - LINEUPS_FROM <= now < kickoff:
                add(scorito.match_overview(season, r.id, match_id), LINEUPS_EVERY,
                    "lineups (before kickoff)")  # fmt: skip
    if after is not None and state.round_matches.get(after.id):
        # The round after next: its kickoffs still move (TV slots, cup matches, weather).
        add(scorito.matches(season, after.id, state.round_matches[after.id]), D, "kickoffs")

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
                once_after(overview, kickoff + AFTER_MATCH, "lineups (after the match)")
                once_after(points, kickoff + AFTER_MATCH, "points (after the match)")
                add(overview, D, "lineups")
            else:
                add(overview, 3 * H, "lineups (live)")

    # Stragglers: matches of older rounds played weeks or months late.
    for r in rounds:
        if r in now_rounds or r.deadline is None or r.deadline > now:
            continue
        ids = state.round_matches.get(r.id) or []
        unfinished = False
        for match_id in ids:
            kickoff, finished = state.kickoff(match_id)
            if kickoff is None:
                continue
            overview = scorito.match_overview(season, r.id, match_id)
            if not finished:
                unfinished = True
                if now >= kickoff + 2 * H:
                    add(overview, 6 * H, "straggler lineups")
            elif kickoff > r.deadline + 7 * D and now - kickoff < 14 * D:
                once_after(overview, kickoff + 2 * H, "straggler lineups")
                once_after(scorito.points(season, r.id), kickoff + D, "straggler points")
        if unfinished:
            add(scorito.matches(season, r.id, ids), 12 * H, "straggler results")

    for r in rounds:
        if r not in now_rounds:
            add(scorito.round_enriched(season, r.id), 7 * D, "captain factor (sweep)")
            add(scorito.round_matches(season, r.id), 7 * D, "fixtures (sweep)")
            ids = state.round_matches.get(r.id)
            if ids:  # a moved match shows up here, as does one that was finally played
                add(scorito.matches(season, r.id, ids), 7 * D, "kickoffs (sweep)")
    seen: set[str] = set()
    return [d for d in out if not (d.request.key in seen or seen.add(d.request.key))]


def backfill_plan(state: State, season: scorito.Season, now: datetime) -> list[Due]:
    """A finished season, fetched once, end to end: the calendar, clubs, players and
    contracts, then per round its captain factor, fixtures, results, lineups and points.
    Availability is left out: Scorito no longer serves it for past rounds (404)."""
    out: list[Due] = []

    def once(request: Request, why: str) -> None:
        if state.last_fetch(request.key) is None:
            out.append(Due(request, None, why))

    once(scorito.market_structure(season), "calendar")
    if not state.rounds:
        return out
    once(scorito.teams(season), "clubs")
    once(scorito.team_players(season), "players")
    once(scorito.prices(season), "contracts")
    once(scorito.game_phases(season), "game phases")
    for r in sorted(state.rounds, key=lambda r: r.number):
        once(scorito.round_enriched(season, r.id), f"round {r.number}")
        once(scorito.round_matches(season, r.id), f"round {r.number} fixtures")
        ids = state.round_matches.get(r.id)
        if not ids:
            continue
        once(scorito.matches(season, r.id, ids), f"round {r.number} results")
        for match_id in ids:
            once(scorito.match_overview(season, r.id, match_id), f"round {r.number} lineups")
        once(scorito.points(season, r.id), f"round {r.number} points")
    return out
