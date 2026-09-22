"""Slice-1 spike measurements on the real run-365 horizon.

    uv run python scripts/spike_measure.py            # everything -> docs/spike-measurements.json
    uv run python scripts/spike_measure.py one NAME   # one measurement (used internally)

Each measurement runs in its own process, so its peak RSS is its own.
"""

from __future__ import annotations

import json
import resource
import statistics
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "engine" / "tests"))

from engine.decisions import decision_cost, replacement_patch  # noqa: E402
from engine.draft import DraftModel, DraftProblem, alternatives, core_players  # noqa: E402
from engine.lineup import lineup  # noqa: E402
from engine.pool import Pool  # noqa: E402
from engine.ruleset import load_ruleset  # noqa: E402
from engine.scoring import best_lineup, squad_value  # noqa: E402
from engine.transfer import transfer  # noqa: E402

import run365  # noqa: E402

RULES = load_ruleset("2026-27")
BUDGET = 48_000_000
PEPI = 580
PTS = 100 * RULES.scale  # units per point


def pts(units: float) -> float:
    return round(units / PTS, 2)


def problem(snapshot: str, **kw) -> DraftProblem:
    return DraftProblem(run365.pool(snapshot).restrict(run365.HORIZON), RULES, BUDGET, **kw)


def timed(fn):
    t0 = time.perf_counter()
    out = fn()
    return out, round(time.perf_counter() - t0, 3)


# --- measurements -------------------------------------------------------------


def m_lineup() -> dict:
    pool = run365.pool("0831")
    squad = run365.old_squads()[0].players
    times = [timed(lambda: lineup(pool, RULES, squad, 11))[1] for _ in range(20)]
    return {"median_s": statistics.median(times), "max_s": max(times)}


def m_round_draft() -> dict:
    out = {}
    for r in (5, 11):
        model, build = timed(lambda r=r: DraftModel(problem_round(r)))
        sol = model.solve()
        out[f"round_{r}"] = {
            "build_s": build, "solve_s": round(sol.info.runtime_s, 3), "points": pts(sol.units),
            "status": sol.info.status, "nodes": sol.info.nodes,
        }  # fmt: skip
    return out


def problem_round(r: int) -> DraftProblem:
    return DraftProblem(run365.pool("0831").restrict([r]), RULES, BUDGET)


def m_phase_cold(snapshot: str) -> dict:
    runs = []
    for _ in range(3):
        model, build = timed(lambda: DraftModel(problem(snapshot)))
        sol = model.solve()
        runs.append(
            {"build_s": build, "solve_s": round(sol.info.runtime_s, 3), "nodes": sol.info.nodes}
        )
    return {
        "points": pts(sol.units), "status": sol.info.status, "gap": sol.info.mip_gap,
        "squad": list(sol.squad), "runs": runs,
        "cols": model.mip.n, "rows": model.mip.h.getNumRow(),
    }  # fmt: skip


def m_decisions() -> dict:
    """Every squad player's exclusion: bounds, warm/cold re-solves, and the first-screen flow."""
    model, build = timed(lambda: DraftModel(problem("0831")))
    base, base_s = timed(lambda: model.solve())
    rows = []
    for pid in base.squad:
        _, patch_s = timed(lambda pid=pid: replacement_patch(model, base.squad, pid, "exclude"))
        lp, lp_s = timed(lambda pid=pid: model.lp_bound(fixed={pid: 0}))
        warm = decision_cost(model, base, pid, "exclude", warm=True, bounds=False)
        cold = decision_cost(model, base, pid, "exclude", warm=False, bounds=False)
        assert warm.cost_units == cold.cost_units
        patch = replacement_patch(model, base.squad, pid, "exclude")
        rows.append({
            "player": pid, "name": model.problem.pool.player(pid).name,
            "price": model.problem.pool.player(pid).price,
            "exact_pts": pts(warm.cost_units),
            "exact_pct": round(100 * warm.cost_units / base.units, 3),
            "lp_pts": pts(base.units - lp) if lp else None,
            "patch_pts": pts(base.units - patch[0]) if patch else None,
            "warm_s": round(warm.runtime_s, 3), "cold_s": round(cold.runtime_s, 3),
            "lp_s": lp_s, "patch_s": patch_s,
        })  # fmt: skip
    # First screen as a session would run it: rank by LP bound, exact for the top 6.
    by_lp = sorted(rows, key=lambda r: -(r["lp_pts"] or 0))
    top6_lp = [r["player"] for r in by_lp[:6]]
    top6_exact = [r["player"] for r in sorted(rows, key=lambda r: -r["exact_pts"])[:6]]
    first_screen = (
        build + base_s + sum(r["lp_s"] + r["patch_s"] for r in rows)
        + sum(r["warm_s"] for r in rows if r["player"] in top6_lp)
    )  # fmt: skip
    return {
        "build_s": build, "baseline_s": base_s, "baseline_points": pts(base.units),
        "rows": rows, "top6_by_lp": top6_lp, "top6_by_exact": top6_exact,
        "first_screen_s": round(first_screen, 2),
    }  # fmt: skip


