"""Golden-sub advice in the locked stretch: a swap only when it beats keeping the +250,
and only for the next round."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select

from topscout.coach import golden_sub_card, recommend, selection, teams, transfers
from topscout.core import models as m

import coach_world as cw


def setup(session, squad=None):
    world = cw.build(session)
    user = cw.user(session)
    run, now = cw.run_before(session, world, 6)
    selection.set_squad(session, user.id, squad or cw.squad_ids(world), now)
    team = teams.team_for(session, user.id, world.season.id)
    return world, team, run, now


def card(session, world, advice, now):
    """The golden-sub card Deze week shows for the user's team in round 6."""
    team = session.scalar(select(m.Team).where(m.Team.season_id == world.season.id))
    roster = teams.current_roster(session, team.id)
    return golden_sub_card.view(session, team, roster, world.rounds[6], advice, now)


def test_a_player_who_left_the_market_is_swapped_out(session, monkeypatch):
    asked = []
    solve = transfers.transfer_options
    monkeypatch.setattr(
        transfers, "transfer_options", lambda *a, **kw: asked.append(kw) or solve(*a, **kw)
    )
    world = cw.build(session)
    user = cw.user(session)
    _, now = cw.run_before(session, world, 6)
    gone = cw.leave_market(session, world, now - timedelta(hours=1))
    run, now = cw.run_before(session, world, 6, hours=24)
    selection.set_squad(session, user.id, cw.squad_ids(world), now)
    team = teams.team_for(session, user.id, world.season.id)
    advice = transfers.advise(session, team, world.rounds[6], run)
    assert advice["status"] == "optimal" and advice["subs_left"] == 2
    assert not advice["subs_used_known"]
    assert any(s["out"] in gone for s in advice["swaps"])
    assert advice["gain_points"] > 0  # net of the forfeited 250
    # The best plan leads the options; the next-best ones each beat keeping too.
    options = advice["options"]
    assert options[0]["swaps"] == advice["swaps"] and 1 <= len(options) <= transfers.OPTIONS
    gains = [o["gain_points"] for o in options]
    assert gains == sorted(gains, reverse=True) and gains[-1] > 0
    moves = [{(s["out"], s["in"]) for s in o["swaps"]} for o in options]
    assert all(not a <= b for i, a in enumerate(moves) for b in moves[i + 1 :])
    # A golden sub is made for the next round only (owner, 2026-10-17).
    assert advice["horizon"][0] == world.rounds[6].number
    assert [kw["swap_rounds"] for kw in asked] == [[advice["horizon"][0]]]
    assert {s["round"] for o in options for s in o["swaps"]} == {advice["horizon"][0]}


def test_a_squads_pool_keeps_who_left_the_market_and_its_lineup_still_solves(session):
    """The pool the advice, the calculator and the owner's lineup dry run all solve on."""
    from engine.lineup import lineup

    world = cw.build(session)
    gone = world.players[(0, 9)].id
    listing = session.scalar(select(m.MarketListing).where(m.MarketListing.player_id == gone))
    _, now = cw.run_before(session, world, 6)
    listing.valid_to = now - timedelta(hours=1)
    session.flush()
    run, _ = cw.run_before(session, world, 6, hours=24)
    squad = cw.squad_ids(world)
    pool, left = teams.squad_pool(session, run, [6, 7], squad)
    assert left == [gone] and pool.rounds == (6, 7)
    kept = pool.player(gone)
    assert (kept.position, kept.club, kept.price) == (
        listing.position, listing.club_id, listing.price,
    )  # fmt: skip
    assert all(pool.xp[pool.index(gone), j] == 0 for j in range(2))
    picked, info = lineup(pool, teams.ruleset_for(session, world.season.id), squad, 6)
    assert info.is_exact and gone not in picked.starters


def test_an_injured_player_in_a_swap_carries_what_the_model_assumes(session):
    world, _, _, now = setup(session)
    squad = cw.squad_ids(world)
    injured, fine, other = squad[0], squad[1], world.players[(1, 9)].id
    session.add(
        m.AvailabilityState(
            player_id=injured, status="out", reason="injury", expected_return=None, changed_at=now
        )
    )
    session.flush()
    swap = {"round": 6, "out": injured, "in": other}
    later = {"round": 6, "out": fine, "in": other}
    shaped = card(session, world, {
        "subs_left": 2, "subs_used_known": True, "bonus": 250, "status": "optimal",
        "gain_points": 40.0, "swaps": [swap],
        "options": [
            {"status": "optimal", "gain_points": 40.0, "swaps": [swap]},
            {"status": "optimal", "gain_points": 12.0, "swaps": [later]},
        ],
    }, now)  # fmt: skip
    first, second = shaped["options"]
    assert first["swaps"][0]["out"]["availability"] == {
        "status": "out",
        "reason": "injury",
        "expected_return": None,
    }
    assert first["swaps"][0]["in"]["availability"] is None
    assert second["swaps"][0]["out"]["availability"] is None and second["gain_points"] == 12.0


