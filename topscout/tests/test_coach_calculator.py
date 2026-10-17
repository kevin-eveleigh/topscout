"""The golden-sub calculator ("Wissel doorrekenen"): a plan the user picks, scored as the
transfer model scores its own, the rules on the final 18, return guesses for this
calculation only, the re-solve, and "Ik heb dit gedaan"."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from topscout.coach import calculator, recommend, selection, teams
from topscout.core import models as m

import coach_world as cw


@pytest.fixture
def setup(session):
    world = cw.build(session)
    user = cw.user(session)
    run, now = cw.run_before(session, world, 5)
    selection.set_squad(session, user.id, cw.squad_ids(world), now)
    return world, user, run, now


def p(world, club, slot):
    return world.players[(club, slot)].id


def injure(session, world, pid, now):
    """Out without a return date: the signal the model reads and the state the screen shows."""
    session.add_all([
        m.AvailabilitySignal(
            season_id=world.season.id, player_id=pid, source="fcupdate", subject=str(pid),
            status="out", observed_at=now, last_seen_at=now, content_hash=f"{pid}out",
            provenance="fcupdate",
        ),
        m.AvailabilityState(player_id=pid, status="out", reason="injury", expected_return=None,
                            changed_at=now),
    ])  # fmt: skip
    session.flush()


def test_an_empty_plan_is_keeping(session, setup):
    world, user, _, now = setup
    got = calculator.evaluate(session, user.id, now, [], [], {})
    assert got["round"] == 5 and got["subs_left"] == 2 and not got["subs_used_known"]
    assert got["plan_points"] is None and got["gain_points"] is None and not got["complete"]
    assert got["keep_points"] > 500  # the lineup's points plus 2 x 250
    assert sorted(got["squad"]) == sorted(cw.squad_ids(world))
    assert {pl["player_id"] for pl in got["players"]} >= set(cw.squad_ids(world))


def test_a_plan_scores_as_the_advice_scores_it(session, setup):
    """The advice's own plan, typed in by hand, gains what the advice says it gains."""
    world, user, _, now = setup
    team = teams.team_for(session, user.id, world.season.id)
    gone = p(world, 0, 9)  # the scoring forward leaves the market: the advice sells him
    listing = session.scalar(select(m.MarketListing).where(m.MarketListing.player_id == gone))
    listing.valid_to = now - timedelta(hours=1)
    session.flush()
    run, now = cw.run_before(session, world, 5, hours=24)
    rec = recommend.recommend(session, team, world.rounds[5], run, now)
    best = rec.detail["transfer"]["options"][0]
    got = calculator.evaluate(session, user.id, now, [], [], {})
    advice = [c for c in got["compare"] if c["kind"] == "advice"]
    assert advice and advice[0]["gain_points"] == pytest.approx(best["gain_points"], abs=0.11)
    if all(s["round"] == 5 for s in best["swaps"]):
        assert advice[0]["loadable"]
        outs = [s["out"] for s in best["swaps"]]
        ins = [s["in"] for s in best["swaps"]]
        mine = calculator.evaluate(session, user.id, now, outs, ins, {})
        assert mine["complete"] and mine["issues"] == []
        assert mine["gain_points"] == pytest.approx(best["gain_points"], abs=0.11)
        assert mine["plan_points"] - mine["keep_points"] == pytest.approx(
            mine["gain_points"], abs=0.11
        )


def test_two_at_once_may_cross_positions_but_the_18_must_keep_its_shape(session, setup):
    world, user, _, now = setup
    d_out, m_out = p(world, 2, 2), p(world, 2, 6)  # a defender and a midfielder of club 2
    d_in, m_in = p(world, 3, 2), p(world, 3, 6)
    got = calculator.evaluate(session, user.id, now, [d_out, m_out], [m_in], {})
    assert got["open"] == {"DEF": 1} and not got["complete"] and got["issues"] == []
    got = calculator.evaluate(session, user.id, now, [d_out, m_out], [m_in, d_in], {})
    assert got["complete"] and got["issues"] == [] and got["gain_points"] is not None
    wrong = calculator.evaluate(session, user.id, now, [d_out], [m_in], {})
    assert wrong["issues"] == ["Geen open plek voor een middenvelder."]
    three = calculator.evaluate(session, user.id, now, [d_out, m_out, p(world, 2, 7)], [], {})
    assert three["issues"] == ["Je hebt nog 2 gouden wissels."]
    already = calculator.evaluate(session, user.id, now, [d_out], [p(world, 0, 2)], {})
    assert "zit al in je selectie" in already["issues"][0]


def test_the_club_limit_and_the_budget_hold_for_the_final_18(session, setup):
    world, user, _, now = setup
    # Six of club 0 are held (more than the 4 allowed): six may stay, a seventh may not.
    got = calculator.evaluate(session, user.id, now, [p(world, 2, 2)], [p(world, 0, 4)], {})
    assert f"Al 6 van {world.clubs[0].short_name}." in got["issues"]
    ctx = calculator.context(session, user.id, now)
    ctx.budget = ctx.cost(ctx.squad)  # no room at all
    cheap, dear = p(world, 2, 2), p(world, 1, 4)  # a club-1 starter costs more
    final = (set(ctx.squad) - {cheap}) | {dear}
    assert calculator.rule_breaks(session, ctx, final)[0].endswith("boven het budget.")


