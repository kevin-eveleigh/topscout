"""The decision tree: the best squad for every decision set a draft session is likely to reach.

Built in the background once per projection run, so an interactive draft session is
mostly lookups. Three facts keep it small and exact:

- A node is keyed by its decision SET, `frozenset((player_id, INCLUDE | EXCLUDE))`.
  "Exclude Pepi, then Til" and "Til, then Pepi" are one node.
- Free hits: if a cached node's decisions are a subset of D and its squad already
  satisfies D, that squad is optimal for D. D only removes squads, and it kept this one.
  An infeasible subset makes every superset infeasible too.
- Children of a node are "exclude one of its players" and "include one candidate".
  The best child of the root is the true second-best squad (Lawler's generalization
  of Yen's k-shortest paths): any other squad lacks at least one root player.

A decision's cost at a node is `parent.units - child.units`, exact because both are optima.
On exact ties between different squads, which squad a free hit returns can depend on
what is cached; the value never does.
"""

from __future__ import annotations

import time
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from engine.decisions import replacement_patch
from engine.draft import DraftModel, DraftProblem
from engine.solution import Solution

INCLUDE, EXCLUDE = 1, 0
Decision = tuple[int, int]
Key = frozenset[Decision]


@dataclass(frozen=True)
class Node:
    decisions: Key
    solution: Solution | None  # None: no legal squad satisfies the decisions
    source: str  # "solve", "inherited", or "unsolved" (time limit, never cached)
    solve_s: float = 0.0

    @property
    def feasible(self) -> bool:
        return self.solution is not None

    @property
    def is_exact(self) -> bool:
        return self.solution is None or self.solution.info.is_exact


def satisfies(squad: Iterable[int], decisions: Iterable[Decision]) -> bool:
    members = set(squad)
    return all((pid in members) == (keep == INCLUDE) for pid, keep in decisions)


@dataclass
class DecisionTree:
    problem: DraftProblem
    time_limit: float | None = None
    nodes: dict[Key, Node] = field(default_factory=dict)
    stats: Counter = field(default_factory=Counter)

    def __post_init__(self) -> None:
        self.model = DraftModel(self.problem)

    # --- lookups -----------------------------------------------------------

    def cached(self, decisions: Iterable[Decision]) -> Node | None:
        """The node for these decisions if the tree already knows it, without solving."""
        key = frozenset(decisions)
        node = self.nodes.get(key)
        if node is not None:
            return node
        inherited = self._inherit(key)
        if inherited is not None:
            self.nodes[key] = inherited
        return inherited

    def get(self, decisions: Iterable[Decision]) -> Node:
        """The node for these decisions, solving (and caching) on a miss."""
        key = frozenset(decisions)
        node = self.cached(key)
        return node if node is not None else self._solve(key)

    def _inherit(self, key: Key) -> Node | None:
        donors: list[Key] = []
        for other, node in self.nodes.items():
            if not other <= key:
                continue
            if node.solution is None:  # only proven infeasibility is ever cached
                self.stats["inherited_infeasible"] += 1
                return Node(key, None, "inherited")
            if satisfies(node.solution.squad, key):
                donors.append(other)
        if not donors:
            return None
        # The most specific donor, then the smallest key: deterministic for a given cache.
        donor = max(donors, key=lambda k: (len(k), tuple(sorted(k, reverse=True))))
        self.stats["inherited"] += 1
        return Node(key, self.nodes[donor].solution, "inherited")

    def _contradicts_problem(self, key: Key) -> bool:
        return any(
            (keep == EXCLUDE and pid in self.problem.locks)
            or (keep == INCLUDE and pid in self.problem.excludes)
            for pid, keep in key
        )

    def _solve(self, key: Key) -> Node:
        if self._contradicts_problem(key) or len({pid for pid, _ in key}) < len(key):
            # A decision against the problem's own locks, or both ways on one player.
            node = Node(key, None, "solve")
            self.nodes[key] = node
            return node
        fixed = {pid: keep for pid, keep in key}
        sol = self.model.solve(fixed=fixed, start=self._start(key), time_limit=self.time_limit)
        self.stats["solve"] += 1
        if sol is None and self.model.last_status != "infeasible":
            # Time limit without any squad: unknown, so never cached as infeasible.
            self.stats["unsolved"] += 1
            return Node(key, None, "unsolved")
        node = Node(key, sol, "solve", sol.info.runtime_s if sol else 0.0)
        self.nodes[key] = node
        return node

    def _start(self, key: Key) -> tuple[int, ...] | None:
        """A MIP start: patch a cached parent's squad for the one decision it lacks."""
        for decision in sorted(key):
            parent = self.nodes.get(key - {decision})
            if parent is None or parent.solution is None:
                continue
            pid, keep = decision
            rest = key - {decision}
            patch = replacement_patch(
                self.model, parent.solution.squad, pid, "include" if keep else "exclude",
                locks=[p for p, k in rest if k == INCLUDE],
                excludes=[p for p, k in rest if k == EXCLUDE],
            )  # fmt: skip
            if patch is not None:
                return patch[1]
        return None

    # --- building ----------------------------------------------------------

    def children(self, node: Node, include_candidates: Sequence[int] = ()) -> list[Key]:
        """Exclude each squad player; include each candidate not already in the squad."""
        if node.solution is None:
            return []
        decided = {pid for pid, _ in node.decisions}
        squad = set(node.solution.squad)
        kids = [
            node.decisions | {(p, EXCLUDE)} for p in sorted(squad - decided - self.problem.locks)
        ]
        kids += [
            node.decisions | {(p, INCLUDE)}
            for p in include_candidates
            if p not in squad
            and p not in decided
            and p in self.problem.pool
            and p not in self.problem.excludes
        ]
        return kids

    def build(
        self,
        depth: int,
        *,
        include_candidates: Sequence[int] = (),
        budget_s: float | None = None,
        on_level=None,
    ) -> None:
        """Breadth-first to `depth`, best (cheapest) nodes first, within a time budget."""
        t0 = time.perf_counter()
        frontier = [self.get(frozenset())]
        for level in range(1, depth + 1):
            keys: list[Key] = []
            seen: set[Key] = set()
            ranked = sorted(
                (n for n in frontier if n.solution is not None),
                key=lambda n: (-n.solution.units, sorted(n.decisions)),
            )
            for node in ranked:
                for key in self.children(node, include_candidates):
                    if key not in seen:
                        seen.add(key)
                        keys.append(key)
            frontier = []
            for key in keys:
                if budget_s is not None and time.perf_counter() - t0 > budget_s:
                    return
                frontier.append(self.get(key))
            if on_level is not None:
                on_level(level, keys)

    def cost(self, parent: Iterable[Decision], decision: Decision) -> int | None:
        """Exact cost of adding one decision at a cached node (None if not cached)."""
        a = self.cached(parent)
        b = self.cached(frozenset(parent) | {decision})
        if a is None or b is None or a.solution is None or b.solution is None:
            return None
        return a.solution.units - b.solution.units
