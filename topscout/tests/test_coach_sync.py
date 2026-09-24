"""Team sync: parsing, idempotency, provisional before the deadline and locked after."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from topscout.coach import selection, sync, teams
from topscout.core import models as m

import coach_world as cw
import projection_world as pw


def slots(session, sel: m.RoundSelection) -> dict[int, str]:
    return dict(
        session.execute(
            select(m.RoundSelectionSlot.player_id, m.RoundSelectionSlot.role).where(
                m.RoundSelectionSlot.selection_id == sel.id
            )
        ).all()
    )


def count(session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


def test_a_sync_before_the_deadline_is_submitted_and_idempotent(session):
    world = cw.build(session)
    user = cw.user(session)
    before = pw.deadline(5) - timedelta(hours=3)
    body = cw.payload(world, 5)

    first = sync.apply(session, user.id, body, "bookmarklet", before)
    assert (first.round, first.status, first.roster_created, first.roles_known) == (
        5, "submitted", True, True,
    )  # fmt: skip
    again = sync.apply(session, user.id, {**body, "at": "later"}, "bookmarklet", before)
    assert again.duplicate and not again.roster_created and again.status == "submitted"
    assert count(session, m.TeamRoster) == 1
    assert count(session, m.TeamSync) == 1
    sel = session.scalar(select(m.RoundSelection))
    roles = slots(session, sel)
    assert sorted(list(roles.values()).count(r) for r in ("xi", "bench", "tribune")) == [3, 4, 11]
    xi = [p for p, r in roles.items() if r == "xi"]
    assert sel.captain_player_id == xi[-1] or sel.captain_player_id in xi


def test_the_same_lineup_after_the_deadline_locks_the_round(session):
    world = cw.build(session)
    user = cw.user(session)
    body = cw.payload(world, 5)
    sync.apply(session, user.id, body, "bookmarklet", pw.deadline(5) - timedelta(hours=3))
    after = sync.apply(session, user.id, body, "bookmarklet", pw.deadline(5) + timedelta(hours=12))
    assert after.status == "locked" and after.duplicate
    sel = session.scalar(select(m.RoundSelection))
    assert sel.status == "locked" and sel.locked_at is not None and sel.submitted_at is not None


def test_a_changed_lineup_replaces_the_provisional_one(session):
    world = cw.build(session)
    user = cw.user(session)
    ids = cw.squad_ids(world)
    now = pw.deadline(5) - timedelta(hours=5)
    sync.apply(session, user.id, cw.payload(world, 5), "bookmarklet", now)
    xi = [ids[1], *ids[2:6], *ids[7:10], *ids[13:16]]  # the other keeper starts
    res = sync.apply(session, user.id, cw.payload(world, 5, xi=xi), "bookmarklet", now)
    assert not res.duplicate and not res.roster_created
    sel = session.scalar(select(m.RoundSelection))
    assert slots(session, sel)[ids[1]] == "xi" and slots(session, sel)[ids[0]] != "xi"


def test_roles_that_contradict_the_formation_keep_only_the_squad(session):
    world = cw.build(session)
    user = cw.user(session)
    res = sync.apply(
        session, user.id, cw.payload(world, 5, formation="3-4-3"), "paste",
        pw.deadline(5) - timedelta(hours=5),
    )  # fmt: skip
    assert not res.roles_known and res.notes
    assert slots(session, session.scalar(select(m.RoundSelection))) == {}


def test_the_laravel_copy_format_is_accepted(session):
    world = cw.build(session)
    user = cw.user(session)
    ids = cw.squad_ids(world)
    body = {
        "version": 1,
        "marketRoundId": 5005,
        "marketRoundOrder": 5,
        "selectedTeamPlayerEnrichedIds": [cw.contract(p) for p in ids],
        "captainTeamPlayerEnrichedId": cw.contract(ids[-1]),
    }
    res = sync.apply(session, user.id, body, "paste", pw.deadline(5) - timedelta(hours=5))
    assert res.round == 5 and not res.roles_known
    assert session.scalar(select(m.RoundSelection)).captain_player_id == ids[-1]


def test_unknown_players_are_refused_and_recorded(session):
    world = cw.build(session)
    user = cw.user(session)
    body = cw.payload(world, 5)
    body["team"]["selectedTeamPlayerEnrichedIds"][0] = 1
    with pytest.raises(sync.SyncError, match="onbekend"):
        sync.apply(session, user.id, body, "bookmarklet", pw.deadline(5) - timedelta(hours=5))
    row = session.scalar(select(m.TeamSync))
    assert row.error and "onbekend" in row.error
    assert count(session, m.TeamRoster) == 0


def test_an_incomplete_squad_is_refused(session):
    world = cw.build(session)
    user = cw.user(session)
    body = cw.payload(world, 5)
    ids = body["team"]["selectedTeamPlayerEnrichedIds"]
    body["team"]["selectedTeamPlayerEnrichedIds"] = ids[:-1]
    body["week"]["players"] = body["week"]["players"][:-1]
    with pytest.raises(sync.SyncError, match="geen geldige selectie"):
        sync.apply(session, user.id, body, "bookmarklet", pw.deadline(5) - timedelta(hours=5))


def test_garbage_is_refused():
    with pytest.raises(sync.SyncError):
        sync.parse({"hello": "world"})
    with pytest.raises(sync.SyncError):
        sync.parse([1, 2])  # type: ignore[arg-type]


def test_the_prediction_is_read_from_scoritos_shape():
    assert sync._prediction({"homeScore": 2, "awayScore": 1, "matchId": 9}) == {
        "home": 2,
        "away": 1,
    }
    assert sync._prediction([{"prediction": {"homeTeamGoals": 0, "awayTeamGoals": 3}}]) == {
        "home": 0, "away": 3,
    }  # fmt: skip
    assert sync._prediction({"matchId": 9}) is None


def test_the_squad_picker_versions_the_roster_only_on_change(session):
    world = cw.build(session)
    user = cw.user(session)
    now = pw.deadline(5) - timedelta(days=2)
    ids = cw.squad_ids(world)
    roster, created = selection.set_squad(session, user.id, ids, now)
    assert created and roster.source == "manual" and roster.effective_round == 5
    _, again = selection.set_squad(session, user.id, list(reversed(ids)), now)
    assert not again
    with pytest.raises(sync.SyncError, match="precies 18"):
        selection.set_squad(session, user.id, ids[:17], now)
    team = teams.team_for(session, user.id, world.season.id)
    assert teams.roster_players(session, teams.current_roster(session, team.id).id) == sorted(ids)
