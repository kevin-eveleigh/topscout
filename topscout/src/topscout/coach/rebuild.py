"""The weekly rebuild (slice 8, round mode; docs/designs/weekly-draft.md): in a free round
Deze week shows the best 18 for that round, the changes from your 18 of the last round
with a reason each, your Altijd / Nooit kiezen choices, a checklist to type the changes
into Scorito, and "Alles overnemen".

The rules this module owns (the design's W items and the eng review's R items):

- **The base** is the roster newest at the previous round's deadline, frozen: mid-week
  syncs and adopting don't move it; "aanpassen" replaces it (R3, `base_roster_id`).
  Scorito empties every team at the winter break, so in the half's first free round
  nothing is kept and all 18 are buys; base players get a "weer" mark (W22). In the later
  free rounds Scorito drops every base player whose price rose since the last deadline,
  so the base minus those is what Scorito still holds ("kept"); their places are "koop"
  rows, paired with the same player when he is bought back (R12, W23).
- **The solve** runs in the request (R4): the market at the projection run's cutoff plus
  the base's players who left it, the run's xp for the round, the half's budget. Players
  who left are always sold (R2). Among equal squads the players you hold are kept (W4,
  R1). A time limit or an error shows the last good draft "niet bijgewerkt".
- **Choices** (W7, W17, W18, W20) are per team and carry over until removed; one on a
  player no longer in the game drops off with a note. A hand pick is Altijd kiezen on the
  pick plus Nooit kiezen on the player he replaces (R5).
- **Changes** pair by price within a position; reasons in order: left the league, out or
  doubtful, your choice, else the expected gain (R6). Rows go cheapest-first, so the money
  left never drops below zero while you type them (W13).
- **The checklist** counts from the done squad: the kept base plus the ticked changes
  (R9). Done ticks stay as "gedaan".
- **Writes** carry the revision they saw; an older one is refused (R11). Adopting
  re-solves, is refused after the deadline, and clears a lineup entered by hand that
  holds a sold player (R10). Once adopted, "Je 18 wijzigen" swaps one player out and
  one in (Eruit / Erin, W26) for when Scorito holds something else.
- **Costs** ("Zonder Pepi: 6 punten minder") are computed when a shirt is tapped, one
  exact solve each, and the hand-pick candidates likewise (R8).
"""

from __future__ import annotations

import threading
from collections import Counter, OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from engine.decisions import decision_cost
from engine.draft import DraftModel, DraftProblem
from engine.pool import Pool
from engine.ruleset import POSITIONS, Half, Ruleset
from engine.scoring import squad_value
from engine.solution import Solution
from topscout.coach import calculator, labels, round_selection, teams
from topscout.core import models as m
from topscout.projections import live
from topscout.projections.explanation import Explanation

SOLVE_LIMIT = 5.0  # seconds (R4)
CANDIDATES = 5  # hand-pick candidates per spot (R5)
# Scorito reprices the whole market for the second half: at least this many listings that
# start after the previous round's deadline mean the new prices are in (W8, first row).
PRICES_IN_MIN = 50
STEPS = ("lineup", "captain", "prediction")
POSITION_NAME = calculator.POSITION_NAME
OUT_WORD = {"injury": "geblesseerd", "suspension": "geschorst", "illness": "ziek"}
REASON_WORD = {"injury": "blessure", "suspension": "schorsing", "illness": "ziek"}


class Stale(Exception):
    """A write that saw an older revision (another device, or a slow answer)."""

    message = "Bijgewerkt op een ander apparaat."


class Refused(Exception):
    """Not possible now: the reason, in Dutch, for the screen."""


# --- which round ----------------------------------------------------------------------------


def is_free(rules: Ruleset, round_no: int) -> bool:
    """A free-change round: the whole squad may change (rounds 18-22 in 2026-27)."""
    half = rules.half_for(round_no)
    return half.free_rounds[0] <= round_no <= half.free_rounds[1]


def is_emptied(half: Half, round_no: int) -> bool:
    """The half's first free round: Scorito empties every team at the break (W22)."""
    return round_no == half.free_rounds[0]


def open_round(session: Session, now: datetime) -> tuple[m.Round, Ruleset] | None:
    """The round to rebuild for: the next deadline's, when it is a free round."""
    rnd = teams.next_round(session, now)
    if rnd is None:
        return None
    rules = teams.ruleset_for(session, rnd.season_id)
    return (rnd, rules) if is_free(rules, rnd.number) else None


def state_of(session: Session, team: m.Team, rnd: m.Round, now: datetime) -> m.RoundRebuild:
    row = session.scalar(
        select(m.RoundRebuild).where(
            m.RoundRebuild.team_id == team.id, m.RoundRebuild.round_id == rnd.id
        )
    )
    if row is None:
        row = m.RoundRebuild(team_id=team.id, round_id=rnd.id, updated_at=now)
        session.add(row)
        session.flush()
    return row


def previous_round(session: Session, rnd: m.Round) -> m.Round | None:
    return session.scalar(
        select(m.Round).where(m.Round.season_id == rnd.season_id, m.Round.number == rnd.number - 1)
    )


def base_roster(
    session: Session, team: m.Team, prev: m.Round | None, state: m.RoundRebuild
) -> m.TeamRoster | None:
    """The 18 the changes count from (R3): "aanpassen"'s, else the roster that was newest
    at the previous round's deadline."""
    if state.base_roster_id is not None:
        roster = session.get(m.TeamRoster, state.base_roster_id)
        if roster is not None:
            return roster
    if prev is None or prev.deadline_at is None:
        return None
    return session.scalars(
        select(m.TeamRoster)
        .where(m.TeamRoster.team_id == team.id, m.TeamRoster.created_at <= prev.deadline_at)
        .order_by(m.TeamRoster.created_at.desc(), m.TeamRoster.id.desc())
        .limit(1)
    ).first()


