"""The low-noise development metrics a v2 idea must win on (slice 6)."""

from __future__ import annotations

from sqlalchemy import update

from topscout.core import models as m
from topscout.projections import devmetrics, model
from topscout.projections.backtest import Fold

import projection_world as pw


def test_start_log_loss_rewards_knowing_who_starts(session):
    world = pw.build(session, played_rounds=6)
    folds = [Fold(0, world.rounds[n].id, n, pw.deadline(n), None) for n in (5, 6)]
    v1 = devmetrics.score(session, world.season, folds, model.Params())
    assert v1["player_rounds"] == 2 * len(world.players)
    assert 0 < v1["start_log_loss"] <= v1["role_log_loss"]  # nobody comes on here
    assert v1["top60_mean"] > 0
    assert sum(b["n"] for b in v1["calibration"]) == v1["player_rounds"]


def test_a_match_without_its_minutes_yet_is_left_out_of_the_start_scores(session):
    """Round 8, 2026-10: three matches played with every player at 0 minutes for days; their
    starters scored as unused and tilted the live run against its shadow."""
    world = pw.build(session, played_rounds=6)
    f = world.fixtures[6][0]
    session.execute(
        update(m.Appearance).where(m.Appearance.fixture_id == f.id).values(minutes=0, started=False)
    )
    session.flush()
    folds = [Fold(0, world.rounds[6].id, 6, pw.deadline(6), None)]
    got = devmetrics.score(session, world.season, folds, model.Params())
    both_sides = 2 * len(world.players) // len(world.clubs)
    assert got["left_out"] == both_sides
    assert got["player_rounds"] == len(world.players) - both_sides
