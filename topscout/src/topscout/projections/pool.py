"""The hand-off to the engine: the market listed at a moment, and a projection run's xp
per round. `coach.teams.squad_pool` puts them together for a squad (adding the squad's
players who left the market); the backtest builds its folds' pools from `market_at` too.
A listed player the run has no row for projects 0. xp is the only number the solver reads
(no separate captain xp).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from engine.pool import Player
from topscout.core import models as m


def market_at(session: Session, season_id: int, at: datetime) -> list[Player]:
    """The engine's pool as listed at a moment (one listing per player: the latest)."""
    L = m.MarketListing
    latest: dict[int, Player] = {}
    for pid, pos, club, price in session.execute(
        select(L.player_id, L.position, L.club_id, L.price)
        .where(
            L.season_id == season_id,
            L.valid_from <= at,
            (L.valid_to.is_(None)) | (L.valid_to > at),
        )
        .order_by(L.player_id, L.valid_from, L.id)
    ):
        latest[pid] = Player(id=pid, position=pos, club=club, price=price)
    return [latest[p] for p in sorted(latest)]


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