def prices_in(session: Session, rnd: m.Round, half: Half, prev: m.Round | None) -> bool:
    """Whether Scorito's prices for this half are in: only asked for the half's first free
    round, which follows the repricing. Scorito opens the half at the previous round's
    deadline (2026-27: both at 2026-12-18 19:00 UTC) and dated 2025-26's new prices 3 s
    after it, so a price starting at the deadline itself counts too."""
    if prev is None or prev.deadline_at is None or rnd.number != half.free_rounds[0]:
        return True
    ML = m.MarketListing
    n = session.scalar(
        select(func.count())
        .select_from(ML)
        .where(ML.season_id == rnd.season_id, ML.valid_from >= prev.deadline_at)
    )
    return (n or 0) >= PRICES_IN_MIN


# --- caches (R4, R8): the pool per run, solves per (run, choices), one solve at a time ----

_lock = threading.RLock()
_pools: OrderedDict[tuple, tuple[Pool, frozenset[int]]] = OrderedDict()
_solves: OrderedDict[tuple, tuple[DraftModel, Solution | None]] = OrderedDict()
_answers: OrderedDict[tuple, Any] = OrderedDict()


def _remember(store: OrderedDict, key: tuple, make: Callable[[], Any], size: int) -> Any:
    with _lock:
        if key in store:
            store.move_to_end(key)
            return store[key]
        value = make()
        store[key] = value
        while len(store) > size:
            store.popitem(last=False)
        return value


def clear_caches() -> None:
    with _lock:
        _pools.clear()
        _solves.clear()
        _answers.clear()


# --- the context of one request ---------------------------------------------------------------


@dataclass
class Ctx:
    session: Session
    team: m.Team
    rnd: m.Round
    prev: m.Round | None
    rules: Ruleset
    half: Half
    state: m.RoundRebuild
    now: datetime
    run: m.ProjectionRun
    pool: Pool
    gone: frozenset[int]
    base: list[int]  # the frozen 18 (empty: not known)
    base_roster_id: int | None
    risen: dict[int, tuple[int, int]]  # base players Scorito dropped: (old, new price)
    kept: list[int]  # the base without them: what Scorito holds before any change
    emptied: bool  # the half's first free round: Scorito emptied every team (W22)
    choices: dict[int, dict[str, Any]]
    notes: list[str] = field(default_factory=list)

    @property
    def budget(self) -> int:
        return self.half.budget

    @property
    def locks(self) -> frozenset[int]:
        return frozenset(p for p, c in self.choices.items() if c["c"] == "lock")

    @property
    def blocks(self) -> frozenset[int]:
        return frozenset(p for p, c in self.choices.items() if c["c"] == "block")

    @property
    def done(self) -> list[int]:
        """The kept base plus the ticked changes: what Scorito holds now, as far as we know."""
        squad = set(self.kept)
        for t in self.state.ticks or []:
            if t.get("out") is not None:
                squad.discard(t["out"])
            squad.add(t["in"])
        return sorted(squad)

    def price(self, pid: int) -> int:
        return self.pool.player(pid).price

    def cost(self, ids: Iterable[int]) -> int:
        return sum(self.price(p) for p in ids)

    def points(self, units: int) -> float:
        return units / (100 * self.rules.scale)

    def xp(self, pid: int) -> float:
        return self.pool.xp_of(pid, self.rnd.number) / 100


class NoProjections(Refused):
    pass


def context(session: Session, team: m.Team, rnd: m.Round, now: datetime) -> Ctx:
    rules = teams.ruleset_for(session, rnd.season_id)
    half = rules.half_for(rnd.number)
    state = state_of(session, team, rnd, now)
    prev = previous_round(session, rnd)
    roster = base_roster(session, team, prev, state)
    base = teams.roster_players(session, roster.id) if roster else []
    run = live.latest(session, rnd.season_id)
    if run is None or rnd.number not in (run.params.get("target_rounds") or []):
        raise NoProjections(f"Nog geen verwachtingen voor ronde {rnd.number}.")
    adopted = (state.adopted or {}).get("squad", [])
    ticked = [t["in"] for t in state.ticks or []]
    extra = tuple(sorted({*base, *adopted, *ticked}))
    pool, gone = _remember(
        _pools,
        (run.id, rnd.number, extra),
        lambda: (lambda pg: (pg[0], frozenset(pg[1])))(
            teams.squad_pool(session, run, [rnd.number], list(extra))
        ),
        16,
    )
    emptied = is_emptied(half, rnd.number)
    risen: dict[int, tuple[int, int]] = {}
    if base and not emptied and prev is not None and prev.deadline_at is not None:
        before = teams.listings_for(session, rnd.season_id, base, prev.deadline_at)
        for p in base:
            if p in gone or p not in before:
                continue
            old, new = before[p].price, pool.player(p).price
            if new > old:
                risen[p] = (old, new)
    ctx = Ctx(
        session=session, team=team, rnd=rnd, prev=prev, rules=rules, half=half, state=state,
        now=now, run=run, pool=pool, gone=gone, base=base,
        base_roster_id=roster.id if roster else None, risen=risen,
        kept=[] if emptied else [p for p in base if p not in risen], emptied=emptied,
        choices={},
    )  # fmt: skip
    ctx.choices = _choices(ctx)
    return ctx


