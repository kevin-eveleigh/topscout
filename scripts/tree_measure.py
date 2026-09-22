"""Decision-tree prototype measurement on run 365.

    uv run python scripts/tree_measure.py [--snapshot 0904] [--depth 2] [--includes 10]

Builds the tree the way a nightly batch would, then replays the one real wizard session
(2026-08-31) and seeded synthetic sessions against it: how many steps are cache hits,
free hits (inherited), or live solves, and how long the live ones take.
"""

from __future__ import annotations

import argparse
import json
import random
import resource
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine" / "tests"))

from engine.draft import DraftProblem  # noqa: E402
from engine.ruleset import load_ruleset  # noqa: E402
from engine.tree import EXCLUDE, INCLUDE, DecisionTree  # noqa: E402

import run365  # noqa: E402

RULES = load_ruleset("2026-27")
PTS = 100 * RULES.scale
# The real session: step 1 excluded Flamingo and Goes and kept four; step 2 kept Til.
REAL_SESSION = [
    [
        (162, EXCLUDE),
        (215, EXCLUDE),
        (206, INCLUDE),
        (272, INCLUDE),
        (418, INCLUDE),
        (580, INCLUDE),
    ],
    [(169, INCLUDE)],
]


def pct(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, int(q * len(values)))] if values else None


def summary(times):
    if not times:
        return {"n": 0}
    return {
        "n": len(times),
        "sum_s": round(sum(times), 1),
        "median_s": round(statistics.median(times), 2),
        "p90_s": round(pct(times, 0.9), 2),
        "max_s": round(max(times), 2),
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--snapshot", default="0904")
    ap.add_argument("--depth", type=int, default=2)
    ap.add_argument("--includes", type=int, default=10)
    ap.add_argument("--sessions", type=int, default=40)
    ap.add_argument("--time-limit", type=float, default=60.0)
    args = ap.parse_args()

    pool = run365.pool(args.snapshot).restrict(run365.HORIZON)
    tree = DecisionTree(DraftProblem(pool, RULES, 48_000_000), time_limit=args.time_limit)

    t0 = time.perf_counter()
    root = tree.get(frozenset())
    squad = set(root.solution.squad)
    totals = {p.id: int(pool.xp[pool.index(p.id)].sum()) for p in pool.players}
    candidates = sorted((p for p in totals if p not in squad), key=lambda p: -totals[p])
    includes = candidates[: args.includes]

    levels = []
    mark = {"t": time.perf_counter(), "solve": 1, "n": 1}

    def cost_range(nodes):
        costs = [root.solution.units - n.solution.units for n in nodes if n.solution]
        if not costs:
            return None
        return [round(100 * c / root.solution.units, 3) for c in (min(costs), max(costs))]

    def on_level(level, keys):
        nodes = [tree.nodes[k] for k in keys if k in tree.nodes]
        solved = [n for n in nodes if n.source == "solve" and n.solution is not None]
        levels.append({
            "depth": level,
            "keys": len(keys),
            "solved": sum(n.source == "solve" for n in nodes),
            "inherited": sum(n.source == "inherited" for n in nodes),
            "infeasible": sum(n.solution is None for n in nodes),
            "not_exact": sum(n.solution is not None and not n.is_exact for n in nodes),
            "distinct_squads": len({n.solution.squad for n in nodes if n.solution is not None}),
            "wall_s": round(time.perf_counter() - mark["t"], 1),
            "solve_times": summary([n.solve_s for n in solved]),
            "cost_pct_range": cost_range(nodes),
        })  # fmt: skip
        mark["t"] = time.perf_counter()
        print(json.dumps(levels[-1]), flush=True)

    tree.build(args.depth, include_candidates=includes, on_level=on_level)
    build_s = time.perf_counter() - t0

    # --- replay sessions against the cache ---------------------------------
    rng = random.Random(20260923)
    popular = candidates[:20]

    def step_to(key):
        """What the session sees after this decision set: a hit, a free hit, or a live solve."""
        if key in tree.nodes:
            return "hit", tree.nodes[key]
        node = tree.cached(key)
        if node is not None:
            return "free", node
        return "live", tree.get(key)

    def replay(steps):
        outcome, key = [], frozenset()
        for step in steps:
            key = key | frozenset(step)
            kind, node = step_to(key)
            outcome.append((kind, len(key), node.solve_s if kind == "live" else 0.0))
        return outcome

    real = replay(REAL_SESSION)
    # Synthetic users decide from the squad they are shown after each step, so generating
    # a session never touches the cache ahead of its own replay. Sessions run in order
    # and share one cache, as friends would.
    outcomes = []
    for _ in range(args.sessions):
        key, node = frozenset(), tree.nodes[frozenset()]
        for _ in range(rng.randint(3, 6)):
            if node.solution is None:
                break
            decided = {p for p, _ in key}
            if rng.random() < 0.7:
                options = [p for p in node.solution.squad if p not in decided]
                decision = (rng.choice(options), EXCLUDE)
            else:
                options = [p for p in popular if p not in node.solution.squad and p not in decided]
                if not options:
                    continue
                decision = (rng.choice(options), INCLUDE)
            key = key | {decision}
            kind, node = step_to(key)
            outcomes.append((kind, len(key), node.solve_s if kind == "live" else 0.0))
    by_depth = {}
    for kind, depth, _ in outcomes:
        by_depth.setdefault(depth, Counter())[kind] += 1
    live_times = [s for kind, _, s in outcomes if kind == "live"]

    result = {
        "snapshot": args.snapshot,
        "depth": args.depth,
        "include_candidates": includes,
        "root_points": root.solution.units / PTS,
        "root_solve_s": round(root.solve_s, 2),
        "levels": levels,
        "nodes_cached": len(tree.nodes),
        "stats": dict(tree.stats),
        "build_wall_s": round(build_s, 1),
        "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20),
        "real_session": [{"kind": k, "decisions": d, "live_s": round(s, 2)} for k, d, s in real],
        "synthetic": {
            "sessions": args.sessions,
            "steps": len(outcomes),
            "by_kind": dict(Counter(k for k, _, _ in outcomes)),
            "by_depth": {str(d): dict(c) for d, c in sorted(by_depth.items())},
            "live_solve_times": summary(live_times),
        },
    }
    out = ROOT / "docs" / f"tree-measurements-{args.snapshot}.json"
    out.write_text(json.dumps(result, indent=1) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "levels"}, indent=1))


if __name__ == "__main__":
    main()
