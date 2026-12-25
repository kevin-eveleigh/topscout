"""The weekly rebuild's API (slice 8): /api/week has a `rebuild` key in free rounds only
(R7), the writes check the revision (409 when stale, R11), costs and candidates on tap
(R8), "Alles overnemen", and "aanpassen" through the squad picker (R3)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from test_api_coach import shift_world_to_now, sign_in
from test_coach_rebuild import base_ids

from topscout.api import deps
from topscout.api.app import app
from topscout.coach import rebuild, selection
from topscout.core import models as m
from topscout.core.db import session_scope
from topscout.projections import live

import coach_world as cw


@pytest.fixture(autouse=True)
def _fresh_caches():
    rebuild.clear_caches()
    yield
    rebuild.clear_caches()


@pytest.fixture
def client(session):
    deps.reset_limits()
    session.commit()
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def world_at(session, next_round):
    w = cw.build(session, played_rounds=next_round - 1)
    shift_world_to_now(session, w, next_round=next_round)
    session.commit()
    return w


def with_team(client, world, next_round):
    uid = sign_in(client)
    with session_scope() as s:
        before = s.get(m.Round, world.rounds[next_round - 1].id).deadline_at - timedelta(hours=2)
        selection.set_squad(s, uid, base_ids(world), before)
        live._checked.clear()
        live.refresh(s, datetime.now(UTC), force=True)
    return uid


def test_a_locked_round_has_no_rebuild_key(session, client):
    world = world_at(session, 5)
    with_team(client, world, 5)
    week = client.get("/api/week").json()
    assert week["round"] == 5 and "rebuild" not in week
    assert client.get("/api/rebuild").status_code == 409


@pytest.mark.parametrize(
    ("round_no", "locks"), [(4, None), (5, {"first_round": 5, "last_round": 17}), (6, None)]
)
def test_only_the_locking_round_says_the_squad_locks(session, client, round_no, locks):
    """Round 22 in the second half: its deadline locks the squad (owner, 2026-12-25)."""
    world = world_at(session, round_no)
    with_team(client, world, round_no)
    assert client.get("/api/week").json().get("squad_locks") == locks


def test_a_free_round_has_the_rebuild(session, client):
    world = world_at(session, 4)
    with_team(client, world, 4)
    week = client.get("/api/week").json()
    rb = week["rebuild"]
    assert rb["round"] == 4 and rb["state"] == "ready", rb
    assert len(rb["players"]) == 18 and rb["summary"]["changes"] == len(rb["changes"])
    assert client.get("/api/rebuild").json()["revision"] == rb["revision"]


def test_choices_costs_and_a_stale_write(session, client):
    world = world_at(session, 4)
    with_team(client, world, 4)
    rb = client.get("/api/rebuild").json()
    star = max(rb["players"], key=lambda s: s["xp"])["player_id"]

    cost = client.get("/api/rebuild/cost", params={"player": star})
    assert cost.status_code == 200, cost.text
    assert cost.json()["in_free"] and cost.json()["include"]["points"] == 0

    res = client.post(
        "/api/rebuild/choice",
        json={"player_id": star, "choice": "block", "revision": rb["revision"]},
    )
    assert res.status_code == 200, res.text
    after = res.json()
    assert star not in {s["player_id"] for s in after["players"]}
    assert after["revision"] == rb["revision"] + 1

    stale = client.post(
        "/api/rebuild/choice",
        json={"player_id": star, "choice": "free", "revision": rb["revision"]},
    )
    assert stale.status_code == 409
    assert stale.json()["detail"] == {
        "message": "Bijgewerkt op een ander apparaat.",
        "code": "stale",
    }


def test_candidates_and_a_hand_pick(session, client):
    world = world_at(session, 4)
    with_team(client, world, 4)
    rb = client.get("/api/rebuild").json()
    tapped = next(s for s in rb["players"] if s["position"] == "MID")["player_id"]
    options = client.get("/api/rebuild/candidates", params={"player": tapped}).json()
    assert options and all(o["position"] == "MID" for o in options)
    res = client.post(
        "/api/rebuild/pick",
        json={"tapped": tapped, "pick": options[0]["player_id"], "revision": rb["revision"]},
    )
    assert res.status_code == 200, res.text
    squad = {s["player_id"] for s in res.json()["players"]}
    assert options[0]["player_id"] in squad and tapped not in squad


def test_ticks_and_adopting(session, client):
    world = world_at(session, 4)
    uid = with_team(client, world, 4)
    rb = client.get("/api/rebuild").json()
    step = rb["checklist"]["steps"][0]
    res = client.post(
        "/api/rebuild/tick",
        json={"out": step["out"]["player_id"], "in": step["in"]["player_id"], "done": True,
              "revision": rb["revision"]},
    )  # fmt: skip
    assert res.status_code == 200, res.text
    rb = res.json()
    assert rb["checklist"]["done"] == 1 and rb["checklist"]["steps"][0]["done"]

    squad = [s["player_id"] for s in rb["players"]]
    week = client.post("/api/rebuild/adopt", json={"revision": rb["revision"], "squad": squad})
    assert week.status_code == 200, week.text
    assert week.json()["rebuild"]["adopted"]["squad"] == sorted(squad)
    with session_scope() as s:
        roster = s.scalars(
            select(m.TeamRoster)
            .where(m.TeamRoster.user_id == uid)
            .order_by(m.TeamRoster.created_at.desc(), m.TeamRoster.id.desc())
        ).first()
        assert roster.source == "draft_commit"
    # The ticks stay after adopting.
    assert client.get("/api/rebuild").json()["checklist"]["done"] == 1

    stale = client.post("/api/rebuild/adopt", json={"revision": rb["revision"], "squad": squad})
    assert stale.status_code == 409


def test_aanpassen_sets_the_base(session, client):
    world = world_at(session, 4)
    with_team(client, world, 4)
    other = base_ids(world)
    other[-1] = world.players[(5, 11)].id
    res = client.post("/api/team/squad", json={"player_ids": other, "rebuild_base": True})
    assert res.status_code == 200, res.text
    assert res.json()["rebuild"]["base"]["corrected"]


def test_eruit_erin_and_the_match_pick(session, client):
    """W26, W27: Je 18 wijzigen after adopting; the rebuild carries its own match pick."""
    world = world_at(session, 4)
    with_team(client, world, 4)
    rb = client.get("/api/rebuild").json()
    assert "prediction" in rb
    squad = [s["player_id"] for s in rb["players"]]
    out = next(s for s in rb["players"] if s["position"] == "MID")["player_id"]
    assert client.get("/api/rebuild/swap", params={"out": out}).status_code == 409  # not adopted

    week = client.post("/api/rebuild/adopt", json={"revision": rb["revision"], "squad": squad})
    rb = week.json()["rebuild"]
    options = client.get("/api/rebuild/swap", params={"out": out}).json()
    inn = next(o for o in options if o["fits"])["player_id"]
    res = client.post("/api/rebuild/swap", json={"out": out, "in": inn, "revision": rb["revision"]})
    assert res.status_code == 200, res.text
    assert sorted(res.json()["rebuild"]["adopted"]["squad"]) == sorted((set(squad) - {out}) | {inn})
    back = {"out": inn, "in": out, "revision": rb["revision"]}
    stale = client.post("/api/rebuild/swap", json=back)
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "stale"
