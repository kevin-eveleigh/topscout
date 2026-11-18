"""Live projection runs: what the worker builds as new data arrives.

A live run covers the next round (the first whose deadline is still ahead) through the
end of its half-season, the horizon the lineup, transfer and phase-draft solves read. It
is rebuilt when what the model would read has changed (a fingerprint of the as-of
inputs, the model's parameters and the date, since availability windows move with
time), and once more in the hour before each deadline, so every round has a run built
from the data at its deadline. Runs are never edited; the latest completed one is the
current one.

Checks are cheap: reading three seasons of history takes a second or two, so each check
first compares a change token (the latest parse, the newest row of each table the model
reads, the target rounds, the date). Only when that moved are the inputs read and
fingerprinted. The token is kept in the worker's memory: a restart costs one full read.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, replace
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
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


def fingerprint(inputs: FoldInputs, params: model.Params) -> str:
    """What the model reads, with the date instead of the moment (odds only for the
    variant that reads them: a fresh quote alone must not rebuild a run; players' xG
    likewise), plus the model and its parameters and the pick's xG weight, so a deploy
    that changes them rebuilds."""
    data = asdict(inputs)
    data["as_of"] = inputs.as_of.date().isoformat()
    data["model"] = [model.MODEL, params.as_dict(), model.PICK_XG_WEIGHT]
    if params.variant != "odds":
        data.pop("odds")
    # Players' xG only for idea 9, which reads it: its arrival alone must not rebuild.
    # Each fixture's xG stays: the match-of-the-week pick reads it (PICK_XG_WEIGHT).
    if not params.attack_xg_weight:
        for a in data["appearances"]:
            a.pop("xg"), a.pop("xa")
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


# Change tokens already checked, per season (the worker's memory; see the module doc).
_checked: dict[int, str] = {}
_WATCHED = (
    m.MarketListing, m.Fixture, m.Appearance, m.AvailabilitySignal, m.Lineup, m.OddsQuote,
    m.FixtureXg, m.AppearanceXg,
)  # fmt: skip


def change_token(
    session: Session, now: datetime, rounds: tuple[int, ...], variant: str, previous_id: int | None
) -> str:
    """Cheap: moves whenever anything the model reads may have changed.

    Scorito and sportsgambler parsers update rows in place (prices, results, kickoffs,
    re-matched injury names), so their latest parse time counts. The injury sites and
    odds only ever add rows (a changed statement is a new signal), which the newest ids
    catch; their pages change on almost every fetch without changing a statement, so
    their parse times would force pointless full reads."""
    P = m.RawPayload
    in_place = P.source.like("scorito.%") | P.source.like("sportsgambler%")
    parts = [
        session.scalar(select(func.max(P.parsed_at)).where(in_place)),
        *(session.scalar(select(func.max(t.id))) for t in _WATCHED),
        rounds,
        now.date(),
        variant,
        previous_id,
        sorted(settings().paused),  # pausing a source changes what the model reads
    ]
    return hashlib.sha256(repr(parts).encode()).hexdigest()


def refresh(session: Session, now: datetime, *, force: bool = False) -> m.ProjectionRun | None:
    """Build a live run as of `now` when the inputs changed (or `force`); else None."""
    found = targets(session, now)
    if found is None:
        return None
    season, rounds = found
    params = model.Params(
        variant=settings().projection_variant, calibration=settings().projection_calibration
    )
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
    must_build = force or (in_final_hour and not has_final_run)
    token = change_token(session, now, rounds, params.variant, previous and previous.id)
    if not must_build and previous is not None and _checked.get(season.id) == token:
        return None  # nothing moved since the last full check
    inputs = build_inputs(session, season, now, rounds, ignore_sources=settings().paused)
    digest = fingerprint(inputs, params)
    _checked[season.id] = token
    unchanged = previous is not None and previous.params.get("fingerprint") == digest
    if unchanged and not must_build:
        return None
    run = runs.store(
        session,
        inputs,
        model.project(inputs, params),
        params,
        purpose="draft",
        extra={
            "fingerprint": digest,
            "fixture_rates": model.fixture_rates(
                inputs, replace(params, xg_weight=model.PICK_XG_WEIGHT)
            ),
            "pick_xg_weight": model.PICK_XG_WEIGHT,
        },
    )
    _checked[season.id] = change_token(session, now, rounds, params.variant, run.id)
    if in_final_hour:
        shadow(session, season, now, rounds[0], params, run)
    return run


def shadow_params(params: model.Params) -> model.Params | None:
    overrides = json.loads(settings().projection_shadow or "{}")
    return model.Params(**{**params.as_dict(), **overrides}) if overrides else None


def shadow(
    session: Session,
    season: m.Season,
    now: datetime,
    round_number: int,
    params: model.Params,
    live_run: m.ProjectionRun,
) -> m.ProjectionRun | None:
    """The shadow candidate for the round about to close, from the same moment's data:
    purpose `backtest`, so no advice, alert or page ever reads it."""
    candidate = shadow_params(params)
    if candidate is None:
        return None
    inputs = build_inputs(session, season, now, (round_number,), ignore_sources=settings().paused)
    return runs.store(
        session,
        inputs,
        model.project(inputs, candidate),
        candidate,
        purpose="backtest",
        extra={"kind": "shadow", "shadow_of": live_run.id},
    )


def _last_before(session: Session, season_id: int, rnd: m.Round, purpose: str, *where):
    P = m.ProjectionRun
    return session.scalar(
        select(P.id)
        .where(
            P.season_id == season_id,
            P.purpose == purpose,
            P.as_of < rnd.deadline_at,
            P.completed_at.is_not(None),
            P.params["target_rounds"][0].as_integer() == rnd.number,
            *where,
        )
        .order_by(P.as_of.desc(), P.id.desc())
        .limit(1)
    )


def last_before_deadline(session: Session, rnd: m.Round) -> int | None:
    """The live run the round's deadline was decided on (its last before the deadline)."""
    return _last_before(session, rnd.season_id, rnd, "draft")


def shadows(session: Session, season_id: int) -> list[tuple[m.Round, int, int]]:
    """Per closed round with a shadow: the last live run and the last shadow before its
    deadline, which is what `topscout backtest live` scores."""
    P, R = m.ProjectionRun, m.Round
    out = []
    for rnd in session.scalars(
        select(R).where(R.season_id == season_id, R.deadline_at.is_not(None)).order_by(R.number)
    ):
        found = _last_before(
            session, season_id, rnd, "backtest", P.params["kind"].astext == "shadow"
        )
        live_run = _last_before(session, season_id, rnd, "draft") if found else None
        if live_run is not None:
            out.append((rnd, live_run, found))
    return out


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