def m_fresh_exclude() -> dict:
    """Cold decision solve on a brand-new model (no reuse, no start)."""
    model, build = timed(lambda: DraftModel(problem("0831", excludes=frozenset({PEPI}))))
    sol = model.solve()
    return {"build_s": build, "solve_s": round(sol.info.runtime_s, 3), "points": pts(sol.units)}


def m_plateau(over: str) -> dict:
    found, total = timed(lambda: alternatives(problem("0831"), 20, min_diff=3, over=over))
    best = found[0].units
    players = Counter(p for s in found for p in s.squad)
    return {
        "count": len(found), "total_s": total,
        "points": [pts(s.units) for s in found],
        "spread_pct": round(100 * (best - found[-1].units) / best, 3),
        "distinct_players": len(players),
        "in_every_squad": sorted(p for p, n in players.items() if n == len(found)),
        "core_size_first": len(core_players(found[0])),
        "solve_s": [round(s.info.runtime_s, 2) for s in found],
    }  # fmt: skip


def m_transfer() -> dict:
    from test_run365_golden import departed, market_with_departed

    start = DraftModel(problem("0831")).solve()
    plan, total = timed(lambda: transfer(
        market_with_departed(start.squad), RULES, start.squad, run365.HORIZON,
        t_max=2, unused_bonus=250, budget=BUDGET, unbuyable=departed(start.squad),
    ))  # fmt: skip
    lock_squad = DraftModel(problem("0904")).solve().squad
    later = list(range(8, 18))
    plan2, total2 = timed(lambda: transfer(
        run365.pool("0904"), RULES, lock_squad, later, t_max=2, unused_bonus=250, budget=BUDGET
    ))  # fmt: skip
    return {
        "ueda_case": {"swaps": [s.__dict__ for s in plan.swaps], "gain_pts": plan.gain_points,
                      "solve_s": round(plan.info.runtime_s, 3), "total_s": total},
        "lock_squad_rounds_8_17": {"swaps": [s.__dict__ for s in plan2.swaps],
                                   "gain_pts": plan2.gain_points,
                                   "solve_s": round(plan2.info.runtime_s, 3), "total_s": total2},
    }  # fmt: skip


def m_comparison() -> dict:
    """Old optimizer vs v3 under one objective, and Pepi's cost by every estimator."""
    pool = run365.pool("0831")
    olds = [o for o in run365.old_squads() if o.sample_run_id == 1]
    rescored = sorted(
        ((squad_value(pool, RULES, o.players)[0], o) for o in olds), key=lambda t: -t[0]
    )
    v3 = DraftModel(problem("0831")).solve()
    best_old_units, best_old = rescored[0]
    without = [(u, o) for u, o in rescored if PEPI not in o.players]
    within = sum(1 for u, _ in rescored if u >= 0.975 * best_old_units)
    return {
        "v3_points": pts(v3.units),
        "old_best_old_objective": max(o.old_score for o in olds),
        "old_best_rescored_points": pts(best_old_units),
        "old_best_rescored_squad_id": best_old.squad_id,
        "v3_gain_over_old_pct": round(100 * (v3.units - best_old_units) / best_old_units, 3),
        "v3_vs_old_best_shared_players": len(set(v3.squad) & set(best_old.players)),
        "old_squads": len(olds),
        "old_within_2_5pct_of_old_best": within,
        "old_spread_pct_rescored": round(
            100 * (best_old_units - rescored[-1][0]) / best_old_units, 3
        ),
        "old_without_pepi": len(without),
        "pepi_in_sample_cost_pts": pts(best_old_units - without[0][0]) if without else None,
        "pepi_in_sample_cost_pct": round(100 * (best_old_units - without[0][0]) / best_old_units, 3)
        if without else None,
    }  # fmt: skip


