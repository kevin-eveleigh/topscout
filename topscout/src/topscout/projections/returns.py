"""A user's own guess at an injured player's return, for one calculation only (the
golden-sub calculator, docs/web.md): "back in round R" means out before R and fit from
it. Never stored, never shared, never read by the advice.

Fit is the model's own number for those matches, from the run's stored explanation
(`explanation.Basis.fit`): his chances before lineups and availability, his points per
start and per sub appearance in each match, and the lineup nudge. It is what
`model._availability` yields when a source gives a return date on or before that
round's matches: from that date he counts as fit.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Protocol

from topscout.projections.explanation import Explanation
from topscout.projections.model import Params


class Row(Protocol):
    round_number: int
    xp: Any
    components: dict[str, Any] | None


def fit_xp(rows: Iterable[Row], params: Params | None = None) -> dict[int, float]:
    """One player's xp per round of the run as if he were fit. Empty when the run kept no
    usage for him (his first target round is missing)."""
    params = params or Params()
    by_round = {r.round_number: Explanation.of(r.components) for r in rows}
    if not by_round:
        return {}
    basis = by_round[min(by_round)].basis
    if basis is None or basis.per_sub is None:
        return {}
    return {
        rnd: sum((basis.fit(match, params) for match in explanation.matches), 0.0)
        for rnd, explanation in by_round.items()
    }


def with_return(
    rows: Iterable[Row], back: int | None, params: Params | None = None
) -> dict[int, float]:
    """xp per round when he is out before round `back` and fit from it; None: out to the
    end of the run. A player the run kept no usage for keeps the run's xp."""
    rows = list(rows)
    fit = fit_xp(rows, params)
    if not fit:
        return {r.round_number: float(r.xp) for r in rows}
    return {
        r.round_number: fit[r.round_number] if back is not None and r.round_number >= back else 0.0
        for r in rows
    }


def params_of(run_params: Mapping[str, Any]) -> Params:
    """The lineup nudge the run used (the only Params `fit_xp` reads)."""
    stored = run_params.get("params") or {}
    base = Params()
    return Params(
        predicted_start=stored.get("predicted_start", base.predicted_start),
        predicted_not_start=stored.get("predicted_not_start", base.predicted_not_start),
    )
