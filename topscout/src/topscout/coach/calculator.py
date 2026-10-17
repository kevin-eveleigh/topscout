"""The golden-sub calculator (docs/web.md, "Wissel doorrekenen"): a plan the user picks,
scored against keeping the +250 bonuses, with their own guess at an injured player's
return. No new scoring: the engine's `score_plan` is how the transfer model scores its
own plans, and the re-solve is `transfer_options` itself.

A golden sub is always made for the next round, usually two at once to meet the price
and position rules (owner, 2026-10-17): a plan is the players who go out and the players
who come in, and the rules hold for the 18 after all of them, as in the transfer model:
the squad shape, the budget (`max(budget, today's squad cost)` at the run's prices), the
club limit (`max(max_per_club, already held)`), and nobody off the market comes in.

The return guesses ("terug in ronde R": out before R, fit from it, projections/returns)
change this calculation only: never stored with the shared data and never read by the
advice. The one thing kept is a re-solve's result, private to the user, for a day.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from engine.pool import Player, Pool
from engine.ruleset import Ruleset
from engine.transfer import Swap, score_plan, transfer_options
from topscout.coach import teams, transfers
from topscout.coach.recommend import latest
from topscout.core import models as m
from topscout.projections import live, returns
from topscout.projections.backtest import market_at

SEARCH_KEPT = timedelta(days=1)
CANDIDATES = 40
POSITION_NAME = {"GK": "keepers", "DEF": "verdedigers", "MID": "middenvelders", "FWD": "aanvallers"}
POSITION_ONE = {"GK": "keeper", "DEF": "verdediger", "MID": "middenvelder", "FWD": "aanvaller"}


class NotAvailable(Exception):
    """No calculator now: the reason, in Dutch, for the screen."""


@dataclass
class Context:
    team: m.Team
    rnd: m.Round
    run: m.ProjectionRun
    rules: Ruleset
    horizon: list[int]
    squad: list[int]
    used: int | None
    left: int
    count: int
    bonus: int
    budget: int
    pool: Pool
    gone: set[int]  # squad players off the market: they can go, never come back
    returns: dict[int, int | None]  # the guesses that applied

    def points(self, units: int) -> float:
        return units / (100 * self.rules.scale)

    @property
    def cap(self) -> int:
        return max(self.budget, self.cost(self.squad))

    def cost(self, ids: Iterable[int]) -> int:
        return sum(self.pool.player(p).price for p in ids)


def unavailable(session: Session, ids: Iterable[int]) -> dict[int, m.AvailabilityState]:
    """The players listed out or doubtful: the only ones a return guess applies to."""
    ids = list(set(ids))
    if not ids:
        return {}
    A = m.AvailabilityState
    return {
        a.player_id: a
        for a in session.scalars(
            select(A).where(A.player_id.in_(ids), A.status.in_(("out", "doubtful")))
        )
    }


def context(
    session: Session,
    user_id: int,
    now: datetime,
    guesses: Mapping[int, int | None] | None = None,
    extra: Iterable[int] = (),
) -> Context:
    """Everything a calculation needs, with the return guesses applied to the xp of the
    players they may apply to (out or doubtful, in the squad or among `extra`)."""
    rnd = teams.next_round(session, now)
    if rnd is None:
        raise NotAvailable("Geen speelronde gepland.")
    team = session.scalar(
        select(m.Team).where(m.Team.user_id == user_id, m.Team.season_id == rnd.season_id)
    )
    roster = teams.current_roster(session, team.id) if team else None
    if roster is None:
        raise NotAvailable("Kies eerst je 18 spelers.")
    rules = teams.ruleset_for(session, rnd.season_id)
    half = rules.half_for(rnd.number)
    if not half.is_locked(rnd.number):
        first = next((r for r in range(rnd.number, half.last_round + 1) if half.is_locked(r)), None)
        raise NotAvailable(
            f"Gouden wissels gelden vanaf ronde {first}." if first else "Nu geen gouden wissels."
        )
    used = teams.golden_subs_used(session, team, roster, rnd.number)
    left = max(0, half.golden_subs.count - (used or 0))
    if left == 0:
        raise NotAvailable("Je hebt geen gouden wissels meer deze seizoenshelft.")
    run = live.latest(session, rnd.season_id)
    horizon = [
        r
        for r in (run.params.get("target_rounds") or [] if run else [])
        if rnd.number <= r <= half.last_round
    ]
    if run is None or not horizon:
        raise NotAvailable("Nog geen projecties voor de rest van de helft.")

    squad = teams.roster_players(session, roster.id)
    market = {p.id: p for p in market_at(session, run.season_id, run.as_of)}
    gone = [p for p in squad if p not in market]
    listings = teams.listings_for(session, run.season_id, gone, run.as_of)
    players = list(market.values()) + [
        Player(p, listings[p].position, listings[p].club_id, listings[p].price) for p in gone
    ]
    guesses = guesses or {}
    hurt = unavailable(session, [p for p in guesses if p in squad or p in set(extra)])
    applied = {
        pid: back
        for pid, back in guesses.items()
        if pid in hurt and (back is None or rnd.number <= back <= half.last_round)
    }
    xp = _xp(session, run, horizon, applied)
    return Context(
        team=team, rnd=rnd, run=run, rules=rules, horizon=horizon, squad=squad, used=used,
        left=left, count=half.golden_subs.count, bonus=half.golden_subs.unused_bonus,
        budget=half.budget, pool=Pool.build(players, horizon, xp), gone=set(gone),
        returns=applied,
    )  # fmt: skip


def _xp(
    session: Session, run: m.ProjectionRun, horizon: list[int], guesses: Mapping[int, int | None]
) -> dict[tuple[int, int], float]:
    R, P = m.Round, m.PlayerRoundProjection
    number = dict(
        session.execute(
            select(R.id, R.number).where(
                R.season_id == run.season_id, R.number.in_(run.params.get("target_rounds") or [])
            )
        ).all()
    )
    wanted = [rid for rid, n in number.items() if n in horizon]
    xp = {
        (pid, number[rid]): float(value)
        for pid, rid, value in session.execute(
            select(P.player_id, P.round_id, P.xp).where(
                P.projection_run_id == run.id, P.round_id.in_(wanted)
            )
        )
    }
    if guesses:
        rows: dict[int, list] = {}
        for pid, rid, value, comp in session.execute(
            select(P.player_id, P.round_id, P.xp, P.components).where(
                P.projection_run_id == run.id,
                P.player_id.in_(list(guesses)),
                P.round_id.in_(list(number)),
            )
        ):
            rows.setdefault(pid, []).append(
                SimpleNamespace(round_number=number[rid], xp=value, components=comp)
            )
        params = returns.params_of(run.params)
        for pid, back in guesses.items():
            for r, value in returns.with_return(rows.get(pid, []), back, params).items():
                if r in horizon:
                    xp[(pid, r)] = value
    return xp


# --- a plan ---------------------------------------------------------------------------------


def _money(amount: int) -> str:
    return f"{amount / 1_000_000:.1f}".replace(".", ",") + "M"


def _names(session: Session, ids: Iterable[int]) -> dict[int, str]:
    ids = list(set(ids))
    return dict(
        session.execute(select(m.Player.id, m.Player.name).where(m.Player.id.in_(ids))).all()
    )


def _clubs(session: Session) -> dict[int, str]:
    return dict(session.execute(select(m.Club.id, m.Club.short_name)).all())


def open_positions(ctx: Context, outs: list[int], ins: list[int]) -> Counter:
    """The places the outs opened that the ins have not filled yet (by position)."""
    pos = ctx.pool.player
    need = Counter(pos(p).position for p in outs)
    need.subtract(Counter(pos(p).position for p in ins if p in ctx.pool))
    return +need


def issues(session: Session, ctx: Context, outs: list[int], ins: list[int]) -> list[str]:
    """Why Scorito would refuse this plan, in Dutch; empty when it is fine. An unfinished
    plan (places still open) is not an issue: `open_positions` says what is missing."""
    found: list[str] = []
    names = _names(session, [*outs, *ins])
    if len(outs) > ctx.left:
        found.append(f"Je hebt nog {ctx.left} gouden {'wissel' if ctx.left == 1 else 'wissels'}.")
    found += [f"{names.get(p, '?')} zit niet in je selectie." for p in outs if p not in ctx.squad]
    for p in ins:
        if p in ctx.squad:
            found.append(f"{names.get(p, '?')} zit al in je selectie.")
        elif p not in ctx.pool or p in ctx.gone:
            found.append(f"{names.get(p, '?')} staat niet meer op de markt.")
    if found:
        return found
    pos = ctx.pool.player
    extra = Counter(pos(p).position for p in ins)
    extra.subtract(Counter(pos(p).position for p in outs))
    extra = +extra
    if extra:
        return [
            "Geen open plek voor "
            + (f"een {POSITION_ONE[p]}." if n == 1 else f"{n} {POSITION_NAME[p]}.")
            for p, n in sorted(extra.items())
        ]
    if len(ins) < len(outs):
        return []
    return rule_breaks(session, ctx, (set(ctx.squad) - set(outs)) | set(ins))


def rule_breaks(
    session: Session, ctx: Context, final: Iterable[int], clubs: Mapping[int, str] | None = None
) -> list[str]:
    """The budget and club limit for the 18 after the swaps (as the transfer model)."""
    final = set(final)
    found = []
    over = ctx.cost(final) - ctx.cap
    if over > 0:
        found.append(f"{_money(over)} boven het budget.")
    held = Counter(ctx.pool.player(p).club for p in ctx.squad)
    after = Counter(ctx.pool.player(p).club for p in final)
    clubs = clubs if clubs is not None else _clubs(session)
    for club, n in sorted(after.items()):
        limit = max(ctx.rules.max_per_club, held[club])
        if n > limit:
            found.append(f"Al {limit} van {clubs.get(club, '?')}.")
    return found


def score(ctx: Context, swaps: Iterable[Swap]) -> dict:
    plan = score_plan(
        ctx.pool, ctx.rules, ctx.squad, ctx.horizon, list(swaps), unused_bonus=ctx.bonus
    )
    bonus = ctx.left * ctx.bonus
    return {
        "keep_points": round(ctx.points(plan.keep_units) + bonus, 1),
        "plan_points": round(ctx.points(plan.plan_units) + bonus, 1),
        "gain_points": round(plan.gain_points, 1),
    }


def as_swaps(ctx: Context, outs: list[int], ins: list[int]) -> list[Swap]:
    """The plan as the engine's swaps, all in the next round, paired by position where
    they can be (how the transfer model reports its own)."""
    pos = ctx.pool.player
    outs_left, ins_left = list(outs), list(ins)
    pairs = []
    for o in list(outs_left):
        match = next((i for i in ins_left if pos(i).position == pos(o).position), None)
        if match is not None:
            pairs.append((o, match))
            outs_left.remove(o)
            ins_left.remove(match)
    pairs += list(zip(outs_left, ins_left, strict=True))
    return [Swap(ctx.horizon[0], o, i) for o, i in pairs]


def evaluate(
    session: Session, user_id: int, now: datetime, outs: list[int], ins: list[int],
    guesses: Mapping[int, int | None],
) -> dict:  # fmt: skip
    """The calculator's whole answer for a plan: its score against keeping, what breaks
    a rule, the injured players with their guesses, and the advised and searched plans
    scored under the same guesses."""
    outs, ins = list(dict.fromkeys(outs)), list(dict.fromkeys(ins))
    ctx = context(session, user_id, now, guesses, extra=ins)
    found = issues(session, ctx, outs, ins)
    complete = bool(outs) and len(outs) == len(ins) and not open_positions(ctx, outs, ins)
    result = (
        score(ctx, as_swaps(ctx, outs, ins))
        if complete and not found
        else {**score(ctx, []), "plan_points": None, "gain_points": None}
    )
    rec = latest(session, ctx.team.id, ctx.rnd.id)
    advised = ((rec.detail or {}).get("transfer") or {}).get("options") if rec else None
    compare = []
    for i, o in enumerate(advised or []):
        swaps = [Swap(s["round"], s["out"], s["in"]) for s in o["swaps"]]
        if not swaps or any(s.out not in ctx.squad or s.inn not in ctx.pool for s in swaps):
            continue  # advice for another squad, or a player since gone
        compare.append({
            "kind": "advice", "rank": i + 1, **_plan_out(ctx, swaps),
            "gain_points": score(ctx, swaps)["gain_points"],
        })  # fmt: skip
    search = latest_search(session, user_id)
    search_out = None
    if search is not None:
        fresh = matches(search, ctx)
        search_out = {"status": search.status, "fresh": fresh}
        for i, o in enumerate(search.result or []):
            swaps = [Swap(s["round"], s["out"], s["in"]) for s in o["swaps"]]
            if any(s.out not in ctx.squad or s.inn not in ctx.pool for s in swaps):
                continue
            compare.append({
                "kind": "search", "rank": i + 1, "fresh": fresh, **_plan_out(ctx, swaps),
                "gain_points": score(ctx, swaps)["gain_points"] if swaps else 0.0,
            })  # fmt: skip
    injured = unavailable(session, [*ctx.squad, *ins])
    return {
        "round": ctx.rnd.number,
        "horizon": [ctx.horizon[0], ctx.horizon[-1]],
        "count": ctx.count,
        "subs_left": ctx.left,
        "subs_used_known": ctx.used is not None,
        "bonus": ctx.bonus,
        "data_as_of": ctx.run.as_of,
        "outs": outs,
        "ins": ins,
        "open": dict(open_positions(ctx, outs, ins)),
        "complete": complete,
        "issues": found,
        **result,
        "squad": ctx.squad,
        "injured": [
            {"player_id": pid, "guessed": pid in ctx.returns, "back": ctx.returns.get(pid)}
            for pid in sorted(injured)
        ],
        "compare": compare,
        "search": search_out,
        "players": players(
            session,
            ctx,
            [
                *ctx.squad,
                *outs,
                *ins,
                *(p for c in compare for s in c["swaps"] for p in (s["out"], s["in"])),
            ],
            injured,
        ),
    }


def players(
    session: Session, ctx: Context, ids: Iterable[int], states: Mapping[int, m.AvailabilityState]
) -> list[dict]:
    """What the screen shows of each player: name, club, position, price, his points from
    the next round to the end of the half (with the guesses), and his listed absence."""
    ids = sorted(set(ids))
    names, clubs = _names(session, ids), _clubs(session)
    states = {**unavailable(session, [p for p in ids if p not in states]), **states}
    out = []
    for pid in ids:
        p = ctx.pool.player(pid) if pid in ctx.pool else None
        a = states.get(pid)
        out.append({
            "player_id": pid, "name": names.get(pid, "?"),
            "club": clubs.get(p.club) if p else None, "position": p.position if p else "?",
            "price": p.price if p else None,
            "points": _horizon_points(ctx, pid) if p else None,
            "availability": a and {
                "status": a.status, "reason": a.reason, "expected_return": a.expected_return,
            },
        })  # fmt: skip
    return out


def _plan_out(ctx: Context, swaps: list[Swap]) -> dict:
    return {
        "swaps": [{"round": s.round, "out": s.out, "in": s.inn} for s in swaps],
        "loadable": all(s.round == ctx.horizon[0] for s in swaps),
    }


def _horizon_points(ctx: Context, pid: int) -> float:
    return round(float(ctx.pool.xp[ctx.pool.index(pid)].sum()) / 100, 1)


# --- candidates -----------------------------------------------------------------------------


def candidates(
    session: Session, user_id: int, now: datetime, outs: list[int], ins: list[int],
    guesses: Mapping[int, int | None], position: str, q: str = "",
) -> list[dict]:  # fmt: skip
    """Who could come in for an open place of `position`, by projected points from the
    next round to the end of the half; the ones that break the budget or club limit
    with the rest of the plan carry the reason."""
    ctx = context(session, user_id, now, guesses, extra=ins)
    taken = (set(ctx.squad) - set(outs)) | set(ins)
    clubs = _clubs(session)
    pool = [
        p
        for p in ctx.pool.players
        if p.position == position
        and p.id not in taken
        and p.id not in ctx.squad  # one going out does not come back in the same plan
        and p.id not in ctx.gone
    ]
    names = _names(session, [p.id for p in pool])
    text = q.strip().lower()
    if text:
        pool = [
            p
            for p in pool
            if text in names.get(p.id, "").lower() or text in clubs.get(p.club, "").lower()
        ]
    pool.sort(key=lambda p: (-int(ctx.pool.xp[ctx.pool.index(p.id)].sum()), names.get(p.id, "")))
    out = []
    for p in pool[:CANDIDATES]:
        breaks = rule_breaks(session, ctx, taken | {p.id}, clubs)
        out.append({
            "player_id": p.id, "name": names.get(p.id, "?"), "club": clubs.get(p.club),
            "position": p.position, "price": p.price, "points": _horizon_points(ctx, p.id),
            "reason": breaks[0] if breaks else None,
        })  # fmt: skip
    return out


# --- "Ik heb dit gedaan" --------------------------------------------------------------------


def record(session: Session, user_id: int, now: datetime, outs: list[int], ins: list[int]):
    """The user made these golden subs in Scorito (owner, 2026-10-17): the new 18 and the
    subs used. A later Scorito sync still wins (its squad, and the larger count)."""
    ctx = context(session, user_id, now)
    found = issues(session, ctx, outs, ins)
    if found or not outs or len(outs) != len(ins) or open_positions(ctx, outs, ins):
        raise ValueError(found[0] if found else "Kies evenveel spelers erin als eruit.")
    final = (set(ctx.squad) - set(outs)) | set(ins)
    teams.commit_roster(
        session, ctx.team, final, source="transfer", effective_round=ctx.rnd.number, now=now
    )
    ctx.team.golden_subs_used = (ctx.used or 0) + len(outs)
    ctx.team.golden_subs_used_round = ctx.rnd.number
    session.flush()
    return ctx.team


# --- "Zoek de beste met mijn schattingen" ---------------------------------------------------


def latest_search(session: Session, user_id: int) -> m.GoldenSubSearch | None:
    S = m.GoldenSubSearch
    return session.scalars(
        select(S).where(S.user_id == user_id).order_by(S.created_at.desc(), S.id.desc()).limit(1)
    ).first()


def _key(guesses: Mapping[int, int | None]) -> dict[str, int | None]:
    return {str(k): v for k, v in sorted(guesses.items())}


def matches(search: m.GoldenSubSearch, ctx: Context) -> bool:
    """Was this search made for what the screen shows now (round, run, subs, guesses)?"""
    return (
        search.round_id == ctx.rnd.id
        and search.projection_run_id == ctx.run.id
        and search.subs_left == ctx.left
        and search.returns == _key(ctx.returns)
    )


def start_search(
    session: Session, user_id: int, now: datetime, guesses: Mapping[int, int | None]
) -> m.GoldenSubSearch:
    """A search for these guesses, reusing one already made or queued for them; it
    replaces the user's older ones (one at a time, kept for a day)."""
    ctx = context(session, user_id, now, guesses)
    if not ctx.returns:
        raise ValueError("Kies eerst een terugkeerronde.")
    current = latest_search(session, user_id)
    if current is not None and current.status != "failed" and matches(current, ctx):
        return current
    S = m.GoldenSubSearch
    session.execute(delete(S).where(S.user_id == user_id))
    search = S(
        user_id=user_id, team_id=ctx.team.id, round_id=ctx.rnd.id, projection_run_id=ctx.run.id,
        returns=_key(ctx.returns), subs_left=ctx.left, status="queued", created_at=now,
    )  # fmt: skip
    session.add(search)
    session.flush()
    return search