def m_realized() -> dict:
    """Squads scored on ACTUAL points for the played rounds, lineups picked on projections."""
    actual = run365.actual_points()
    played = tuple(sorted({r for _, r in actual}))  # every round with official points so far
    pool = run365.pool("0831")
    lock_pool = run365.pool("0904")

    def realized(p: Pool, squad) -> dict:
        per_round = {}
        for r in played:
            lu = best_lineup(p, RULES, squad, r)
            m = RULES.captain_factor_for(r)
            got = (
                sum(actual.get((q, r), 0) for q in lu.starters)
                + 0.5 * sum(actual.get((q, r), 0) for q in lu.bench)
                + (m - 1) * actual.get((lu.captain, r), 0)
            )
            per_round[r] = got
        return {"total": sum(per_round.values()), "per_round": per_round}

    olds = [o for o in run365.old_squads() if o.sample_run_id == 1]
    old_best = max(olds, key=lambda o: squad_value(pool, RULES, o.players)[0])
    old_top10 = sorted(olds, key=lambda o: -squad_value(pool, RULES, o.players)[0])[:10]
    v3_0831 = DraftModel(problem("0831")).solve().squad
    v3_0904 = DraftModel(problem("0904")).solve().squad
    return {
        "rounds": list(played),
        "v3_0831": realized(pool, v3_0831),
        "v3_0904_lock": realized(lock_pool, v3_0904),
        "old_best": realized(pool, old_best.players),
        "old_top10_mean": statistics.mean(realized(pool, o.players)["total"] for o in old_top10),
        "old_top10_range": [
            min(realized(pool, o.players)["total"] for o in old_top10),
            max(realized(pool, o.players)["total"] for o in old_top10),
        ],
    }


MEASUREMENTS = {
    "lineup": m_lineup,
    "round_draft": m_round_draft,
    "phase_cold_0831": lambda: m_phase_cold("0831"),
    "phase_cold_0904": lambda: m_phase_cold("0904"),
    "decisions": m_decisions,
    "fresh_exclude": m_fresh_exclude,
    "plateau_squad": lambda: m_plateau("squad"),
    "plateau_core": lambda: m_plateau("core"),
    "transfer": m_transfer,
    "comparison": m_comparison,
    "realized": m_realized,
}


def one(name: str) -> None:
    out, total = timed(MEASUREMENTS[name])
    out["_wall_s"] = total
    out["_peak_rss_mb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20, 1)
    print(json.dumps(out))


def main() -> None:
    results = {}
    for name in MEASUREMENTS:
        proc = subprocess.run(
            [sys.executable, __file__, "one", name], capture_output=True, text=True, check=True
        )
        results[name] = json.loads(proc.stdout.strip().splitlines()[-1])
        print(
            f"{name}: {results[name]['_wall_s']} s, {results[name]['_peak_rss_mb']} MB", flush=True
        )
    import platform

    import highspy

    results["_env"] = {
        "machine": platform.platform(), "python": platform.python_version(),
        "highs": highspy.Highs().version(), "cpu": platform.processor(),
    }  # fmt: skip
    out = ROOT / "docs" / "spike-measurements.json"
    out.write_text(json.dumps(results, indent=1) + "\n")
    print(f"wrote {out}")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "one":
        one(sys.argv[2])
    else:
        main()
