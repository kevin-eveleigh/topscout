"""The low-noise development metrics a v2 idea must win on (slice 6)."""

from __future__ import annotations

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
    # A fading price estimate can't do worse here: the synthetic starters always start
    # and the bench never does (too clean to show the gain; docs/backtest.md has it).
    faded = devmetrics.score(session, world.season, folds, model.Params(usage_prior_fade=1.0))
    assert faded["start_log_loss"] <= v1["start_log_loss"]
    assert sum(b["n"] for b in v1["calibration"]) == v1["player_rounds"]
