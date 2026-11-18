"""Scoring a round per user: the submission and the recommendation on official points,
the prediction separately, unconfirmed without a post-deadline sync."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import select

from topscout.coach import last_round, recommend, results, selection, sync, teams
from topscout.core import models as m

import coach_world as cw
import projection_world as pw


def play_round(session, world, n):
    """Round n is played: every club's XI scores by the world's fixed rule."""
    for f in world.fixtures[n]:
        h = next(i for i, c in enumerate(world.clubs) if c.id == f.home_club_id)
        a = next(i for i, c in enumerate(world.clubs) if c.id == f.away_club_id)
        gh, ga = pw.score(h, a)
        f.status, f.home_score, f.away_score = "played", gh, ga
        session.flush()
        for club_i, gf, gag in ((h, gh, ga), (a, ga, gh)):
            pw.add_appearances(session, world, f, club_i, gf, gag)
    session.flush()


def points_of(session, world, n) -> dict[int, int]:
    return results.round_points(session, world.rounds[n])


def test_submission_and_recommendation_are_scored_on_official_points(session):
    world = cw.build(session)
    user = cw.user(session)
    run, now = cw.run_before(session, world, 5)
    selection.set_squad(session, user.id, cw.squad_ids(world), now)
    team = teams.team_for(session, user.id, world.season.id)
    rec = recommend.recommend(session, team, world.rounds[5], run, now)
    motw = world.fixtures[5][0]
    motw.scorito_match_id = 91
    world.rounds[5].scorito_match_of_week_id = 91
    body = cw.payload(world, 5, prediction={"homeScore": 9, "awayScore": 9})
    sync.apply(session, user.id, body, "bookmarklet", now)  # provisional
    sync.apply(session, user.id, body, "bookmarklet", pw.deadline(5) + timedelta(hours=1))
    play_round(session, world, 5)
    after = pw.deadline(5) + timedelta(days=4)
    assert results.score_recent(session, after) == 1

    sel = session.scalar(select(m.RoundSelection))
    assert sel.status == "scored" and not sel.unconfirmed
    pts = points_of(session, world, 5)
    S = m.RoundSelectionSlot
    slots = dict(session.execute(select(S.player_id, S.role).where(S.selection_id == sel.id)).all())
    xi = [p for p, r in slots.items() if r == "xi"]
    bench = [p for p, r in slots.items() if r == "bench"]
    expected = sum(pts.get(p, 0) for p in xi) + Decimal("0.5") * sum(pts.get(p, 0) for p in bench)
    expected += pts.get(sel.captain_player_id, 0)  # x2 in round 5
    assert sel.points_actual == expected
    assert sel.prediction_points == 0  # 9-9 was never going to happen
    rec_expected = sum(pts.get(p, 0) for p in rec.starters)
    rec_expected += Decimal("0.5") * sum(pts.get(p, 0) for p in rec.bench)
    rec_expected += pts.get(rec.captain_player_id, 0)
    assert sel.recommended_points == rec_expected
    assert sel.recommendation_id == rec.id
    # The advice, player by player: what each counted adds up to its score.
    advice = last_round.past_advice(session, team, sel, world.rounds[5])
    lines = advice["players"]
    assert {p["player_id"] for p in lines} == {*rec.starters, *rec.bench}
    assert sum(p["points"] for p in lines) == rec_expected
    (captain,) = [p for p in lines if p["captain"]]
    assert captain["points"] == 2 * pts.get(rec.captain_player_id, 0)
    assert [p["role"] for p in lines] == ["xi"] * len(rec.starters) + ["bench"] * len(rec.bench)
    assert advice["score"] == [motw.home_score, motw.away_score]


def test_without_a_post_deadline_sync_the_round_is_unconfirmed(session):
    world = cw.build(session)
    user = cw.user(session)
    _, now = cw.run_before(session, world, 5)
    sync.apply(session, user.id, cw.payload(world, 5), "bookmarklet", now)
    play_round(session, world, 5)
    results.score_recent(session, pw.deadline(5) + timedelta(days=4))
    sel = session.scalar(select(m.RoundSelection))
    assert sel.status == "scored" and sel.unconfirmed and sel.points_actual is not None


def test_a_round_still_being_played_is_scored_but_not_final(session):
    world = cw.build(session)
    user = cw.user(session)
    _, now = cw.run_before(session, world, 5)
    sync.apply(session, user.id, cw.payload(world, 5), "bookmarklet", now)
    results.score_recent(session, pw.deadline(5) + timedelta(hours=2))
    sel = session.scalar(select(m.RoundSelection))
    assert sel.status == "submitted" and sel.points_actual == 0 and sel.scored_at is None


def test_past_advice_waits_for_the_matches_still_to_play(session):
    world = cw.build(session)
    user = cw.user(session)
    run, now = cw.run_before(session, world, 5)
    selection.set_squad(session, user.id, cw.squad_ids(world), now)
    team = teams.team_for(session, user.id, world.season.id)
    recommend.recommend(session, team, world.rounds[5], run, now)
    results.score_recent(session, pw.deadline(5) + timedelta(hours=2))
    sel = session.scalar(select(m.RoundSelection))
    advice = last_round.past_advice(session, team, sel, world.rounds[5])
    assert advice["players"] and all(p["points"] is None for p in advice["players"])
    assert advice["score"] is None and advice["prediction_points"] is None


def test_the_past_prediction_scores_on_the_live_score(session):
    world = cw.build(session)
    user = cw.user(session)
    run, now = cw.run_before(session, world, 5)
    selection.set_squad(session, user.id, cw.squad_ids(world), now)
    team = teams.team_for(session, user.id, world.season.id)
    motw = world.fixtures[5][0]
    motw.scorito_match_id = 91
    world.rounds[5].scorito_match_of_week_id = 91
    rec = recommend.recommend(session, team, world.rounds[5], run, now)
    results.score_recent(session, pw.deadline(5) + timedelta(hours=2))
    sel = session.scalar(select(m.RoundSelection))
    toto, extra = results.prediction_points_for(teams.ruleset_for(session, world.season.id))
    home, away = rec.prediction["home"], rec.prediction["away"]

    motw.status, motw.home_score, motw.away_score = "live", home, away  # exact, so far
    advice = last_round.past_advice(session, team, sel, world.rounds[5])
    assert advice["live"] and advice["score"] == [home, away]
    assert advice["prediction_points"] == toto + extra
    assert sel.recommended_prediction_points is None  # nothing stored until it is played

    motw.status = "played"
    advice = last_round.past_advice(session, team, sel, world.rounds[5])
    assert not advice["live"] and advice["prediction_points"] == toto + extra


def test_the_prediction_scores_toto_and_exact():
    f = m.Fixture(status="played", home_score=2, away_score=1)
    assert results.prediction_score({"home": 2, "away": 1}, f, 64, 64) == 128
    assert results.prediction_score({"home": 3, "away": 0}, f, 64, 64) == 64
    assert results.prediction_score({"home": 1, "away": 1}, f, 64, 64) == 0
    assert results.prediction_score(None, f, 64, 64) is None
    assert (
        results.prediction_score({"home": 2, "away": 1}, m.Fixture(status="scheduled"), 64, 64)
        is None
    )


def test_a_played_round_is_done_without_any_sync(session):
    """Nobody syncs after the deadline: the selection stays `recommended`, but once every
    match is played the week page shows the round as the previous one, not the current."""
    world = cw.build(session)
    user = cw.user(session)
    run, now = cw.run_before(session, world, 5)
    selection.set_squad(session, user.id, cw.squad_ids(world), now)
    team = teams.team_for(session, user.id, world.season.id)
    recommend.recommend(session, team, world.rounds[5], run, now)
    during = pw.deadline(5) + timedelta(hours=2)
    results.score_recent(session, during)
    assert last_round.view(session, team, during)["done"] is False
    play_round(session, world, 5)
    after = pw.deadline(5) + timedelta(days=4)
    results.score_recent(session, after)
    last = last_round.view(session, team, after)
    assert last["status"] == "recommended" and last["done"] is True
    assert last["recommended_points"] is not None