def _choices(ctx: Ctx) -> dict[int, dict[str, Any]]:
    """The team's choices, without those on players no longer in the game (W17): they drop
    off for good, with a note for this round."""
    raw = dict(ctx.team.rebuild_choices or {})
    keep: dict[str, Any] = {}
    out: dict[int, dict[str, Any]] = {}
    dropped = []
    for key, c in raw.items():
        pid = int(key)
        if pid not in ctx.pool or pid in ctx.gone:
            dropped.append(pid)
            continue
        keep[key] = c
        out[pid] = c
    if dropped:
        names = _names(ctx, dropped)
        ctx.team.rebuild_choices = keep
        ctx.state.notes = [
            *(ctx.state.notes or []),
            *(
                f"{names.get(p, {}).get('name', '?')} speelt niet meer in de Eredivisie: "
                "je keuze is weggehaald."
                for p in dropped
            ),
        ]
        ctx.session.flush()
    return out


def _names(ctx: Ctx, ids: Iterable[int]) -> dict[int, dict]:
    return labels.players(ctx.session, ids, ctx.now, ctx.team.season_id)


# --- the solve ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Solved:
    model: DraftModel | None
    solution: Solution | None
    status: str  # ok | infeasible | time_limit | error


def solve(
    ctx: Ctx,
    locks: Iterable[int] | None = None,
    blocks: Iterable[int] | None = None,
) -> Solved:
    """The best 18 under these choices (default: the user's own), cached per run and
    choices. Held players win ties (W4); players who left are excluded (R2)."""
    locks = frozenset(ctx.locks if locks is None else locks)
    blocks = frozenset(ctx.blocks if blocks is None else blocks) | ctx.gone
    owned = frozenset(ctx.done)
    key = (ctx.run.id, ctx.rnd.number, ctx.budget, ctx.rules.content_hash, locks, blocks, owned)

    def make() -> tuple[DraftModel | None, Solution | None, str]:
        try:
            problem = DraftProblem(
                ctx.pool, ctx.rules, ctx.budget, locks=locks, excludes=blocks - locks,
                owned=owned,
            )  # fmt: skip
            model = DraftModel(problem)
            sol = model.solve(time_limit=SOLVE_LIMIT)
        except Exception:
            return None, None, "error"
        if sol is None:
            return model, None, "infeasible"
        if not sol.info.is_exact:
            return model, sol, "time_limit"
        return model, sol, "ok"

    with _lock:  # one HiGHS model is never used by two threads at once
        model, sol, status = _remember(_solves, key, make, 32)
    return Solved(model, sol, status)


def broken_rules(ctx: Ctx, locks: Iterable[int]) -> list[dict[str, Any]]:
    """Why the Altijd kiezen choices can't all hold (W8), naming the players. Not the
    golden-sub `rule_breaks`: in a free round no club may exceed the limit."""
    locks = sorted(set(locks))
    names = _names(ctx, locks)
    nm = lambda ids: ", ".join(names.get(p, {}).get("name", "?") for p in ids)  # noqa: E731
    found = []
    by_club: dict[int, list[int]] = {}
    for p in locks:
        by_club.setdefault(ctx.pool.player(p).club, []).append(p)
    short = labels.clubs(ctx.session)
    for club, ids in sorted(by_club.items()):
        if len(ids) > ctx.rules.max_per_club:
            found.append({
                "message": f"Dan {len(ids)} van {short.get(club, '?')} ({nm(ids)}). "
                           f"Maximaal {ctx.rules.max_per_club} per club.",
                "players": ids,
            })  # fmt: skip
    for pos in POSITIONS:
        ids = [p for p in locks if ctx.pool.player(p).position == pos]
        need = ctx.rules.positions[pos]
        if len(ids) > need:
            found.append({
                "message": f"Dan {len(ids)} {POSITION_NAME[pos]} ({nm(ids)}). Maximaal {need}.",
                "players": ids,
            })  # fmt: skip
    total = ctx.cost(locks)
    if total > ctx.budget:
        found.append({
            "message": f"Samen {money(total)} ({nm(locks)}). Het budget is {money(ctx.budget)}.",
            "players": locks,
        })  # fmt: skip
    if not found:
        found.append(
            {
                "message": "Met je keuzes past geen team binnen de regels. Haal een keuze weg.",
                "players": locks,
            }
        )
    return found


def money(amount: int) -> str:
    """€ 49,6 mln"""
    text = f"{amount / 1_000_000:.1f}".replace(".", ",").replace(",0", "")
    return f"€ {text} mln"


def _draft(ctx: Ctx, sol: Solution) -> dict[str, Any]:
    lu = sol.lineups[0]
    return {
        "squad": list(sol.squad),
        "starters": list(lu.starters),
        "bench": list(lu.bench),
        "tribune": list(lu.tribune),
        "captain": lu.captain,
        "units": sol.units,
        "run_id": ctx.run.id,
        "solved_at": ctx.now.isoformat(),
    }


def _draft_of_squad(ctx: Ctx, squad: Iterable[int]) -> dict[str, Any]:
    units, lineups = squad_value(ctx.pool, ctx.rules, squad, [ctx.rnd.number])
    lu = lineups[0]
    return {
        "squad": sorted(squad),
        "starters": list(lu.starters),
        "bench": list(lu.bench),
        "tribune": list(lu.tribune),
        "captain": lu.captain,
        "units": units,
    }


# --- changes and reasons (R6) --------------------------------------------------------------------


