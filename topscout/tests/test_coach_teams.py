"""A team that changes gets a fresh advice: every squad change commits its roster through
`teams.commit_roster`, which queues the re-solve, and the golden subs a user says are used
have one writer."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from topscout.coach import selection, teams

import coach_world as cw


def resolves(session, team_id: int) -> int:
    return session.scalar(
        text(
            "SELECT count(*) FROM procrastinate_jobs WHERE task_name = 'recommend_team' "
            "AND queue_name = 'solve' AND status = 'todo' AND args->>'team_id' = :team"
        ),
        {"team": str(team_id)},
    )


def test_a_squad_change_queues_one_re_solve(session):
    world = cw.build(session)
    user = cw.user(session)
    _, now = cw.run_before(session, world, 5)
    roster, created = selection.set_squad(session, user.id, cw.squad_ids(world), now)
    assert created and resolves(session, roster.team_id) == 1
    # The same squad again, or the hourly safety net: still one waiting job.
    selection.set_squad(session, user.id, cw.squad_ids(world), now)
    teams.queue_advice(session, roster.team_id)
    assert resolves(session, roster.team_id) == 1


def test_golden_subs_said_have_one_writer_within_the_halfs_allowance(session):
    world = cw.build(session)
    user = cw.user(session)
    _, now = cw.run_before(session, world, 5)
    selection.set_squad(session, user.id, cw.squad_ids(world), now)
    team = teams.team_for(session, user.id, world.season.id)
    rnd = world.rounds[5]
    allowed = teams.ruleset_for(session, team.season_id).half_for(rnd.number).golden_subs.count
    with pytest.raises(ValueError, match=f"Je hebt maar {allowed} gouden wissels"):
        teams.say_golden_subs_used(session, team, allowed + 1, rnd)
    teams.say_golden_subs_used(session, team, 1, rnd)
    assert (team.golden_subs_used, team.golden_subs_used_round) == (1, rnd.number)
    assert resolves(session, team.id) == 1
