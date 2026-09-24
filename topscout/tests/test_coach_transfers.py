"""Golden-sub advice in the locked stretch: a swap only when it beats keeping the +250."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from topscout.coach import recommend, selection, teams, transfers
from topscout.core import models as m

import coach_world as cw


def setup(session, squad=None):
    world = cw.build(session)
    user = cw.user(session)
    run, now = cw.run_before(session, world, 5)
    selection.set_squad(session, user.id, squad or cw.squad_ids(world), now)
    team = teams.team_for(session, user.id, world.season.id)
    return world, team, run, now


def test_a_player_who_left_the_market_is_swapped_out(session):
    world = cw.build(session)
    user = cw.user(session)
    gone = world.players[(0, 9)].id  # the club's scoring forward
    listing = session.scalar(select(m.MarketListing).where(m.MarketListing.player_id == gone))
    _, now = cw.run_before(session, world, 5)
    listing.valid_to = now - timedelta(hours=1)
    session.flush()
    run, now = cw.run_before(session, world, 5, hours=24)
    selection.set_squad(session, user.id, cw.squad_ids(world), now)
    team = teams.team_for(session, user.id, world.season.id)
    advice = transfers.advise(session, team, world.rounds[5], run)
    assert advice["status"] == "optimal" and advice["subs_left"] == 2
    assert not advice["subs_used_known"]
    assert any(s["out"] == gone for s in advice["swaps"])
    assert advice["gain_points"] > 0  # net of the forfeited 250


def test_no_subs_left_means_no_advice_to_swap(session):
    world, team, run, _ = setup(session)
    roster = teams.current_roster(session, team.id)
    roster.golden_subs_used = 2
    advice = transfers.advise(session, team, world.rounds[5], run)
    assert advice["status"] == "no_subs_left" and advice["swaps"] == []


def test_free_rounds_get_no_golden_sub_advice(session):
    world, team, run, _ = setup(session)
    assert transfers.advise(session, team, world.rounds[3], run) is None


def test_the_advice_rides_along_with_the_recommendation(session):
    world, team, run, now = setup(session)
    rec = recommend.recommend(session, team, world.rounds[5], run, now)
    assert rec.detail["transfer"]["subs_left"] == 2