def pair(ctx: Ctx, start: Iterable[int], target: Iterable[int]) -> list[dict[str, Any]]:
    """Per position, the outs and the ins each by price (high first, then id), paired in
    that order; an in without an out is a "koop" row. A player Scorito dropped for a price
    rise and bought back is a koop row of his own, never paired with an out (W23).
    Cheapest first (W13)."""
    start, target = set(start), set(target)
    rows = []
    for pos in POSITIONS:
        key = lambda p: (-ctx.price(p), p)  # noqa: E731
        outs = sorted((p for p in start - target if ctx.pool.player(p).position == pos), key=key)
        ins = sorted((p for p in target - start if ctx.pool.player(p).position == pos), key=key)
        for back in [p for p in ins if p in ctx.risen]:
            ins.remove(back)
            rows.append({"out": None, "in": back, "position": pos, "net": ctx.price(back)})
        for i in range(max(len(outs), len(ins))):
            out = outs[i] if i < len(outs) else None
            inn = ins[i] if i < len(ins) else None
            net = (ctx.price(inn) if inn else 0) - (ctx.price(out) if out else 0)
            rows.append({"out": out, "in": inn, "position": pos, "net": net})
    order = {pos: i for i, pos in enumerate(POSITIONS)}
    return sorted(rows, key=lambda r: (r["net"], order[r["position"]], r["out"] or 0, r["in"] or 0))


def _surname(name: str) -> str:
    return name.split(" ")[-1] if name else "?"


def _availability_text(state: m.AvailabilityState) -> str:
    if state.status == "out":
        return OUT_WORD.get(state.reason or "", "valt af")
    word = REASON_WORD.get(state.reason or "")
    return f"twijfelachtig ({word})" if word else "twijfelachtig"


def reasons(ctx: Ctx, rows: list[dict[str, Any]], names: dict[int, dict]) -> None:
    """Each row's reason, in place: left the league, out or doubtful, your choice, else the
    gain; a koop row for a player Scorito dropped says so (R6, R12)."""
    ids = [p for r in rows for p in (r["out"], r["in"]) if p is not None]
    hurt = calculator.unavailable(ctx.session, ids)
    fixtures = _round_fixtures(ctx)
    risen_by_pos: dict[str, list[int]] = {}
    for p in sorted(ctx.risen, key=lambda p: (-ctx.price(p), p)):
        risen_by_pos.setdefault(ctx.pool.player(p).position, []).append(p)
    nm = lambda p: _surname(names.get(p, {}).get("name", "?"))  # noqa: E731
    for r in rows:  # a player bought back takes his own row first (W23)
        if r["out"] is None and r["in"] in ctx.risen:
            r["dropped"] = r["in"]
            risen_by_pos[r["position"]].remove(r["in"])
    for r in rows:
        out, inn = r["out"], r["in"]
        reason: dict[str, Any]
        if out is None:
            dropped = risen_by_pos.get(r["position"], [])
            if r.get("dropped") is not None or dropped:
                who = r.get("dropped") or dropped.pop(0)
                r["dropped"] = who
                text = f"Prijs gestegen: {nm(who)} door Scorito uit je team gehaald"
                reason = {"kind": "risen", "text": text}
            else:
                reason = {"kind": "buy", "text": None}
        elif out in ctx.gone:
            reason = {"kind": "departed", "text": f"{nm(out)} niet meer in de Eredivisie"}
        elif out in hurt:
            reason = {"kind": "availability", "status": hurt[out].status,
                      "text": f"{nm(out)} {_availability_text(hurt[out])}"}  # fmt: skip
        elif (inn is not None and inn in ctx.locks) or out in ctx.blocks:
            reason = {"kind": "choice", "text": "jouw keuze"}
        else:
            reason = {"kind": "gain", "text": None}
        if reason["kind"] == "buy" and ctx.emptied:
            pass  # the whole team is bought (W22): no reason per player
        elif reason["kind"] in ("gain", "buy") and inn is not None:
            gain = round(ctx.xp(inn) - (ctx.xp(out) if out is not None else 0))
            sign = "+" if gain >= 0 else "\u2212"
            where = fixtures.get(ctx.pool.player(inn).club)
            text = f"{nm(inn)} {sign}{abs(gain)} verwacht"
            if where:
                text += f" · {where}"
            reason["text"] = text
        r["reason"] = reason


def _round_fixtures(ctx: Ctx) -> dict[int, str]:
    """club id -> "thuis tegen HEE" for the round's first match of each club."""
    short = labels.clubs(ctx.session)
    out: dict[int, str] = {}
    for f in ctx.session.scalars(
        select(m.Fixture).where(m.Fixture.round_id == ctx.rnd.id).order_by(m.Fixture.kickoff_at)
    ):
        out.setdefault(f.home_club_id, f"thuis tegen {short.get(f.away_club_id, '?')}")
        out.setdefault(f.away_club_id, f"uit tegen {short.get(f.home_club_id, '?')}")
    return out


# --- the view ------------------------------------------------------------------------------------


def view(session: Session, team: m.Team, rnd: m.Round, now: datetime) -> dict[str, Any]:
    """The free round's rebuild for Deze week (W14), as plain data."""
    rules = teams.ruleset_for(session, rnd.season_id)
    half = rules.half_for(rnd.number)
    state = state_of(session, team, rnd, now)
    out: dict[str, Any] = {
        "round": rnd.number,
        "last_free_round": half.free_rounds[1],
        "deadline_at": rnd.deadline_at,
        "state": "ready",
        "message": None,
        "provisional": half.status != "confirmed",
        "budget": half.budget,
        "revision": state.revision,
    }
    prev = previous_round(session, rnd)
    if not prices_in(session, rnd, half, prev):
        return {**out, "state": "before_prices"}
    try:
        ctx = context(session, team, rnd, now)
    except NoProjections as exc:
        return {**out, "state": "no_projections", "message": str(exc)}
    return {**out, **_view(ctx)}