def test_a_recommendation_stored_before_the_options_shows_its_one_plan(session):
    world, _, _, now = setup(session)
    squad = cw.squad_ids(world)
    swap = {"round": 6, "out": squad[0], "in": world.players[(1, 9)].id}
    old = {
        "subs_left": 2,
        "subs_used_known": False,
        "bonus": 250,
        "status": "optimal",
        "gain_points": 30.0,
        "swaps": [swap],
    }
    shaped = card(session, world, old, now)
    assert [o["gain_points"] for o in shaped["options"]] == [30.0]
    keep = {**old, "gain_points": 0.0, "swaps": []}
    assert card(session, world, keep, now)["options"] == []


def test_no_subs_left_means_no_advice_to_swap(session):
    world, team, run, _ = setup(session)
    roster = teams.current_roster(session, team.id)
    roster.golden_subs_used = 2
    advice = transfers.advise(session, team, world.rounds[6], run)
    assert advice["status"] == "no_subs_left" and advice["swaps"] == []
    assert card(session, world, advice, run.as_of)["options"] == []


def test_no_golden_sub_advice_while_the_squad_can_still_change(session):
    """The free rounds, and the locking round (5) until its deadline: a golden sub changes
    a squad that is locked already."""
    world, team, run, _ = setup(session)
    assert transfers.advise(session, team, world.rounds[3], run) is None
    assert transfers.advise(session, team, world.rounds[5], run) is None


def test_the_advice_rides_along_with_the_recommendation(session):
    world, team, run, now = setup(session)
    rec = recommend.recommend(session, team, world.rounds[6], run, now)
    assert rec.detail["transfer"]["subs_left"] == 2


def test_one_sub_said_used_leaves_one_and_only_plans_that_fit(session):
    world, team, run, now = setup(session)
    roster = teams.current_roster(session, team.id)
    team.golden_subs_used, team.golden_subs_used_round = 1, 6
    assert teams.golden_subs_used(session, team, roster, 6) == 1
    advice = transfers.advise(session, team, world.rounds[6], run)
    assert advice["subs_left"] == 1 and advice["subs_used_known"]
    assert all(len(o["swaps"]) <= 1 for o in advice["options"])
    # Advice stored with two subs left shows no plans until the re-solve.
    squad, other = cw.squad_ids(world), world.players[(1, 9)].id
    one = {
        "status": "optimal",
        "gain_points": 20.0,
        "swaps": [{"round": 6, "out": squad[0], "in": other}],
    }
    two = {
        "status": "optimal",
        "gain_points": 40.0,
        "swaps": [
            {"round": 6, "out": squad[0], "in": other},
            {"round": 7, "out": squad[1], "in": other},
        ],
    }
    stored = {"subs_left": 2, "subs_used_known": False, "bonus": 250, **two, "options": [two, one]}
    shown = golden_sub_card.view(session, team, roster, world.rounds[6], stored, now)
    assert shown["count"] == 2 and shown["subs_left"] == 1 and shown["subs_used_known"]
    assert shown["recomputing"] and shown["options"] == []
    stored = {**stored, "subs_left": 1, **one, "options": [one]}
    shown = golden_sub_card.view(session, team, roster, world.rounds[6], stored, now)
    assert not shown["recomputing"] and [o["gain_points"] for o in shown["options"]] == [20.0]


def test_a_sync_showing_more_used_wins_and_a_count_from_another_half_is_ignored(session):
    _, team, _, _ = setup(session)
    roster = teams.current_roster(session, team.id)
    team.golden_subs_used, team.golden_subs_used_round = 0, 5
    roster.golden_subs_used = 1
    assert teams.golden_subs_used(session, team, roster, 6) == 1
    roster.golden_subs_used = None
    half = teams.ruleset_for(session, team.season_id).half_for(6)
    team.golden_subs_used_round = half.last_round + 1
    assert teams.golden_subs_used(session, team, roster, 6) is None
