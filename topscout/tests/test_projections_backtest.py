"""The identical-fold harness (T5): Laravel's D46 metric, reproduction of a recorded run,
and the realized-points gate with its audit trail; then live runs, the worker task and
the hand-off to the engine."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from engine.draft import round_draft
from engine.lineup import lineup
from engine.pool import Pool
from engine.ruleset import load_ruleset
from engine.validate import validate_lineup
from topscout.core import models as m
from topscout.projections import backtest, live
from topscout.projections.pool import market_at, run_xp
from topscout.worker import tasks

import projection_world as pw

FOLDS = range(3, 9)  # six folds: 540 minutes for an ever-present starter


def test_d46_metrics_by_hand():
    # (projected, actual, minutes); the last row is under 450 minutes and left out.
    rows = [(10.0, 12.0, 900), (20.0, 20.0, 900), (30.0, 5.0, 450), (99.0, 0.0, 449)]
    got = backtest.d46_metrics(rows)
    assert got["sample_size"] == 3
    assert got["mae"] == pytest.approx((2 + 0 + 25) / 3, abs=1e-6)
    assert got["mae_ratio"] == pytest.approx(got["mae"] / (37 / 3), abs=1e-6)
    # Ranks (1 = highest): projected 3, 2, 1; actual 2, 1, 3.
    assert got["spearman"] == pytest.approx(-0.5, abs=1e-6)
    # Ties share the average rank: projected 1.5, 1.5, 3 against actual 1, 3, 2.
    assert backtest.spearman([20.0, 20.0, 10.0], [20.0, 5.0, 12.0]) == 0.0


def _legacy(session, world, xp_of):
    """An imported-style Laravel run: a projection run per fold, and a recorded metric."""
    run = m.BacktestRun(season_id=world.season.id, policy_version="rolling-origin-v1",
                        provenance="legacy_import", legacy_id=99)  # fmt: skip
    session.add(run)
    session.flush()
    totals = {}
    for n in FOLDS:
        pr = m.ProjectionRun(season_id=world.season.id, purpose="backtest",
                             model="legacy-laravel", provenance="legacy_import")  # fmt: skip
        session.add(pr)
        session.flush()
        for (club, slot), p in world.players.items():
            xp = xp_of(club, slot)
            session.add(m.PlayerRoundProjection(projection_run_id=pr.id, player_id=p.id,
                                                round_id=world.rounds[n].id, xp=xp))  # fmt: skip
            # Laravel's own accounting of the same fold, computed here independently.
            got = session.execute(
                select(func.sum(m.Appearance.points_total), func.sum(m.Appearance.minutes))
                .join(m.Fixture, m.Fixture.id == m.Appearance.fixture_id)
                .where(m.Fixture.round_id == world.rounds[n].id, m.Appearance.player_id == p.id)
            ).one()
            t = totals.setdefault(p.id, [0.0, 0.0, 0])
            t[0] += xp
            t[1] += float(got[0] or 0)
            t[2] += int(got[1] or 0)
        session.add(m.BacktestFold(backtest_run_id=run.id, round_id=world.rounds[n].id,
                                   projection_run_id=pr.id, deadline_at=pw.deadline(n),
                                   status="completed", legacy_id=n))  # fmt: skip
    run.metrics = {"gate": backtest.d46_metrics([tuple(t) for t in totals.values()])}
    session.flush()
    return run


def test_reproduce_then_gate_on_identical_folds(session):
    world = pw.build(session, played_rounds=8)
    # A naive baseline: xp by shirt number, blind to who starts and who scores.
    legacy = _legacy(session, world, lambda club, slot: 5.0 + slot + club / 10)
    again = backtest.reproduce(session, legacy)
    assert again["folds"] == 6
    assert all(v == 0 for v in again["delta"].values())
    assert again["recomputed"]["sample_size"] == 6 * 11  # every starter played 540 minutes

    result = backtest.gate(session, legacy)
    baseline = session.get(m.BacktestRun, result.params["baseline_backtest_run_id"])
    assert baseline.params["kind"] == "rescore" and baseline.metrics["reproduction"]
    gate = result.metrics["gate"]
    assert result.passed is True and gate["v3"] > gate["baseline"]
    assert set(gate["bootstrap"]) == {"p05", "p95", "share_ge_0"}
    folds = session.scalars(
        select(m.BacktestFold).where(m.BacktestFold.backtest_run_id == result.id)
    ).all()
    assert len(folds) == 6
    for f in folds:
        run = session.get(m.ProjectionRun, f.projection_run_id)
        assert run.purpose == "backtest" and run.as_of == f.deadline_at  # as of the deadline
        n = next(k for k, r in world.rounds.items() if r.id == f.round_id)
        assert run.params["inputs"]["appearances"] == 22 * 3 * (n - 1)  # only earlier matches
        assert f.metrics["realized"] <= f.metrics["hindsight"]
        assert len(f.metrics["squad"]) == 18 and f.metrics["captain"] in f.metrics["starters"]


def test_live_runs_follow_new_data_and_every_deadline(session):
    world = pw.build(session, played_rounds=4)
    now = pw.deadline(5) - timedelta(days=3)
    run = live.refresh(session, now)
    assert run.params["target_rounds"] == list(range(5, 18))  # to the end of the half
    assert live.refresh(session, now + timedelta(minutes=10)) is None  # nothing changed
    player = world.players[(0, 9)]
    session.add(m.AvailabilitySignal(
        season_id=world.season.id, player_id=player.id, source="fcupdate",
        subject=str(player.id), status="out", observed_at=now + timedelta(minutes=15),
        last_seen_at=now + timedelta(minutes=15), content_hash="x", provenance="fcupdate",
    ))  # fmt: skip
    session.flush()
    newer = live.refresh(session, now + timedelta(minutes=20))
    assert newer is not None and newer.id > run.id
    # The final hour gets one run even when nothing changed, and only one.
    final = pw.deadline(5) - timedelta(minutes=50)
    assert live.refresh(session, final) is not None
    assert live.refresh(session, final + timedelta(minutes=10)) is None
    assert live.latest(session).as_of == final


def test_the_final_hour_builds_a_shadow_nobody_reads(session):
    """Owner, 2026-09-26: a candidate runs beside the live model in each deadline's final
    hour, stored as a backtest run so no advice or alert reads it, and scored per round."""
    from topscout.projections import devmetrics

    world = pw.build(session, played_rounds=6)  # round 6 is played after its deadline
    live._checked.clear()
    assert live.refresh(session, pw.deadline(6) - timedelta(days=2)) is not None
    assert session.scalar(select(func.count()).select_from(m.ProjectionRun).where(
        m.ProjectionRun.purpose == "backtest")) == 0  # only in the final hour  # fmt: skip
    run = live.refresh(session, pw.deadline(6) - timedelta(minutes=40))
    shadow = session.scalars(select(m.ProjectionRun).where(
        m.ProjectionRun.purpose == "backtest")).one()  # fmt: skip
    assert shadow.params["kind"] == "shadow" and shadow.params["shadow_of"] == run.id
    assert shadow.params["target_rounds"] == [6]
    # Idea 7 went live (owner, 2026-09-26); v1, without the fitted factors, shadows it.
    assert run.params["params"]["calibration"] == "situations-2024-25.json"
    assert shadow.params["params"]["calibration"] == ""
    assert live.latest(session).id == run.id  # the advice still reads the live run
    [scored] = devmetrics.score_live(session, world.season.id)
    assert (scored["round"], scored["live_run"], scored["shadow_run"]) == (6, run.id, shadow.id)
    assert scored["live"]["player_rounds"] == scored["shadow"]["player_rounds"] > 0


def test_the_worker_task_builds_a_run(session, monkeypatch):
    pw.build(session, played_rounds=4)
    session.commit()
    monkeypatch.setattr(tasks, "datetime", _Frozen)
    tasks.build_projections(timestamp=0)
    session.expire_all()
    run = live.latest(session)
    assert run is not None and run.params["target_rounds"][0] == 5


class _Frozen:
    @staticmethod
    def now(tz=None):
        return pw.deadline(5) - timedelta(days=2)


def test_a_run_feeds_the_engine(session):
    """Smoke test of the hand-off: a pool as of a deadline from a v3 run, solved."""
    pw.build(session, played_rounds=4)
    run = live.refresh(session, pw.deadline(5) - timedelta(hours=2))
    rules = load_ruleset("2026-27")
    market = market_at(session, run.season_id, run.as_of)
    pool = Pool.build(market, [5, 6, 7], run_xp(session, run, [5, 6, 7]))
    assert pool.rounds == (5, 6, 7) and len(pool.players) == 72
    squad = round_draft(pool, rules, 5)
    assert squad is not None and squad.info.is_exact and len(squad.squad) == 18
    picked, info = lineup(pool, rules, squad.squad, 5)
    assert info.is_exact and validate_lineup(pool, rules, squad.squad, picked) == []
    assert picked.captain in picked.starters


def test_pruning_keeps_what_decided_a_round(session):
    world = pw.build(session, played_rounds=4)
    player = world.players[(0, 9)]
    built = []
    for day in range(6):  # a run a day before round 5's deadline, each on new data
        at = pw.deadline(5) - timedelta(days=6 - day)
        session.add(m.AvailabilitySignal(
            season_id=world.season.id, player_id=player.id, source="fcupdate",
            subject=str(player.id), status="out" if day % 2 else "available", observed_at=at,
            last_seen_at=at, content_hash=f"x{day}", provenance="fcupdate",
        ))  # fmt: skip
        session.flush()
        built.append(live.refresh(session, at + timedelta(minutes=1)))
    later = live.refresh(session, pw.deadline(6) - timedelta(minutes=30))  # final hour
    assert all(built) and later is not None
    assert live.prune(session, pw.deadline(5) + timedelta(days=3)) == 0  # all recent
    deleted = live.prune(session, pw.deadline(6) + timedelta(days=30))
    left = {r.id for r in session.query(m.ProjectionRun).filter_by(purpose="draft")}
    # Kept: the last run before round 5's deadline and the latest (round 6's final hour).
    assert left == {built[-1].id, later.id} and deleted == len(built) - 1
    assert (
        session.query(m.PlayerRoundProjection)
        .filter(m.PlayerRoundProjection.projection_run_id == built[0].id)
        .count()
        == 0
    )


def test_checks_skip_the_full_read_while_nothing_moves(session, monkeypatch):
    world = pw.build(session, played_rounds=4)
    now = pw.deadline(5) - timedelta(days=3)
    assert live.refresh(session, now) is not None
    reads = []
    real = live.build_inputs
    monkeypatch.setattr(live, "build_inputs", lambda *a, **k: reads.append(1) or real(*a, **k))
    for minutes in (10, 20, 30):
        assert live.refresh(session, now + timedelta(minutes=minutes)) is None
    # An injury page fetched again with new bytes but no changed statement stays quiet.
    session.add(m.RawPayload(source="fcupdate", endpoint="https://fcupdate.nl/x",
                             params_hash="p", content_hash="c", body=b"<html>",
                             fetched_by="worker", fetched_at=now, parsed_at=now))  # fmt: skip
    session.flush()
    assert live.refresh(session, now + timedelta(minutes=32)) is None
    assert reads == []  # four quiet checks, no history read
    player = world.players[(0, 9)]
    at = now + timedelta(minutes=35)
    session.add(m.AvailabilitySignal(
        season_id=world.season.id, player_id=player.id, source="fcupdate",
        subject=str(player.id), status="out", observed_at=at, last_seen_at=at,
        content_hash="y", provenance="fcupdate",
    ))  # fmt: skip
    session.flush()
    assert live.refresh(session, now + timedelta(minutes=40)) is not None
    assert reads == [1]


def test_pausing_a_source_rebuilds_without_its_statements(session, monkeypatch):
    """A paused list can't take a player off it (fcupdate, 2026-11-18): live runs leave
    its statements out, and pausing alone rebuilds."""
    world = pw.build(session, played_rounds=4)
    now = pw.deadline(5) - timedelta(days=3)
    player = world.players[(0, 9)]
    session.add(m.AvailabilitySignal(
        season_id=world.season.id, player_id=player.id, source="fcupdate",
        subject=str(player.id), status="out", observed_at=now - timedelta(days=1),
        last_seen_at=now - timedelta(days=1), content_hash="p", provenance="fcupdate",
    ))  # fmt: skip
    session.flush()

    P = m.PlayerRoundProjection

    def xp(run):
        return session.scalar(select(P.xp).where(
            P.projection_run_id == run.id, P.player_id == player.id,
            P.round_id == world.rounds[5].id))  # fmt: skip

    before = live.refresh(session, now)
    assert xp(before) == 0
    monkeypatch.setattr(live.settings(), "paused_sources", "fcupdate")
    after = live.refresh(session, now + timedelta(minutes=10))
    assert after is not None and xp(after) > 0


def test_a_new_day_rebuilds_when_time_moves_an_availability_window(session):
    world = pw.build(session, played_rounds=4)
    first = pw.deadline(5) - timedelta(days=6)
    player = world.players[(0, 9)]
    session.add(m.AvailabilitySignal(
        season_id=world.season.id, player_id=player.id, source="fcupdate",
        subject=str(player.id), status="doubtful", play_probability=0.25,
        observed_at=first, last_seen_at=first, content_hash="d", provenance="fcupdate",
    ))  # fmt: skip
    session.flush()
    run = live.refresh(session, first + timedelta(minutes=5))
    rid = world.rounds[6].id

    def xp(r):
        row = session.query(m.PlayerRoundProjection).filter_by(
            projection_run_id=r.id, player_id=player.id, round_id=rid
        )
        return row.one().xp

    # Round 6 is 13 days away: beyond the 10-day doubtful window, so full usage.
    assert live.refresh(session, first + timedelta(hours=1)) is None  # same day, same world
    later = live.refresh(session, first + timedelta(days=4))  # round 6 now 9 days away
    assert later is not None and xp(later) < xp(run)
