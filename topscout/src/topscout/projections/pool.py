"""The hand-off to the engine: a projection run's xp as an engine `Pool`.

The pool is the market listed at a moment (default: the run's cutoff) with the run's xp
per round; a listed player the run has no row for projects 0. xp is the only number the
solver reads (no separate captain xp).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from engine.pool import Pool
from topscout.core import models as m
from topscout.projections.backtest import market_at


def engine_pool(
    session: Session,
    run: m.ProjectionRun,
    rounds: Iterable[int] | None = None,
    *,
    at: datetime | None = None,
) -> Pool:
    wanted = sorted(set(rounds or run.params.get("target_rounds") or []))
    if not wanted:
        raise ValueError(f"projection run {run.id} names no rounds")
    players = market_at(session, run.season_id, at or run.as_of)
    return Pool.build(players, wanted, run_xp(session, run, wanted))


def run_xp(
    session: Session, run: m.ProjectionRun, rounds: Iterable[int]
) -> dict[tuple[int, int], Decimal]:
    """The run's xp by (player, round number) over `rounds`: only the rows it has."""
    R, P = m.Round, m.PlayerRoundProjection
    number = dict(
        session.execute(
            select(R.id, R.number).where(R.season_id == run.season_id, R.number.in_(list(rounds)))
        ).all()
    )
    return {
        (pid, number[rid]): value
        for pid, rid, value in session.execute(
            select(P.player_id, P.round_id, P.xp).where(
                P.projection_run_id == run.id, P.round_id.in_(list(number))
            )
        )
    }
