"""A thin, deterministic wrapper around highspy.

Options are pinned: one thread, a fixed seed, `mip_rel_gap = 0`. Main objectives are
exact integers, so an absolute gap of 0.5 units proves main-objective optimality
while leaving room for the fractional tie-break term (kept under `TIE_BREAK_MAX`).
"""

from __future__ import annotations

import time
from dataclasses import dataclass

import highspy
import numpy as np

SEED = 20260922
ABS_GAP = 0.5
TIE_BREAK_MAX = 0.25


@dataclass(frozen=True)
class RawResult:
    status: str
    values: np.ndarray | None
    objective: float | None
    dual_bound: float | None
    gap: float | None
    runtime_s: float
    nodes: int | None


_STATUS = {
    highspy.HighsModelStatus.kOptimal: "optimal",
    highspy.HighsModelStatus.kTimeLimit: "time_limit",
    highspy.HighsModelStatus.kInfeasible: "infeasible",
    highspy.HighsModelStatus.kUnboundedOrInfeasible: "infeasible",
}


class Mip:
    """Collects variables and rows, then hands them to HiGHS in one call (fast, vectorized)."""

    def __init__(self) -> None:
        self.h = highspy.Highs()
        for name, value in (
            ("output_flag", False),
            ("threads", 1),
            ("random_seed", SEED),
            ("mip_rel_gap", 0.0),
            ("mip_abs_gap", ABS_GAP),
        ):
            self.h.setOptionValue(name, value)
        self.n = 0
        self._lb: list[np.ndarray] = []
        self._ub: list[np.ndarray] = []
        self._cost: list[np.ndarray] = []
        self._int: list[np.ndarray] = []
        self._row_lo: list[np.ndarray] = []
        self._row_hi: list[np.ndarray] = []
        self._row_len: list[np.ndarray] = []
        self._row_idx: list[np.ndarray] = []
        self._row_val: list[np.ndarray] = []
        self._built = False

    # --- building ------------------------------------------------------------

    def add_vars(self, count: int, *, cost=0.0, lb=0.0, ub=1.0, integer=True) -> np.ndarray:
        idx = np.arange(self.n, self.n + count, dtype=np.int32)
        self.n += count
        self._lb.append(np.broadcast_to(np.asarray(lb, dtype=np.float64), (count,)).copy())
        self._ub.append(np.broadcast_to(np.asarray(ub, dtype=np.float64), (count,)).copy())
        self._cost.append(np.broadcast_to(np.asarray(cost, dtype=np.float64), (count,)).copy())
        self._int.append(np.full(count, 1 if integer else 0, dtype=np.uint8))
        return idx

    def add_rows(self, idx: np.ndarray, val: np.ndarray, lo, hi) -> None:
        """Add len(idx) rows; row i has columns idx[i] (1-D or 2-D) with coefficients val[i]."""
        idx = np.atleast_2d(np.asarray(idx, dtype=np.int32))
        val = np.broadcast_to(np.asarray(val, dtype=np.float64), idx.shape)
        rows = idx.shape[0]
        self._row_idx.append(idx.ravel())
        self._row_val.append(np.ascontiguousarray(val).ravel())
        self._row_len.append(np.full(rows, idx.shape[1], dtype=np.int32))
        self._row_lo.append(np.broadcast_to(np.asarray(lo, dtype=np.float64), (rows,)).copy())
        self._row_hi.append(np.broadcast_to(np.asarray(hi, dtype=np.float64), (rows,)).copy())
        if self._built:
            self._flush_rows()

    def add_row(self, idx, val, lo=-np.inf, hi=np.inf) -> None:
        idx = np.asarray(idx, dtype=np.int32)
        self.add_rows(idx[None, :], np.asarray(val, dtype=np.float64)[None, :], lo, hi)

    def build(self) -> None:
        h = self.h
        h.addVars(self.n, np.concatenate(self._lb), np.concatenate(self._ub))
        cols = np.arange(self.n, dtype=np.int32)
        h.changeColsCost(self.n, cols, np.concatenate(self._cost))
        integrality = np.concatenate(self._int)
        h.changeColsIntegrality(self.n, cols, integrality)
        h.changeObjectiveSense(highspy.ObjSense.kMaximize)
        self._flush_rows()
        self._built = True

    def _flush_rows(self) -> None:
        if not self._row_len:
            return
        lengths = np.concatenate(self._row_len)
        starts = np.zeros(len(lengths), dtype=np.int32)
        np.cumsum(lengths[:-1], out=starts[1:])
        idx = np.concatenate(self._row_idx)
        self.h.addRows(
            len(lengths),
            np.concatenate(self._row_lo),
            np.concatenate(self._row_hi),
            len(idx),
            starts,
            idx,
            np.concatenate(self._row_val),
        )
        for buf in (self._row_len, self._row_idx, self._row_val, self._row_lo, self._row_hi):
            buf.clear()

    # --- solving -------------------------------------------------------------

    def set_bounds(self, idx, lb, ub) -> None:
        idx = np.atleast_1d(np.asarray(idx, dtype=np.int32))
        n = len(idx)
        lbs = np.broadcast_to(np.asarray(lb, dtype=np.float64), (n,)).copy()
        ubs = np.broadcast_to(np.asarray(ub, dtype=np.float64), (n,)).copy()
        self.h.changeColsBounds(n, idx, lbs, ubs)

    def solve(
        self, *, time_limit: float | None = None, start: np.ndarray | None = None
    ) -> RawResult:
        h = self.h
        # A previous run's solution would otherwise seed this one, so an answer would
        # depend on which questions came before it (D9: same question, same answer).
        h.clearSolver()
        h.setOptionValue("time_limit", float(time_limit) if time_limit else np.inf)
        h.setOptionValue("solve_relaxation", False)
        if start is not None:
            h.setSolution(self.n, np.arange(self.n, dtype=np.int32), start.astype(np.float64))
        t0 = time.perf_counter()
        h.run()
        runtime = time.perf_counter() - t0
        status = _STATUS.get(h.getModelStatus(), h.modelStatusToString(h.getModelStatus()))
        info = h.getInfo()
        has_solution = info.primal_solution_status == 2  # kSolutionStatusFeasible
        values = np.asarray(h.getSolution().col_value) if has_solution else None
        return RawResult(
            status=status,
            values=values,
            objective=info.objective_function_value if has_solution else None,
            dual_bound=info.mip_dual_bound if status != "infeasible" else None,
            gap=info.mip_gap if has_solution else None,
            runtime_s=runtime,
            nodes=int(info.mip_node_count),
        )

    def lp_bound(self, *, time_limit: float | None = None) -> float | None:
        """Objective of the LP relaxation: an upper bound on the MIP optimum."""
        h = self.h
        h.clearSolver()
        h.setOptionValue("time_limit", float(time_limit) if time_limit else np.inf)
        h.setOptionValue("solve_relaxation", True)
        try:
            h.run()
            if h.getModelStatus() != highspy.HighsModelStatus.kOptimal:
                return None
            return float(h.getInfo().objective_function_value)
        finally:
            h.setOptionValue("solve_relaxation", False)
