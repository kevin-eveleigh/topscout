"""Solver results. Values are exact integers in objective units (centi-points x scale)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field


@dataclass(frozen=True)
class RoundLineup:
    round: int
    starters: tuple[int, ...]
    bench: tuple[int, ...]
    tribune: tuple[int, ...]
    captain: int
    units: int


@dataclass(frozen=True)
class SolveInfo:
    """What the solver reported. `status` is 'optimal', 'time_limit' or 'infeasible'."""

    status: str
    runtime_s: float
    mip_gap: float | None = None
    dual_bound_units: float | None = None
    nodes: int | None = None
    warm_start: bool = False

    @property
    def is_exact(self) -> bool:
        return self.status == "optimal"


@dataclass(frozen=True)
class Solution:
    squad: tuple[int, ...]
    lineups: tuple[RoundLineup, ...]
    units: int
    scale: int
    ruleset_version: int
    ruleset_hash: str
    info: SolveInfo = field(compare=False)

    @property
    def points(self) -> float:
        return self.units / (100 * self.scale)

    def canonical(self) -> dict:
        """Everything that must be identical across repeated solves (no timings)."""
        return {
            "squad": list(self.squad),
            "lineups": [asdict(lu) for lu in self.lineups],
            "units": self.units,
            "scale": self.scale,
            "ruleset_version": self.ruleset_version,
            "ruleset_hash": self.ruleset_hash,
            "status": self.info.status,
        }

    def canonical_json(self) -> str:
        return json.dumps(self.canonical(), sort_keys=True, separators=(",", ":"))


def to_points(units: float, scale: int) -> float:
    return units / (100 * scale)