def _view(ctx: Ctx) -> dict[str, Any]:
    st = ctx.state
    solved = solve(ctx)
    stale = False
    broken: list[dict[str, Any]] = []
    if solved.status == "ok":
        best = _draft(ctx, solved.solution)
        if st.draft != best:
            st.draft = best
    elif solved.status == "infeasible":
        broken = broken_rules(ctx, ctx.locks)
        best = st.draft
    else:
        stale = True
        best = st.draft
    adopted = st.adopted
    shown = adopted or best
    names = _names(ctx, {
        *ctx.base, *(shown["squad"] if shown else []), *(best["squad"] if best else []),
        *ctx.choices,
    })  # fmt: skip

    base_units = None
    if len(ctx.base) == ctx.rules.squad_size:
        try:
            base_units, _ = squad_value(ctx.pool, ctx.rules, ctx.base, [ctx.rnd.number])
        except (ValueError, KeyError):
            base_units = None

    result: dict[str, Any] = {
        "revision": st.revision,
        "stale": stale,
        "broken": broken,
        "base": {
            "round": ctx.prev.number if ctx.prev else None,
            "known": bool(ctx.base),
            "corrected": st.base_roster_id is not None,
            "emptied": ctx.emptied,
            "risen": [
                {**_brief(ctx, p, names), "old_price": o, "new_price": n}
                for p, (o, n) in sorted(ctx.risen.items())
            ],
        },
        "choices": _choice_lines(ctx, names),
        "notes": list(st.notes or []),
        "lineup_cleared": st.lineup_cleared_at is not None,
        "players": [],
        "summary": None,
        "changes": [],
        "checklist": None,
        "adopted": None,
        "banner": None,
        "prediction": _prediction(ctx),
    }
    if shown is None:
        if not broken and not stale:
            result["stale"] = True
        return result

    rows = pair(ctx, ctx.kept, shown["squad"])
    reasons(ctx, rows, names)
    result["players"] = _shirts(ctx, shown, names)
    result["changes"] = [_row(ctx, r, names) for r in rows]
    result["summary"] = {
        "changes": len(rows),
        "gain": round(ctx.points(shown["units"] - base_units)) if base_units is not None else None,
        "expected": round(ctx.points(shown["units"]), 1),
        "cost": ctx.cost(shown["squad"]),
        "budget": ctx.budget,
    }
    result["checklist"] = _checklist(ctx, shown["squad"], names)
    if adopted:
        result["adopted"] = {"at": adopted.get("at"), "squad": adopted["squad"]}
        if best and set(best["squad"]) != set(adopted.get("proposal") or adopted["squad"]):
            result["banner"] = _banner(ctx, adopted, best, names)
    return result


def _prediction(ctx: Ctx) -> dict[str, Any] | None:
    """The Wedstrijd van de week from the rebuild's own run (W27): the advice for the old
    18 may not exist in a free round."""
    from topscout.coach import recommend  # recommend imports the coach modules

    return labels.prediction(ctx.session, recommend.prediction_for(ctx.session, ctx.rnd, ctx.run))


def _brief(ctx: Ctx, pid: int | None, names: dict[int, dict]) -> dict[str, Any] | None:
    if pid is None:
        return None
    meta = names.get(pid) or {"name": "?", "club": None, "position": ctx.pool.player(pid).position}
    return {"player_id": pid, **meta, "price": ctx.price(pid) if pid in ctx.pool else None}


def _row(ctx: Ctx, r: dict[str, Any], names: dict[int, dict]) -> dict[str, Any]:
    return {
        "out": _brief(ctx, r["out"], names),
        "in": _brief(ctx, r["in"], names),
        "dropped": _brief(ctx, r.get("dropped"), names),
        "again": r["in"] is not None and r["in"] in ctx.base,
        "net": r["net"],
        "reason": r.get("reason", {"kind": "gain", "text": None}),
    }


def _choice_lines(ctx: Ctx, names: dict[int, dict]) -> list[dict[str, Any]]:
    return [
        {
            "player": _brief(ctx, p, names),
            "choice": c["c"],
            "round": c.get("round"),
            "hand_pick_for": c.get("for"),
        }
        for p, c in sorted(ctx.choices.items(), key=lambda kv: (kv[1]["c"], kv[0]))
    ]