def test_a_return_guess_changes_only_this_calculation(session, setup):
    world, user, _, now = setup
    hurt, fine = p(world, 0, 9), p(world, 1, 9)
    injure(session, world, hurt, now)
    run, now = cw.run_before(session, world, 5, hours=24)  # a run that knows he is out
    out = calculator.evaluate(session, user.id, now, [], [], {})
    back = calculator.evaluate(session, user.id, now, [], [], {hurt: 6, fine: 6})
    points = {pl["player_id"]: pl["points"] for pl in out["players"]}
    points_back = {pl["player_id"]: pl["points"] for pl in back["players"]}
    assert points[hurt] == 0 < points_back[hurt]
    assert points_back[fine] == points[fine]  # a fit player's guess is ignored
    assert back["keep_points"] > out["keep_points"]  # keeping him is worth more too
    assert back["injured"] == [{"player_id": hurt, "guessed": True, "back": 6}]
    assert out["injured"] == [{"player_id": hurt, "guessed": False, "back": None}]
    stored = session.scalars(
        select(m.PlayerRoundProjection.xp).where(
            m.PlayerRoundProjection.player_id == hurt,
            m.PlayerRoundProjection.projection_run_id == run.id,
        )
    ).all()
    assert all(x == 0 for x in stored)  # the shared projections never change


def test_candidates_come_by_points_with_the_reason_they_cannot(session, setup):
    world, user, _, now = setup
    out = p(world, 4, 9)
    rows = calculator.candidates(session, user.id, now, [out], [], {}, "FWD")
    assert rows and all(r["position"] == "FWD" for r in rows)
    assert [r["points"] for r in rows] == sorted((r["points"] for r in rows), reverse=True)
    assert out not in {r["player_id"] for r in rows}
    assert not set(cw.squad_ids(world)) & {r["player_id"] for r in rows}
    club0 = {r["player_id"]: r["reason"] for r in rows if r["club"] == world.clubs[0].short_name}
    assert club0 and all(club0.values())  # a 7th of club 0, and over the budget too
    assert any(r["reason"] is None for r in rows)
    named = calculator.candidates(
        session, user.id, now, [out], [], {}, "FWD", q=world.clubs[5].short_name
    )
    assert named and all(r["club"] == world.clubs[5].short_name for r in named)


def test_ik_heb_dit_gedaan_makes_the_new_18_and_counts_the_subs(session, setup):
    world, user, _, now = setup
    out, inn = p(world, 4, 9), p(world, 5, 9)
    with pytest.raises(ValueError):
        calculator.record(session, user.id, now, [out], [])
    team = calculator.record(session, user.id, now, [out], [inn])
    roster = teams.current_roster(session, team.id)
    squad = teams.roster_players(session, roster.id)
    assert inn in squad and out not in squad and roster.source == "transfer"
    assert (team.golden_subs_used, team.golden_subs_used_round) == (1, 5)
    after = calculator.evaluate(session, user.id, now, [], [], {})
    assert after["subs_left"] == 1 and after["subs_used_known"]


def test_the_search_solves_on_the_guesses_for_the_next_round_only(session, setup):
    world, user, _, now = setup
    hurt = p(world, 0, 9)
    injure(session, world, hurt, now)
    _, now = cw.run_before(session, world, 5, hours=24)
    with pytest.raises(ValueError):
        calculator.start_search(session, user.id, now, {})  # nothing guessed: the advice
    search = calculator.start_search(session, user.id, now, {hurt: 7})
    assert calculator.start_search(session, user.id, now, {hurt: 7}).id == search.id
    calculator.run_search(session, search.id, now)
    assert search.status == "done" and search.result
    assert all(s["round"] == 5 for o in search.result for s in o["swaps"])
    got = calculator.evaluate(session, user.id, now, [], [], {hurt: 7})
    assert got["search"] == {"status": "done", "fresh": True}
    found = [c for c in got["compare"] if c["kind"] == "search"]
    assert found and all(c["fresh"] and c["loadable"] for c in found)
    other = calculator.evaluate(session, user.id, now, [], [], {hurt: 9})
    assert other["search"]["fresh"] is False
    assert calculator.forget_searches(session, now + timedelta(days=2)) == 1


def test_no_calculator_outside_the_locked_stretch(session):
    world = cw.build(session)
    user = cw.user(session)
    _, now = cw.run_before(session, world, 3)
    selection.set_squad(session, user.id, cw.squad_ids(world), now)
    with pytest.raises(calculator.NotAvailable, match="vanaf ronde 5"):
        calculator.evaluate(session, user.id, now, [], [], {})
