"""Building and storing projection runs. A run is immutable once completed: it records
its cutoff (`as_of`), the model and variant, the parameters and what it read; a reparse
marks it stale (D4) rather than editing it."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import insert
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.projections import model
from topscout.projections.asof import FoldInputs, build_inputs

CENT = Decimal("0.01")
MILLI = Decimal("0.0001")


def _d(value: float, q: Decimal = CENT) -> Decimal:
    return Decimal(repr(value)).quantize(q)


def store(
    session: Session,
    inputs: FoldInputs,
    projections: list[model.Projection],
    params: model.Params,
    *,
    purpose: str,
    extra: dict | None = None,
) -> m.ProjectionRun:
    run = m.ProjectionRun(
        season_id=inputs.season_id,
        purpose=purpose,
        model=model.MODEL,
        as_of=inputs.as_of,
        params={
            "model": model.MODEL,
            "variant": params.variant,
            "params": params.as_dict(),
            "target_rounds": list(inputs.target_rounds),
            "inputs": inputs.summary(),
            **(extra or {}),
        },
        provenance="topscout",
    )
    session.add(run)
    session.flush()
    rounds = {
        r.number: r.id
        for r in session.query(m.Round).filter(
            m.Round.season_id == inputs.season_id, m.Round.number.in_(inputs.target_rounds)
        )
    }
    rows = [
        {
            "projection_run_id": run.id,
            "player_id": p.player_id,
            "round_id": rounds[p.round_number],
            "xp": _d(p.xp),
            "p_start": _d(p.p_start, MILLI),
            "p_play": _d(p.p_play, MILLI),
            "band": _d(p.band),
            "expected_minutes": _d(p.expected_minutes),
            "components": p.components,
        }
        for p in projections
    ]
    for i in range(0, len(rows), 5000):
        session.execute(insert(m.PlayerRoundProjection), rows[i : i + 5000])
    run.completed_at = datetime.now(UTC)
    session.flush()
    return run


def build(
    session: Session,
    season: m.Season,
    as_of: datetime,
    target_rounds: tuple[int, ...],
    params: model.Params | None = None,
    *,
    purpose: str = "draft",
    extra: dict | None = None,
) -> m.ProjectionRun:
    """Build and store one run as of `as_of` for `target_rounds`."""
    params = params or model.Params()
    inputs = build_inputs(session, season, as_of, target_rounds)
    return store(
        session, inputs, model.project(inputs, params), params, purpose=purpose, extra=extra
    )