def run_search(session: Session, search_id: int, now: datetime) -> None:
    """The worker's half: the transfer model on the guessed xp, swaps in the next round
    only, the same limits and time as the advice."""
    search = session.get(m.GoldenSubSearch, search_id)
    if search is None or search.status != "queued":
        return
    guesses = {int(k): v for k, v in search.returns.items()}
    try:
        ctx = context(session, search.user_id, now, guesses)
    except NotAvailable:
        search.status, search.finished_at = "failed", now
        return
    plans = transfer_options(
        ctx.pool, ctx.rules, ctx.squad, ctx.horizon, n=transfers.OPTIONS,
        t_max=ctx.left, unused_bonus=ctx.bonus, budget=ctx.budget, unbuyable=ctx.gone,
        swap_rounds=[ctx.horizon[0]], time_limit=transfers.TIME_LIMIT_S,
        next_time_limit=transfers.OPTION_TIME_LIMIT_S,
    )  # fmt: skip
    search.result = [
        {
            "status": p.info.status,
            "gain_points": round(p.gain_points, 1),
            "swaps": [{"round": s.round, "out": s.out, "in": s.inn} for s in p.swaps],
        }
        for p in plans
    ]
    search.status, search.finished_at = "done", now


def forget_searches(session: Session, now: datetime) -> int:
    S = m.GoldenSubSearch
    return session.execute(delete(S).where(S.created_at < now - SEARCH_KEPT)).rowcount
