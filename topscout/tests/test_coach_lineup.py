"""What the user fielded, told by hand (owner, 2026-10-26): "Advies gebruikt", an own
lineup checked against the 18 and the ruleset, scored next to the advice, unknown when
nothing was entered, and the season's rounds side by side."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select
from test_coach_results import play_round

from topscout.coach import (
    last_round,
    lineup,
    recommend,
    results,
    round_selection,
    selection,
    sync,
    teams,
    week,
)
from topscout.core import models as m
from topscout.notify import captain as captaincy

import coach_world as cw
import projection_world as pw


def advised(session, round_no=5):
    world = cw.build(session)
    user = cw.user(session)
    run, now = cw.run_before(session, world, round_no)
    selection.set_squad(session, user.id, cw.squad_ids(world), now)
    team = teams.team_for(session, user.id, world.season.id)
    rnd = world.rounds[round_no]
    rec = recommend.recommend(session, team, rnd, run, now)
    assert rec.status == "ok"
    return world, user, team, rnd, rec, now


def swap_same_position(session, rec, rnd):
    listings = teams.listings_for(
        session, rnd.season_id, [*rec.starters, *rec.bench], rnd.deadline_at
    )
    for b in rec.bench:
        for x in rec.starters:
            if listings[b].position == listings[x].position and x != rec.captain_player_id:
                xi = [b if p == x else p for p in rec.starters]
                bench = [x if p == b else p for p in rec.bench]
                return xi, bench, b, x
    raise AssertionError("no same-position swap in this advice")


def test_advice_used_is_the_advice_as_an_entry(session):
    _, user, team, rnd, rec, now = advised(session)
    sel = lineup.use_advice(session, team, rnd, now)
    assert sel.source == "manual" and sel.status == "submitted" and sel.locked_at is None
    roles = round_selection.roles(session, sel)
    assert (
        roles == round_selection.advice_roles(rec)
        and sel.captain_player_id == rec.captain_player_id
    )
    cmp = lineup.compare(session, rnd, team.season_id, sel, rec, points=False)
    assert cmp == {"same": True, "players": [], "prediction": None}
    view = week.week_view(session, user.id, now)
    assert view["selection"]["matches_recommendation"] is True
    assert view["selection"]["advice_changed"] is False


def test_an_own_lineup_shows_its_differences(session):
    _, user, team, rnd, rec, now = advised(session)
    xi, bench, came_in, went_out = swap_same_position(session, rec, rnd)
    captain = next(p for p in xi if p != rec.captain_player_id)
    lineup.save(session, team, rnd, xi, bench, captain, None, now)
    view = week.week_view(session, user.id, now)
    diff = view["selection"]["differences"]
    assert view["selection"]["matches_recommendation"] is False
    by_id = {p["player_id"]: p for p in diff["players"]}
    assert by_id[came_in]["role"] == "xi" and by_id[came_in]["advice_role"] == "bench"
    assert by_id[went_out]["role"] == "bench" and by_id[went_out]["advice_role"] == "xi"
    assert by_id[captain]["captain"] and not by_id[captain]["advice_captain"]
    assert by_id[rec.captain_player_id]["advice_captain"]
    assert all(p["name"] != "?" for p in diff["players"])


def test_an_own_lineup_this_round_is_scored_on_expected_points(session):
    _, user, team, rnd, rec, now = advised(session)
    xi, bench, came_in, went_out = swap_same_position(session, rec, rnd)
    lineup.save(session, team, rnd, xi, bench, rec.captain_player_id, None, now)
    diff = week.week_view(session, user.id, now)["selection"]["differences"]
    xp = {int(k): d["xp"] for k, d in rec.detail["players"].items()}
    by_id = {p["player_id"]: p for p in diff["players"]}
    rules = teams.ruleset_for(session, rnd.season_id)
    half = float(rules.bench_weight)
    assert by_id[came_in]["expected"] == round(xp[came_in], 1)
    assert by_id[came_in]["advice_expected"] == round(xp[came_in] * half, 1)
    assert by_id[went_out]["expected"] == round(xp[went_out] * half, 1)
    assert by_id[went_out]["advice_expected"] == round(xp[went_out], 1)
    # The totals differ by exactly the differing players; the advice is the better one.
    gap = sum(p["expected"] - p["advice_expected"] for p in diff["players"])
    assert diff["expected"]["mine"] - diff["expected"]["advice"] == pytest.approx(gap, abs=0.2)
    assert diff["expected"]["mine"] <= diff["expected"]["advice"]


def test_an_own_prediction_this_round_has_its_expected_points(session):
    world, user, team, rnd, rec, now = advised(session)
    world.fixtures[5][0].scorito_match_id = 91
    rnd.scorito_match_of_week_id = 91
    session.flush()
    run = session.get(m.ProjectionRun, rec.projection_run_id)
    rec = recommend.recommend(session, team, rnd, run, now)
    assert rec.prediction and rec.prediction.get("rates")
    lineup.save(session, team, rnd, rec.starters, rec.bench, rec.captain_player_id,
                {"home": 7, "away": 7}, now)  # fmt: skip
    diff = week.week_view(session, user.id, now)["selection"]["differences"]
    pred = diff["prediction"]
    # The advice's pick is the one with the most expected points (engine.prediction).
    assert pred["advice_expected"] == pytest.approx(rec.prediction["expected_points"], abs=0.1)
    assert 0 <= pred["expected"] < pred["advice_expected"]
    gap = pred["expected"] - pred["advice_expected"]
    assert diff["expected"]["mine"] - diff["expected"]["advice"] == pytest.approx(gap, abs=0.2)


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda xi, bench, extra: (xi[:-1], bench), "basisspelers"),
        (lambda xi, bench, extra: (xi, [*bench[:-1], xi[0]]), "twee keer"),
        (lambda xi, bench, extra: ([*xi[:-1], extra], bench), "niet in je selectie"),
    ],
)
def test_an_entry_is_checked_against_the_18_and_the_rules(session, change, message):
    world, _, team, rnd, rec, now = advised(session)
    outsider = next(p.id for k, p in world.players.items() if k not in cw.SQUAD)
    xi, bench = change(list(rec.starters), list(rec.bench), outsider)
    with pytest.raises(lineup.LineupError, match=message):
        lineup.save(session, team, rnd, xi, bench, xi[0], None, now)


def test_the_formation_and_the_captain_are_checked(session):
    _, _, team, rnd, rec, now = advised(session)
    listings = teams.listings_for(session, rnd.season_id, round_selection.advice_roles(rec), now)
    keeper_out = next(p for p in rec.tribune + rec.bench if listings[p].position == "GK")
    field = next(p for p in rec.starters if listings[p].position != "GK")
    xi = [keeper_out if p == field else p for p in rec.starters]  # two keepers
    bench = [field if p == keeper_out else p for p in rec.bench]
    if keeper_out in rec.tribune:
        bench = list(rec.bench)
    with pytest.raises(lineup.LineupError, match="formatie"):
        lineup.save(session, team, rnd, xi, bench, rec.starters[0], None, now)
    with pytest.raises(lineup.LineupError, match="kapitein"):
        lineup.save(session, team, rnd, rec.starters, rec.bench, rec.bench[0], None, now)


def test_an_entry_after_the_deadline_is_scored_at_once_and_never_unconfirmed(session):
    world, _, team, rnd, rec, _ = advised(session)
    play_round(session, world, 5)
    after = pw.deadline(5) + timedelta(days=4)
    xi, bench, came_in, went_out = swap_same_position(session, rec, rnd)
    sel = lineup.save(session, team, rnd, xi, bench, rec.captain_player_id, None, after)
    assert sel.status == "scored" and not sel.unconfirmed  # no score_recent needed
    pts = results.round_points(session, rnd)
    assert (
        sel.points_actual - sel.recommended_points
        == (pts.get(came_in, 0) - pts.get(went_out, 0)) / 2
    )  # one swapped between XI (100%) and bench (50%)
    last = last_round.view(session, team, after)
    assert last["entered"] and last["source"] == "manual"
    a, _ = sorted(last["differences"]["players"], key=lambda p: p["role"] != "xi")
    assert a["player_id"] == came_in and a["points"] == pts.get(came_in, 0)
    assert a["advice_points"] == pts.get(came_in, 0) / 2


def test_nothing_entered_is_unknown_not_the_advice(session):
    world, _, team, rnd, _, _ = advised(session)
    play_round(session, world, 5)
    after = pw.deadline(5) + timedelta(days=4)
    results.score_recent(session, after)
    hist = lineup.history(session, team, after)
    (row,) = [r for r in hist["rounds"] if r["round"] == 5]
    assert not row["entered"] and row["points"] is None and row["advice_points"] is not None
    assert hist["compared"] == 0 and hist["points"] is None
    lineup.use_advice(session, team, rnd, after)
    hist = lineup.history(session, team, after)
    (row,) = [r for r in hist["rounds"] if r["round"] == 5]
    assert row["entered"] and row["same_as_advice"] and row["points"] == row["advice_points"]
    assert hist["compared"] == 1 and hist["advice_used"] == 1


def test_clearing_goes_back_to_nothing_entered(session):
    world, _, team, rnd, _, _ = advised(session)
    play_round(session, world, 5)
    after = pw.deadline(5) + timedelta(days=4)
    sel = lineup.use_advice(session, team, rnd, after)
    assert sel.points_actual is not None
    lineup.clear(session, team, rnd, after)
    assert sel.status == "recommended" and sel.source is None and sel.points_actual is None
    assert round_selection.roles(session, sel) == {}
    assert sel.recommended_points is not None  # the advice keeps its score


def test_a_newer_advice_after_the_entry_is_flagged(session):
    _, user, team, rnd, rec, now = advised(session)
    lineup.use_advice(session, team, rnd, now)
    later = now + timedelta(hours=6)
    # A new advice (a news item moved a player), as the solve worker would write it.
    xi, bench = swap_same_position(session, rec, rnd)[:2]
    cols = {c.key: getattr(rec, c.key) for c in m.Recommendation.__table__.columns if c.key != "id"}
    newer = m.Recommendation(**{**cols, "starters": xi, "bench": bench, "answer_hash": "x",
                                "created_at": later, "checked_at": later})  # fmt: skip
    session.add(newer)
    session.flush()
    round_selection.of(session, team.id, rnd.id).recommendation_id = newer.id
    session.flush()
    view = week.week_view(session, user.id, later)
    assert view["selection"]["advice_changed"] is True


def test_a_sync_after_an_entry_wins(session):
    world, user, team, rnd, _, now = advised(session)
    lineup.use_advice(session, team, rnd, now)
    sync.apply(session, user.id, cw.payload(world, 5), "bookmarklet", now + timedelta(hours=1))
    sel = round_selection.of(session, team.id, rnd.id)
    assert sel.source == "sync"


def test_the_captain_alert_checks_the_entered_captain(session):
    _, _, team, rnd, rec, now = advised(session)
    xi = list(rec.starters)
    captain = next(p for p in xi if p != rec.captain_player_id)
    lineup.save(session, team, rnd, xi, list(rec.bench), captain, None, now)
    ck = captaincy.checked(session, team, rnd)
    assert ck.source == "manual" and ck.player_id == captain


def test_only_rounds_up_to_the_next_can_be_entered(session):
    _, user, team, rnd, _, now = advised(session)
    assert lineup.round_of(session, user.id, 5, now) == (team, rnd)
    assert lineup.round_of(session, user.id, 3, now) is not None
    assert lineup.round_of(session, user.id, 6, now) is None
    assert lineup.round_of(session, user.id, 99, now) is None
    assert session.scalar(select(m.RoundSelection).where(m.RoundSelection.round_id == rnd.id))


def test_an_own_prediction_is_a_difference(session):
    world, _, team, rnd, rec, now = advised(session)
    world.fixtures[5][0].scorito_match_id = 91
    rnd.scorito_match_of_week_id = 91
    session.flush()
    sel = lineup.save(session, team, rnd, rec.starters, rec.bench, rec.captain_player_id,
                      {"home": 7, "away": 7}, now)  # fmt: skip
    cmp = lineup.compare(session, rnd, team.season_id, sel, rec, points=False)
    assert not cmp["same"] and cmp["players"] == []
    assert cmp["prediction"]["mine"] == {"home": 7, "away": 7}


def test_the_editor_shows_what_deze_week_shows_on_a_shirt(session):
    _, _, team, rnd, rec, now = advised(session)
    view = week.lineup_view(session, team, rnd, now)
    by_id = {p["player_id"]: p for p in view["players"]}
    starter = by_id[rec.starters[0]]
    assert starter["xp"] is not None and 0 <= starter["p_start"] <= 1
    assert starter["fixtures"] and {"opponent", "home"} <= set(starter["fixtures"][0])
    assert starter["vs_normal"] is None or starter["vs_normal"] > -1
