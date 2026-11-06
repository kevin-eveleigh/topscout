"""The calculator's return override is the model's own answer for that return date."""

from __future__ import annotations

from datetime import timedelta

import pytest

from topscout.core import models as m
from topscout.projections import model, returns
from topscout.projections.asof import build_inputs

import projection_world as pw

CUTOFF = pw.deadline(7)
ROUNDS = (7, 8, 9)


def _out(world, player, at):
    return m.AvailabilitySignal(
        season_id=world.season.id, player_id=player.id, source="fcupdate", subject=str(player.id),
        status="out", observed_at=at, last_seen_at=at, content_hash=f"{player.id}out{at}",
        provenance="fcupdate",
    )  # fmt: skip


def _rows(session, world, pid):
    got = model.project(build_inputs(session, world.season, CUTOFF, ROUNDS))
    return [p for p in got if p.player_id == pid]


def test_back_in_a_round_is_what_the_model_gives_that_return_date(session):
    world = pw.build(session, played_rounds=6)
    player = world.players[(0, 9)]
    healthy = {p.round_number: p.xp for p in _rows(session, world, player.id)}
    now = CUTOFF - timedelta(days=2)
    signal = _out(world, player, now)
    session.add(signal)
    session.flush()
    out = _rows(session, world, player.id)
    assert all(p.xp == 0 for p in out)  # out with no return: the whole run
    # Back the day before round 8: a return on the match day itself leaves that match as
    # the source has it (2026-11-06, model._availability).
    kick8 = min(f.kickoff_at for f in world.fixtures[8]).date()
    signal.expected_return = kick8 - timedelta(days=1)
    session.flush()
    dated = {p.round_number: p.xp for p in _rows(session, world, player.id)}
    assert dated[7] == 0 and dated[8] > 0

    mine = returns.with_return(out, 8)
    assert mine[7] == 0
    for r in (8, 9):
        assert mine[r] == pytest.approx(dated[r], rel=0.01)
        assert mine[r] == pytest.approx(healthy[r], rel=0.01)  # nothing else held him back
    assert returns.with_return(out, None) == {7: 0.0, 8: 0.0, 9: 0.0}
    assert returns.with_return(out, 7)[7] == pytest.approx(healthy[7], rel=0.01)


def test_a_player_without_usage_in_the_run_stays_as_he_is(session):
    world = pw.build(session, played_rounds=6)
    pid = world.players[(0, 9)].id
    later = [p for p in _rows(session, world, pid) if p.round_number > 7]  # no first round
    assert returns.fit_xp(later) == {}
    assert returns.with_return(later, None) == {p.round_number: p.xp for p in later}