def _shirts(ctx: Ctx, draft: dict[str, Any], names: dict[int, dict]) -> list[dict[str, Any]]:
    """The 18 on the pitch, as Deze week's shirts: role, captain, xp, start chance, the
    match, availability (a kept player who is out or doubtful shows it, R13) and the
    choice."""
    from topscout.coach import week as week_view  # week imports this module

    squad = draft["squad"]
    role = {
        **dict.fromkeys(draft["starters"], "xi"),
        **dict.fromkeys(draft["bench"], "bench"),
        **dict.fromkeys(draft["tribune"], "tribune"),
    }
    rnd_id = ctx.rnd.id
    P = m.PlayerRoundProjection
    rows = {
        r.player_id: r
        for r in ctx.session.scalars(
            select(P).where(
                P.projection_run_id == ctx.run.id, P.round_id == rnd_id, P.player_id.in_(squad)
            )
        )
    }
    explained = {p: Explanation.of(rows[p].components if p in rows else None) for p in squad}
    fixtures = week_view._fixtures(ctx.session, explained.values())
    hurt = calculator.unavailable(ctx.session, squad)
    base = set(ctx.base)
    out = []
    for p in squad:
        meta = names.get(p) or {"name": "?", "club": None, "position": "?"}
        ex = explained[p]
        calc = ex.calculation()
        row = rows.get(p)
        choice = ctx.choices.get(p)
        out.append({
            "player_id": p, **meta, "role": role.get(p), "captain": p == draft["captain"],
            "xp": ctx.xp(p), "price": ctx.price(p),
            "p_start": calc.start_chance if calc else _p_start(row),
            "vs_normal": calc.vs_normal if calc else None,
            "fixtures": week_view._fixture_lines(fixtures, ex, meta.get("club")),
            "availability": labels.availability(hurt.get(p)),
            "choice": choice["c"] if choice else None,
            "in_base": p in base,
            "departed": p in ctx.gone,
        })  # fmt: skip
    return sorted(out, key=week_view._order)


def _p_start(row: m.PlayerRoundProjection | None) -> float | None:
    return float(row.p_start) if row is not None and row.p_start is not None else None


def _checklist(ctx: Ctx, target: list[int], names: dict[int, dict]) -> dict[str, Any]:
    """The steps from the done squad to the target (R9), cheapest first; done ticks stay."""
    st = ctx.state
    done = ctx.done
    start_money = ctx.budget - ctx.cost(p for p in done if p in ctx.pool)
    open_rows = pair(ctx, done, target)
    reasons(ctx, open_rows, names)
    steps = []
    money_left = start_money
    for t in st.ticks or []:
        steps.append({
            "out": _brief(ctx, t.get("out"), names), "in": _brief(ctx, t["in"], names),
            "net": (ctx.price(t["in"]) - (ctx.price(t["out"]) if t.get("out") else 0)),
            "done": True, "money_after": None, "fits_now": True, "reason": None,
        })  # fmt: skip
    for r in open_rows:
        money_left -= r["net"]
        steps.append({
            "out": _brief(ctx, r["out"], names), "in": _brief(ctx, r["in"], names),
            "net": r["net"], "done": False, "money_after": money_left,
            "fits_now": start_money - r["net"] >= 0, "reason": r["reason"],
        })  # fmt: skip
    return {
        "money_start": start_money,
        "steps": steps,
        "done": sum(1 for s in steps if s["done"]),
        "total": len(steps),
        "extra": {s: s in (st.steps or []) for s in STEPS},
    }


def _banner(ctx: Ctx, adopted: dict, best: dict, names: dict[int, dict]) -> dict[str, Any]:
    """A newer best 18 after adopting (W9): the exact difference, never a silent change."""
    rows = pair(ctx, adopted["squad"], best["squad"])
    hurt = calculator.unavailable(ctx.session, adopted["squad"])
    news = [p for p in adopted["squad"] if p in hurt and p not in best["squad"]]
    adopted_units = adopted.get("units")
    if adopted_units is None:
        adopted_units = _draft_of_squad(ctx, adopted["squad"])["units"]
    return {
        "at": ctx.run.as_of,
        "reason": (
            "nieuws over " + ", ".join(_surname(names.get(p, {}).get("name", "?")) for p in news)
            if news
            else "nieuwe verwachtingen"
        ),
        "changes": [_row(ctx, r, names) for r in rows],
        "gain": round(ctx.points(best["units"] - adopted_units)),
        "squad": best["squad"],
    }


# --- writes --------------------------------------------------------------------------------------


def _check(state: m.RoundRebuild, revision: int) -> None:
    if revision != state.revision:
        raise Stale()


def _bump(state: m.RoundRebuild, now: datetime) -> None:
    state.revision += 1
    state.updated_at = now


def set_choice(ctx: Ctx, player: int, choice: str, revision: int) -> None:
    """Altijd kiezen (lock), Vrij (free) or Nooit kiezen (block) for one player (W7, W18)."""
    _check(ctx.state, revision)
    if choice not in ("lock", "free", "block"):
        raise Refused("Onbekende keuze.")
    if player not in ctx.pool or player in ctx.gone:
        raise Refused("Die speler staat niet op de markt.")
    choices = dict(ctx.team.rebuild_choices or {})
    key = str(player)
    if choice == "free":
        choices.pop(key, None)
    else:
        choices[key] = {"c": choice, "round": ctx.rnd.number}
    ctx.team.rebuild_choices = choices
    ctx.choices = _choices(ctx)
    _bump(ctx.state, ctx.now)


def hand_pick(ctx: Ctx, tapped: int, pick: int, revision: int) -> None:
    """ "Zelf een ander kiezen" (W20, R5): the pick on Altijd kiezen, the tapped player on
    Nooit kiezen, lifting an earlier hand pick for that same player."""
    _check(ctx.state, revision)
    for p in (tapped, pick):
        if p not in ctx.pool or p in ctx.gone:
            raise Refused("Die speler staat niet op de markt.")
    if ctx.pool.player(tapped).position != ctx.pool.player(pick).position:
        raise Refused("Kies een speler op dezelfde positie.")
    choices = {k: c for k, c in (ctx.team.rebuild_choices or {}).items() if c.get("for") != tapped}
    choices[str(pick)] = {"c": "lock", "round": ctx.rnd.number, "for": tapped}
    choices[str(tapped)] = {"c": "block", "round": ctx.rnd.number}
    ctx.team.rebuild_choices = choices
    ctx.choices = _choices(ctx)
    _bump(ctx.state, ctx.now)


