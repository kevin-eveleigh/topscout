"""The season ruleset: the single source every model, validator and client derives from.

One YAML file per season ships inside this package. It is versioned *within* the
season, because Scorito amends the budget, lock round and super-captain rounds late.
Build a `Ruleset` with `from_mapping` (pure) or `load_ruleset` (reads the packaged YAML).
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from fractions import Fraction
from importlib import resources
from itertools import product
from typing import Any

import yaml

POSITIONS: tuple[str, ...] = ("GK", "DEF", "MID", "FWD")


class RulesetError(ValueError):
    """The ruleset mapping is malformed or internally inconsistent."""


@dataclass(frozen=True)
class GoldenSubs:
    count: int
    unused_bonus: int


@dataclass(frozen=True)
class Half:
    name: str
    budget: int
    free_rounds: tuple[int, int]
    locked_rounds: tuple[int, int]
    lock_deadline: str | None
    free_rounds_dropped_worst: int | None
    golden_subs: GoldenSubs
    status: str

    @property
    def first_round(self) -> int:
        return self.free_rounds[0]

    @property
    def last_round(self) -> int:
        return self.locked_rounds[1]

    def contains(self, round_no: int) -> bool:
        return self.first_round <= round_no <= self.last_round

    def is_locked(self, round_no: int) -> bool:
        return self.locked_rounds[0] <= round_no <= self.locked_rounds[1]

    def is_locking(self, round_no: int) -> bool:
        """The first locked round: its deadline locks the squad, so until then the whole
        squad can still change."""
        return round_no == self.locked_rounds[0]

    def golden_subs_open(self, round_no: int) -> bool:
        """A golden sub changes a squad that is locked already: none for the locking round."""
        return self.is_locked(round_no) and not self.is_locking(round_no)

    @property
    def locked_horizon(self) -> tuple[int, ...]:
        return tuple(range(self.locked_rounds[0], self.locked_rounds[1] + 1))


@dataclass(frozen=True)
class Ruleset:
    season: str
    version: int
    amended: str
    rounds: int
    squad_size: int
    squad_positions: tuple[tuple[str, int], ...]
    max_per_club: int
    starters: int
    bench: int
    tribune: int
    formation: tuple[tuple[str, int, int], ...]
    auto_subs: bool
    starter_weight: Fraction
    bench_weight: Fraction
    tribune_weight: Fraction
    captain_factor: int
    super_captain_factor: int
    super_captain_rounds: frozenset[int]
    match_of_the_week: tuple[tuple[str, Any], ...]
    halves: tuple[Half, ...]
    content_hash: str

    # --- derived rules -------------------------------------------------------

    @property
    def positions(self) -> dict[str, int]:
        return dict(self.squad_positions)

    @property
    def formation_bounds(self) -> dict[str, tuple[int, int]]:
        return {pos: (lo, hi) for pos, lo, hi in self.formation}

    def captain_factor_for(self, round_no: int) -> int:
        self._check_round(round_no)
        if round_no in self.super_captain_rounds:
            return self.super_captain_factor
        return self.captain_factor

    def half_for(self, round_no: int) -> Half:
        self._check_round(round_no)
        for half in self.halves:
            if half.contains(round_no):
                return half
        raise RulesetError(f"round {round_no} is in no half-season of {self.season}")

    def budget_for(self, round_no: int) -> int:
        return self.half_for(round_no).budget

    @property
    def scale(self) -> int:
        """Smallest integer that makes every role weight whole (2 for a 50% bench)."""
        dens = (
            w.denominator for w in (self.starter_weight, self.bench_weight, self.tribune_weight)
        )
        return math.lcm(*dens)

    def unit_weights(self, round_no: int) -> tuple[int, int, int]:
        """Integer weights per centi-point of xp: (starter, bench, captain extra).

        A captain scores `m_r` times instead of once, so his extra is `(m_r - 1)` times
        a starter's share. Objectives built from these are exact integers.
        """
        s = self.scale
        m = self.captain_factor_for(round_no)
        return (
            int(s * self.starter_weight),
            int(s * self.bench_weight),
            int(s * self.starter_weight * (m - 1)),
        )

    def formations(self) -> tuple[tuple[int, ...], ...]:
        """Every legal starter count per position, in `POSITIONS` order."""
        bounds = self.formation_bounds
        ranges = [range(bounds[p][0], bounds[p][1] + 1) for p in POSITIONS]
        squad = self.positions
        return tuple(
            combo
            for combo in product(*ranges)
            if sum(combo) == self.starters
            and all(c <= squad[p] for p, c in zip(POSITIONS, combo, strict=True))
        )

    def _check_round(self, round_no: int) -> None:
        if not 1 <= round_no <= self.rounds:
            raise RulesetError(f"round {round_no} is outside 1..{self.rounds}")


def _pair(value: Any, name: str) -> tuple[int, int]:
    if not (isinstance(value, list | tuple) and len(value) == 2):
        raise RulesetError(f"{name} must be a [first, last] pair")
    lo, hi = int(value[0]), int(value[1])
    if lo > hi:
        raise RulesetError(f"{name} runs backwards: {value}")
    return lo, hi


def _canonical_hash(data: Mapping[str, Any]) -> str:
    blob = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


def from_mapping(data: Mapping[str, Any]) -> Ruleset:
    """Build and validate a Ruleset from its parsed YAML mapping. Pure."""
    try:
        squad = data["squad"]
        lineup = data["lineup"]
        scoring = data["scoring"]
        positions = tuple((p, int(squad["positions"][p])) for p in POSITIONS)
        formation = tuple((p, *_pair(lineup["formation"][p], f"formation.{p}")) for p in POSITIONS)
        halves = tuple(
            Half(
                name=str(h["name"]),
                budget=int(h["budget"]),
                free_rounds=_pair(h["free_rounds"], "free_rounds"),
                locked_rounds=_pair(h["locked_rounds"], "locked_rounds"),
                lock_deadline=h.get("lock_deadline"),
                free_rounds_dropped_worst=h.get("free_rounds_dropped_worst"),
                golden_subs=GoldenSubs(
                    count=int(h["golden_subs"]["count"]),
                    unused_bonus=int(h["golden_subs"]["unused_bonus"]),
                ),
                status=str(h["status"]),
            )
            for h in data["halves"]
        )
        ruleset = Ruleset(
            season=str(data["season"]),
            version=int(data["version"]),
            amended=str(data["amended"]),
            rounds=int(data["rounds"]),
            squad_size=int(squad["size"]),
            squad_positions=positions,
            max_per_club=int(squad["max_per_club"]),
            starters=int(lineup["starters"]),
            bench=int(lineup["bench"]),
            tribune=int(lineup["tribune"]),
            formation=formation,
            auto_subs=bool(lineup["auto_subs"]),
            starter_weight=Fraction(str(scoring["starter"])),
            bench_weight=Fraction(str(scoring["bench"])),
            tribune_weight=Fraction(str(scoring["tribune"])),
            captain_factor=int(scoring["captain_factor"]),
            super_captain_factor=int(scoring["super_captain_factor"]),
            super_captain_rounds=frozenset(int(r) for r in scoring["super_captain_rounds"]),
            match_of_the_week=tuple(sorted(dict(scoring["match_of_the_week"]).items())),
            halves=halves,
            content_hash=_canonical_hash(data),
        )
    except (KeyError, TypeError) as exc:
        raise RulesetError(f"malformed ruleset: {exc!r}") from exc
    _validate(ruleset)
    return ruleset


def _validate(r: Ruleset) -> None:
    problems: list[str] = []
    if sum(n for _, n in r.squad_positions) != r.squad_size:
        problems.append("squad positions do not add up to the squad size")
    if r.starters + r.bench + r.tribune != r.squad_size:
        problems.append("starters + bench + tribune must equal the squad size")
    if not r.starter_weight >= r.bench_weight >= r.tribune_weight == 0:
        # The exact lineup oracle relies on starter >= bench >= tribune = 0.
        problems.append("role weights must satisfy starter >= bench >= tribune = 0")
    if not r.formations():
        problems.append("no formation satisfies the starter bounds")
    if r.auto_subs:
        problems.append("auto-subs are not modelled; the engine needs p_play for them")
    if any(not 1 <= rd <= r.rounds for rd in r.super_captain_rounds):
        problems.append("a super-captain round is outside the season")
    covered: list[int] = []
    for h in r.halves:
        if h.free_rounds[1] + 1 != h.locked_rounds[0]:
            problems.append(f"half {h.name}: locked rounds must follow the free rounds")
        covered.extend(range(h.first_round, h.last_round + 1))
    if sorted(covered) != list(range(1, r.rounds + 1)):
        problems.append("halves must cover every round exactly once")
    if problems:
        raise RulesetError("; ".join(problems))


def load_ruleset(season: str) -> Ruleset:
    """Load the packaged ruleset for a season, e.g. `load_ruleset("2026-27")`."""
    source = resources.files("engine") / "rulesets" / f"{season}.yaml"
    return from_mapping(yaml.safe_load(source.read_text(encoding="utf-8")))
