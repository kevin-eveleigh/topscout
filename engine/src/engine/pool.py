"""The engine's input boundary: a point-in-time player pool with per-round xp.

xp is quantized to integer hundredths of a point ("centi-points") here, once. Every
objective the engine builds is then an exact integer, so ties, costs and determinism
never depend on floating-point noise. Players are held in ascending id order, which
makes model construction independent of the caller's input order.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import ROUND_HALF_EVEN, Decimal

import numpy as np

from engine.ruleset import POSITIONS

CENTI = Decimal("0.01")


def quantize(points: float | str | Decimal) -> int:
    """Points -> integer centi-points, rounding half to even. Strings are exact."""
    value = points if isinstance(points, Decimal) else Decimal(str(points))
    return int((value.quantize(CENTI, rounding=ROUND_HALF_EVEN) * 100).to_integral_value())


@dataclass(frozen=True, order=True)
class Player:
    id: int
    position: str
    club: int
    price: int
    name: str = field(default="", compare=False)

    def __post_init__(self) -> None:
        if self.position not in POSITIONS:
            raise ValueError(f"player {self.id}: unknown position {self.position!r}")
        if self.price < 0:
            raise ValueError(f"player {self.id}: negative price")


@dataclass(frozen=True, eq=False)
class Pool:
    """Players (ascending id), the rounds they are projected for, and xp[p, r] in centi-points."""

    players: tuple[Player, ...]
    rounds: tuple[int, ...]
    xp: np.ndarray

    def __post_init__(self) -> None:
        ids = [p.id for p in self.players]
        if ids != sorted(set(ids)):
            raise ValueError("pool players must have unique ids in ascending order")
        if list(self.rounds) != sorted(set(self.rounds)):
            raise ValueError("pool rounds must be unique and ascending")
        if self.xp.shape != (len(self.players), len(self.rounds)):
            raise ValueError(f"xp shape {self.xp.shape} does not match the pool")
        if self.xp.dtype != np.int64:
            raise ValueError("xp must be int64 centi-points; build pools with Pool.build")
        self.xp.setflags(write=False)
        object.__setattr__(self, "_index", {pid: i for i, pid in enumerate(ids)})
        object.__setattr__(self, "_round_index", {r: j for j, r in enumerate(self.rounds)})

    @classmethod
    def build(
        cls,
        players: Iterable[Player],
        rounds: Iterable[int],
        xp_points: Mapping[tuple[int, int], float | str | Decimal],
    ) -> Pool:
        """Canonicalize order and quantize. Missing (player, round) xp counts as 0."""
        ordered = tuple(sorted(players))
        rs = tuple(sorted(set(rounds)))
        xp = np.zeros((len(ordered), len(rs)), dtype=np.int64)
        for i, p in enumerate(ordered):
            for j, r in enumerate(rs):
                value = xp_points.get((p.id, r))
                if value is not None:
                    xp[i, j] = quantize(value)
        return cls(ordered, rs, xp)

    def index(self, player_id: int) -> int:
        return self._index[player_id]  # type: ignore[attr-defined]

    def round_index(self, round_no: int) -> int:
        return self._round_index[round_no]  # type: ignore[attr-defined]

    def player(self, player_id: int) -> Player:
        return self.players[self.index(player_id)]

    def __contains__(self, player_id: object) -> bool:
        return player_id in self._index  # type: ignore[attr-defined]

    def xp_of(self, player_id: int, round_no: int) -> int:
        return int(self.xp[self.index(player_id), self.round_index(round_no)])

    def restrict(self, rounds: Iterable[int]) -> Pool:
        """The same players over a subset of rounds."""
        rs = tuple(sorted(set(rounds)))
        cols = [self.round_index(r) for r in rs]
        return Pool(self.players, rs, np.ascontiguousarray(self.xp[:, cols]))

    def subset(self, player_ids: Iterable[int]) -> Pool:
        """Only these players, same rounds."""
        rows = sorted(self.index(pid) for pid in set(player_ids))
        return Pool(
            tuple(self.players[i] for i in rows), self.rounds, np.ascontiguousarray(self.xp[rows])
        )

    def positions(self) -> np.ndarray:
        return np.array([p.position for p in self.players])

    def prices(self) -> np.ndarray:
        return np.array([p.price for p in self.players], dtype=np.int64)

    def clubs(self) -> np.ndarray:
        return np.array([p.club for p in self.players], dtype=np.int64)
