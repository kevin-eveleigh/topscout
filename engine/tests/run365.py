"""Load the exported run-365 fixtures (test and spike helper; file I/O stays out of the engine)."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from engine.pool import Player, Pool

FIXTURES = Path(__file__).parent / "fixtures" / "run365"
HORIZON = tuple(range(5, 18))


def _rows(name: str) -> list[dict[str, str]]:
    with (FIXTURES / name).open(newline="") as fh:
        return list(csv.DictReader(fh))


@cache
def xp_points() -> dict[tuple[int, int], str]:
    return {(int(r["player_id"]), int(r["round"])): r["xp"] for r in _rows("xp.csv")}


@cache
def pool(snapshot: str = "0831") -> Pool:
    """The run-365 market as of a snapshot ('0831' old sample run, '0904' the lock)."""
    players = [
        Player(
            id=int(r["player_id"]),
            position=r["position"],
            club=int(r["club_id"]),
            price=int(r["price"]),
            name=r["name"],
        )
        for r in _rows(f"players_{snapshot}.csv")
    ]
    return Pool.build(players, HORIZON, xp_points())


@dataclass(frozen=True)
class OldSquad:
    sample_run_id: int
    squad_id: int
    old_score: float
    budget_used: int
    players: tuple[int, ...]


@cache
def old_squads() -> tuple[OldSquad, ...]:
    return tuple(
        OldSquad(
            sample_run_id=int(r["sample_run_id"]),
            squad_id=int(r["squad_id"]),
            old_score=float(r["old_score"]),
            budget_used=int(r["budget_used"]),
            players=tuple(int(p) for p in r["player_ids"].split()),
        )
        for r in _rows("old_squads.csv")
    )


@cache
def old_sample_runs() -> dict[int, dict[str, tuple[int, ...]]]:
    return {
        int(r["sample_run_id"]): {
            "locked": tuple(int(p) for p in r["locked"].split()),
            "excluded": tuple(int(p) for p in r["excluded"].split()),
        }
        for r in _rows("old_sample_runs.csv")
    }


@cache
def actual_points() -> dict[tuple[int, int], int]:
    return {
        (int(r["player_id"]), int(r["round"])): int(r["points"]) for r in _rows("actual_points.csv")
    }
