"""Live projection runs: what the worker builds as new data arrives.

A live run covers the next round (the first whose deadline is still ahead) through the
end of its half-season, the horizon the lineup, transfer and phase-draft solves read. It
is rebuilt when what the model would read has changed (a fingerprint of the as-of
inputs), and once more in the hour before each deadline, so every round has a run built
from the data at its deadline. Runs are never edited; the latest completed one is the
current one.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from engine.ruleset import load_ruleset
from topscout.core import models as m
from topscout.projections import model, runs
from topscout.projections.asof import FoldInputs, build_inputs
from topscout.settings import settings

PRE_DEADLINE = timedelta(hours=1)


def targets(session: Session, now: datetime) -> tuple[m.Season, tuple[int, ...]] | None:
    """The season and rounds a live run projects, or None between seasons."""
    R = m.Round
    nxt = session.execute(
        select(R, m.Season)
        .join(m.Season, m.Season.id == R.season_id)
        .where(R.deadline_at > now)
        .order_by(R.deadline_at)
        .limit(1)
    ).first()
    if nxt is None:
        return None
    rnd, season = nxt
    try:
        last = load_ruleset(season.slug).half_for(rnd.number).last_round
    except (FileNotFoundError, ValueError):
        last = rnd.number
    return season, tuple(range(rnd.number, last + 1))


def fingerprint(inputs: FoldInputs, variant: str) -> str:
    """What the model reads, minus the moment it was read at (odds only for the variant
    that reads them: a fresh quote alone must not rebuild a run)."""
    data = asdict(inputs)
    data.pop("as_of")
    if variant != "odds":
        data.pop("odds")
    blob = json.dumps(data, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(blob.encode()).hexdigest()


def latest(session: Session, season_id: int | None = None) -> m.ProjectionRun | None:
    P = m.ProjectionRun
    stmt = select(P).where(
        P.provenance == "topscout", P.purpose == "draft", P.completed_at.is_not(None)
    )
    if season_id is not None:
        stmt = stmt.where(P.season_id == season_id)
    return session.scalars(stmt.order_by(P.as_of.desc(), P.id.desc()).limit(1)).first()


def refresh(session: Session, now: datetime, *, force: bool = False) -> m.ProjectionRun | None:
    """Build a live run as of `now` when the inputs changed (or `force`); else None."""
    found = targets(session, now)
    if found is None:
        return None
    season, rounds = found
    inputs = build_inputs(session, season, now, rounds)
    params = model.Params(variant=settings().projection_variant)
    digest = fingerprint(inputs, params.variant)
    previous = latest(session, season.id)
    deadline = session.scalar(
        select(m.Round.deadline_at).where(
            m.Round.season_id == season.id, m.Round.number == rounds[0]
        )
    )
    in_final_hour = deadline is not None and deadline - now <= PRE_DEADLINE
    has_final_run = (
        previous is not None
        and deadline is not None
        and previous.as_of >= deadline - PRE_DEADLINE
        and previous.params.get("target_rounds", [None])[0] == rounds[0]
    )
    unchanged = previous is not None and previous.params.get("fingerprint") == digest
    if unchanged and not force and not (in_final_hour and not has_final_run):
        return None
    return runs.store(
        session,
        inputs,
        model.project(inputs, params),
        params,
        purpose="draft",
        extra={"fingerprint": digest},
    )


KEEP_DAYS = 14


def prune(session: Session, now: datetime, *, keep_days: int = KEEP_DAYS) -> int:
    """Delete superseded live runs older than `keep_days` (owner, 2026-09-23). Always kept:
    the latest run, the last run before each round's deadline (what that round was
    decided on), and any run a backtest fold refers to. Returns how many were deleted."""
    P = m.ProjectionRun
    live_runs = session.execute(
        select(P.id, P.season_id, P.as_of)
        .where(P.provenance == "topscout", P.purpose == "draft", P.completed_at.is_not(None))
        .order_by(P.as_of, P.id)
    ).all()
    if not live_runs:
        return 0
    keep = {live_runs[-1].id}
    deadlines = session.execute(
        select(m.Round.season_id, m.Round.deadline_at).where(
            m.Round.deadline_at.is_not(None), m.Round.deadline_at <= now
        )
    ).all()
    for season_id, deadline in deadlines:
        before = [r for r in live_runs if r.season_id == season_id and r.as_of < deadline]
        if before:
            keep.add(before[-1].id)
    keep.update(
        session.scalars(
            select(m.BacktestFold.projection_run_id).where(
                m.BacktestFold.projection_run_id.is_not(None)
            )
        )
    )
    cutoff = now - timedelta(days=keep_days)
    doomed = [r.id for r in live_runs if r.as_of < cutoff and r.id not in keep]
    for i in range(0, len(doomed), 200):
        session.execute(delete(P).where(P.id.in_(doomed[i : i + 200])))
    return len(doomed)