def tick(ctx: Ctx, out: int | None, inn: int, done: bool, revision: int) -> None:
    """A checklist change done (or undone) in Scorito (W5): the record the steps count from
    (R9)."""
    _check(ctx.state, revision)
    ticks = [t for t in ctx.state.ticks or [] if not (t.get("out") == out and t["in"] == inn)]
    if done:
        squad = set(ctx.done)
        if out is not None and out not in squad:
            raise Refused("Die speler zit niet meer in je team.")
        if inn in squad or inn not in ctx.pool:
            raise Refused("Die speler zit al in je team.")
        ticks.append({"out": out, "in": inn})
    ctx.state.ticks = ticks
    _bump(ctx.state, ctx.now)


def step(ctx: Ctx, name: str, done: bool, revision: int) -> None:
    """The ticks after the changes: lineup, captain, prediction (W5)."""
    _check(ctx.state, revision)
    if name not in STEPS:
        raise Refused("Onbekende stap.")
    steps = [s for s in ctx.state.steps or [] if s != name]
    if done:
        steps.append(name)
    ctx.state.steps = steps
    _bump(ctx.state, ctx.now)


def set_base(ctx: Ctx, roster_id: int) -> None:
    """ "aanpassen": the corrected 18 becomes the base (R3)."""
    ctx.state.base_roster_id = roster_id
    _bump(ctx.state, ctx.now)


def adopt(
    ctx: Ctx, revision: int, squad: Iterable[int], clock: Callable[[], datetime]
) -> m.TeamRoster:
    """ "Alles overnemen" / "Gebruiken" (W6, W9): the shown best 18 becomes the squad for
    the round, re-solved first; refused after the deadline (W13, rechecked after the solve)
    and when the proposal changed since it was shown. A lineup entered by hand for the
    round that holds a sold player is cleared (R10)."""
    _check(ctx.state, revision)
    if ctx.rnd.deadline_at is not None and ctx.now >= ctx.rnd.deadline_at:
        raise Refused(f"De deadline van ronde {ctx.rnd.number} is voorbij.")
    solved = solve(ctx)
    if solved.status != "ok":
        raise Refused("Het team kon niet opnieuw worden berekend. Probeer het zo opnieuw.")
    best = _draft(ctx, solved.solution)
    if sorted(squad) != best["squad"]:
        raise Stale()
    now = clock()
    if ctx.rnd.deadline_at is not None and now >= ctx.rnd.deadline_at:
        raise Refused(f"De deadline van ronde {ctx.rnd.number} is voorbij.")
    roster, _ = teams.commit_roster(
        ctx.session, ctx.team, best["squad"], source="draft_commit",
        effective_round=ctx.rnd.number, now=now,
    )  # fmt: skip
    if round_selection.squad_changed(ctx.session, ctx.team, ctx.rnd, best["squad"], now):
        ctx.state.lineup_cleared_at = now
    ctx.state.adopted = {**best, "at": now.isoformat(), "roster_id": roster.id}
    ctx.state.draft = best
    _bump(ctx.state, now)
    return roster


# --- Je 18 wijzigen: Eruit / Erin after adopting (W26) -------------------------------------------

SWAP_OPTIONS = 12


def _adopted_squad(ctx: Ctx) -> list[int]:
    adopted = (ctx.state.adopted or {}).get("squad")
    if not adopted:
        raise Refused("Neem eerst je 18 over.")
    return list(adopted)


def swap_options(ctx: Ctx, out: int) -> list[dict[str, Any]]:
    """Who can come in for `out` in your adopted 18: the same position, best expected
    first; who doesn't fit the money or the club limit says why (W26)."""
    squad = _adopted_squad(ctx)
    if out not in squad:
        raise Refused("Die speler zit niet in je 18.")
    pos = ctx.pool.player(out).position
    rest = set(squad) - {out}
    total = ctx.cost(p for p in rest if p in ctx.pool)
    clubs = Counter(ctx.pool.player(p).club for p in rest if p in ctx.pool)
    short = labels.clubs(ctx.session)
    found = sorted(
        (p for p in ctx.pool.players
         if p.position == pos and p.id not in squad and p.id not in ctx.gone),
        key=lambda p: (-ctx.xp(p.id), p.price, p.id),
    )[:SWAP_OPTIONS]  # fmt: skip
    names = _names(ctx, [p.id for p in found])
    options = []
    for p in found:
        why = None
        if total + p.price > ctx.budget:
            why = "past niet in het budget"
        elif clubs[p.club] + 1 > ctx.rules.max_per_club:
            why = f"al {ctx.rules.max_per_club} van {short.get(p.club, '?')}"
        options.append({**_brief(ctx, p.id, names), "xp": ctx.xp(p.id), "fits": why is None,
                        "why_not": why})  # fmt: skip
    return options


