"""Golden-sub advice (design: Transfers): during the locked stretch, is a swap worth more
than keeping its +250 bonus? The best plan, and up to two next-best ones.

The engine's `transfer` model runs on the latest projection run over the rest of the
half-season (the horizon live runs already cover), with the golden subs the user has
left. Swaps are for the next round only: a golden sub is always made for the coming
round, usually two at once (owner, 2026-10-17); the later rounds count for what the
new players score. Each swap costs exactly the forfeited bonus, so any swap it
proposes gains more than 250 over keeping the squad. Players who left the market can
go but never come back. How many subs a user has used comes from their Scorito sync or
what they told the week page; without either, none are assumed used, and the advice
says so.
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from engine.transfer import transfer_options
from topscout.coach import teams
from topscout.core import models as m

TIME_LIMIT_S = 20.0  # the best plan
# The next-best ones: on 2026-10-06 the third took 25 s to prove (the best 5 s).
OPTION_TIME_LIMIT_S = 45.0
OPTIONS = 3


def advise(session: Session, team: m.Team, rnd: m.Round, run: m.ProjectionRun) -> dict | None:
    """The best swap plan for this team, or None while the squad can still change freely
    (the free rounds, and the locking round until its deadline)."""
    rules = teams.ruleset_for(session, rnd.season_id)
    half = rules.half_for(rnd.number)
    if not half.golden_subs_open(rnd.number):
        return None
    roster = teams.current_roster(session, team.id)
    if roster is None:
        return None
    horizon = [
        r for r in run.params.get("target_rounds") or [] if rnd.number <= r <= half.last_round
    ]
    if not horizon:
        return None
    used = teams.golden_subs_used(session, team, roster, rnd.number)
    left = max(0, half.golden_subs.count - (used or 0))
    base = {
        "subs_left": left,
        "subs_used_known": used is not None,
        "horizon": [horizon[0], horizon[-1]],
    }
    if left == 0:
        return {**base, "swaps": [], "gain_points": 0.0, "status": "no_subs_left"}

    squad = teams.roster_players(session, roster.id)
    pool, gone = teams.squad_pool(session, run, horizon, squad)
    plans = transfer_options(
        pool, rules, squad, horizon, n=OPTIONS,
        t_max=left, unused_bonus=half.golden_subs.unused_bonus, budget=half.budget,
        unbuyable=gone, swap_rounds=[horizon[0]], time_limit=TIME_LIMIT_S,
        next_time_limit=OPTION_TIME_LIMIT_S,
    )  # fmt: skip
    options = [
        {
            "status": plan.info.status,
            "gain_points": round(plan.gain_points, 1),
            "swaps": [{"round": s.round, "out": s.out, "in": s.inn} for s in plan.swaps],
        }
        for plan in plans
    ]
    # The best plan stays at the top level (what earlier recommendations stored); the
    # options repeat it first, then the next-best plans that still beat keeping.
    return {
        **base,
        **options[0],
        "bonus": half.golden_subs.unused_bonus,
        "options": options if options[0]["swaps"] else [],
    }
