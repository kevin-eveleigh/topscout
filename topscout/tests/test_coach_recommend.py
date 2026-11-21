"""The weekly recommendation: engine lineup on the latest run, deterministic, versioned
only when the advice changes, with the match-of-the-week pick."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from engine.ruleset import load_ruleset
from engine.validate import validate_lineup
from topscout.coach import recommend, selection, teams
from topscout.core import models as m

import coach_world as cw


def setup(session):
    world = cw.build(session)
    user = cw.user(session)
    run, now = cw.run_before(session, world, 5)
    team = teams.team_for(session, user.id, world.season.id)
    selection.set_squad(session, user.id, cw.squad_ids(world), now)
    return world, user, team, run, now


def test_the_recommendation_is_a_legal_optimal_lineup(session):
    world, _, team, run, now = setup(session)
    rnd = world.rounds[5]
    rec = recommend.recommend(session, team, rnd, run, now)
    assert rec.status == "ok" and rec.projection_run_id == run.id
    rules = load_ruleset("2026-27")
    from engine.solution import RoundLineup

    pool, _ = teams.squad_pool(session, run, [5], cw.squad_ids(world))  # what the advice solves
    lu = RoundLineup(5, tuple(rec.starters), tuple(rec.bench), tuple(rec.tribune),
                     rec.captain_player_id, 0)  # fmt: skip
    assert validate_lineup(pool, rules, cw.squad_ids(world), lu) == []
    # The captain is the best starter (expected-value captaincy).
    xp = {int(k): v["xp"] for k, v in rec.detail["players"].items()}
    assert xp[rec.captain_player_id] == max(xp[p] for p in rec.starters)
    # The round's selection now points at it and stays "recommended" until a sync.
    sel = session.scalar(select(m.RoundSelection))
    assert sel.status == "recommended" and sel.recommendation_id == rec.id


def test_the_same_inputs_give_the_same_recommendation(session):
    world, _, team, run, now = setup(session)
    rnd = world.rounds[5]
    first = recommend.solve(session, team, rnd, run)
    for _ in range(5):
        assert recommend.solve(session, team, rnd, run) == first
    a = recommend.recommend(session, team, rnd, run, now)
    b = recommend.recommend(session, team, rnd, run, now + timedelta(minutes=10))
    assert a.id == b.id and b.checked_at == now + timedelta(minutes=10)
    assert session.scalar(select(func.count()).select_from(m.Recommendation)) == 1


def test_a_new_run_with_the_same_answer_keeps_the_row(session):
    world, _, team, run, now = setup(session)
    rnd = world.rounds[5]
    a = recommend.recommend(session, team, rnd, run, now)
    run2, _ = cw.run_before(session, world, 5, hours=24)
    b = recommend.recommend(session, team, rnd, run2, now + timedelta(days=1))
    assert b.id == a.id and b.checked_run_id == run2.id and b.projection_run_id == run.id


def test_a_new_roster_gives_new_advice(session):
    world, user, team, run, now = setup(session)
    rnd = world.rounds[5]
    a = recommend.recommend(session, team, rnd, run, now)
    ids = cw.squad_ids(world)
    swap = world.players[(5, 9)].id  # another forward
    selection.set_squad(session, user.id, [*ids[:-1], swap], now)
    b = recommend.recommend(session, team, rnd, run, now)
    assert b.id != a.id and b.roster_id != a.roster_id


def test_the_match_of_the_week_pick_comes_from_the_runs_goal_rates(session):
    world = cw.build(session)
    user = cw.user(session)
    fixture = world.fixtures[5][0]
    fixture.scorito_match_id = 77
    world.rounds[5].scorito_match_of_week_id = 77
    session.flush()
    run, now = cw.run_before(session, world, 5)
    assert str(fixture.id) in run.params["fixture_rates"]
    team = teams.team_for(session, user.id, world.season.id)
    selection.set_squad(session, user.id, cw.squad_ids(world), now)
    rec = recommend.recommend(session, team, world.rounds[5], run, now)
    pred = rec.prediction
    assert pred["fixture_id"] == fixture.id and pred["rates_from"] == "ratings"
    assert 0 <= pred["home"] <= 10 and 0 <= pred["away"] <= 10
    assert pred["expected_points"] > 0


def test_no_roster_no_recommendation(session):
    world = cw.build(session)
    user = cw.user(session)
    run, now = cw.run_before(session, world, 5)
    team = teams.team_for(session, user.id, world.season.id)
    assert recommend.recommend(session, team, world.rounds[5], run, now) is None


def test_a_player_who_left_the_market_still_gets_a_role(session):
    world, _, team, _, now = setup(session)
    gone = cw.squad_ids(world)[-1]
    listing = session.scalar(select(m.MarketListing).where(m.MarketListing.player_id == gone))
    listing.valid_to = now - timedelta(days=3)
    session.flush()
    run2, _ = cw.run_before(session, world, 5, hours=24)
    rec = recommend.recommend(session, team, world.rounds[5], run2, now + timedelta(days=1))
    assert rec.status == "ok"
    assert gone in rec.tribune or gone in rec.bench
    assert rec.detail["players"][str(gone)]["on_market"] is False


def test_the_breakdown_adds_up_to_the_expected_points(session):
    from topscout.coach.week import week_view

    world, _, team, run, now = setup(session)
    recommend.recommend(session, team, world.rounds[5], run, now)
    players = week_view(session, team.user_id, now)["recommendation"]["players"]
    checked = 0
    for p in players:
        b = p["breakdown"]
        if b is None or len(p["fixtures"]) != 1:
            continue
        rebuilt = b["start_chance"] * b["pts_start"] + b["sub_chance"] * b["pts_sub"]
        assert rebuilt == pytest.approx(p["xp"], abs=0.3), p["name"]
        assert 0 <= b["range"][0] <= b["range"][1]
        assert len(b["matches"]) >= 1 and b["matches"][0]["role"] in ("S", "I", "-")
        # Live runs apply the fitted situation factors (idea 7): the page shows v1's own
        # chance and what the factors made of it, and that is the chance the xp used.
        assert b["situation"] is not None
        assert b["base_start"] == pytest.approx(b["start_chance"], abs=2e-3)
        checked += 1
    assert checked >= 10