def swap(
    ctx: Ctx, out: int, inn: int, revision: int, clock: Callable[[], datetime]
) -> m.TeamRoster:
    """Eruit / Erin (W26): one player out of your adopted 18 and one in, as you did in
    Scorito. It saves the squad, so the lineup advice follows; refused after the deadline."""
    _check(ctx.state, revision)
    now = clock()
    if ctx.rnd.deadline_at is not None and now >= ctx.rnd.deadline_at:
        raise Refused(f"De deadline van ronde {ctx.rnd.number} is voorbij.")
    if inn not in ctx.pool or inn in ctx.gone or not _fits(ctx, out, inn):
        raise Refused("Die speler past niet op die plek.")
    squad = sorted((set(_adopted_squad(ctx)) - {out}) | {inn})
    roster, _ = teams.commit_roster(
        ctx.session, ctx.team, squad, source="manual", effective_round=ctx.rnd.number, now=now
    )
    if round_selection.squad_changed(ctx.session, ctx.team, ctx.rnd, squad, now):
        ctx.state.lineup_cleared_at = now
    # The proposal it was edited against: a "Nieuw voorstel" banner (W9) only shows when
    # the best 18 moves on from that, not for the edit itself.
    proposal = (ctx.state.adopted or {}).get("proposal") or (ctx.state.adopted or {})["squad"]
    ctx.state.adopted = {
        **_draft_of_squad(ctx, squad), "at": now.isoformat(), "roster_id": roster.id,
        "run_id": ctx.run.id, "proposal": proposal,
    }  # fmt: skip
    _bump(ctx.state, now)
    return roster


def _fits(ctx: Ctx, out: int, inn: int) -> bool:
    """`inn` for `out`: same position, not already in, within the budget and club limit."""
    squad = _adopted_squad(ctx)
    if out not in squad or inn in squad:
        return False
    if ctx.pool.player(inn).position != ctx.pool.player(out).position:
        return False
    rest = set(squad) - {out}
    if ctx.cost(p for p in rest if p in ctx.pool) + ctx.price(inn) > ctx.budget:
        return False
    clubs = Counter(ctx.pool.player(p).club for p in rest if p in ctx.pool)
    return clubs[ctx.pool.player(inn).club] + 1 <= ctx.rules.max_per_club


# --- costs and candidates on tap (R8) -----------------------------------------------------------


def _player_choice_free(ctx: Ctx, player: int) -> tuple[frozenset[int], frozenset[int]]:
    return ctx.locks - {player}, ctx.blocks - {player}


def cost(ctx: Ctx, player: int) -> dict[str, Any]:
    """What Altijd and Nooit kiezen cost for one player, in whole points, against the best
    18 without his own choice, and who comes in or goes out (W7, W18, W20)."""
    if player not in ctx.pool:
        raise Refused("Die speler staat niet op de markt.")
    locks, blocks = _player_choice_free(ctx, player)
    key = ("cost", ctx.run.id, ctx.rnd.number, locks, blocks, frozenset(ctx.done), player)

    def make() -> dict[str, Any]:
        free = solve(ctx, locks, blocks)
        if free.status != "ok":
            raise Refused("Haal eerst een keuze weg: zo past geen team.")
        base_sol = free.solution
        names_needed = set(base_sol.squad) | {player}
        answers = {}
        for decision in ("include", "exclude"):
            if player in ctx.gone and decision == "include":
                answers[decision] = {"status": "impossible", "points": None, "swap": []}
                continue
            with _lock:
                dc = decision_cost(free.model, base_sol, player, decision, time_limit=SOLVE_LIMIT)
            if dc.status == "infeasible":
                answers[decision] = {"status": "impossible", "points": None, "swap": []}
                continue
            if not dc.is_exact:
                answers[decision] = {"status": "time_limit", "points": None, "swap": []}
                continue
            other = dc.solution.squad if dc.solution else base_sol.squad
            swap = sorted(set(other) ^ set(base_sol.squad))
            names_needed |= set(swap)
            answers[decision] = {
                "status": "ok",
                "points": round(ctx.points(dc.cost_units)),
                "swap": swap,
            }
        names = _names(ctx, names_needed)
        for a in answers.values():
            a["swap"] = [
                {**_brief(ctx, p, names), "coming": p not in base_sol.squad} for p in a["swap"]
            ]
        return {"player": player, "in_free": player in base_sol.squad, **answers}

    return _remember(_answers, key, make, 128)


def candidates(ctx: Ctx, tapped: int) -> list[dict[str, Any]]:
    """ "Zelf een ander kiezen" (W20, R5): the five best same-position replacements by a
    single swap, each costed exactly with the pick locked and the tapped player blocked."""
    current = solve(ctx)
    if current.status != "ok":
        raise Refused("Haal eerst een keuze weg: zo past geen team.")
    squad = list(current.solution.squad)
    if tapped not in squad:
        raise Refused("Die speler zit niet in het voorstel.")
    key = ("cand", ctx.run.id, ctx.rnd.number, ctx.locks, ctx.blocks, frozenset(ctx.done), tapped)

    def make() -> list[dict[str, Any]]:
        pool, rules = ctx.pool, ctx.rules
        pos = pool.player(tapped).position
        rest = set(squad) - {tapped}
        total = ctx.cost(rest)
        clubs = Counter(pool.player(p).club for p in rest)
        options = []
        for p in pool.players:
            if (
                p.position != pos or p.id in squad or p.id in ctx.gone or p.id in ctx.blocks
                or total + p.price > ctx.budget or clubs[p.club] + 1 > rules.max_per_club
            ):  # fmt: skip
                continue
            units, _ = squad_value(pool, rules, rest | {p.id}, [ctx.rnd.number])
            options.append((-units, p.id))
        out = []
        for _, pid in sorted(options)[:CANDIDATES]:
            locks = (ctx.locks - {tapped}) | {pid}
            blocks = (ctx.blocks - {pid}) | {tapped}
            got = solve(ctx, locks, blocks)
            points = (
                round(ctx.points(current.solution.units - got.solution.units))
                if got.status == "ok"
                else None
            )
            out.append((pid, points))
        names = _names(ctx, [p for p, _ in out])
        return [{**_brief(ctx, p, names), "points": pts} for p, pts in out]

    return _remember(_answers, key, make, 128)
