"""The co-coach API (critical paths 1 and 2, server side): sync through the session and
through an import token (CORS for scorito.com only), the week view with its
recommendation, "use recommendation", the squad picker, and settings."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text, update

from topscout.api import coach as coach_api
from topscout.api import deps
from topscout.api.app import app
from topscout.coach import recommend, teams
from topscout.core import auth
from topscout.core import models as m
from topscout.core.db import session_scope

import coach_world as cw
import projection_world as pw

NOW = datetime.now(UTC).replace(microsecond=0)


def shift_world_to_now(session, world, next_round=5):
    """Move the synthetic season so that round `next_round`'s deadline is 2 days ahead of
    the real clock (the API reads the wall clock)."""
    delta = (NOW + timedelta(days=2)) - pw.deadline(next_round)
    for r in world.rounds.values():
        r.deadline_at = r.deadline_at + delta
    for fixtures in world.fixtures.values():
        for f in fixtures:
            f.kickoff_at = f.kickoff_at + delta
    session.execute(update(m.MarketListing).values(valid_from=m.MarketListing.valid_from + delta))
    session.flush()
    return delta


@pytest.fixture
def world(session):
    w = cw.build(session)
    shift_world_to_now(session, w)
    session.commit()
    return w


@pytest.fixture
def client(session):
    deps.reset_limits()
    session.commit()
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def sign_in(client, email="vriend@example.nl") -> int:
    with session_scope() as s:
        user = s.scalar(select(m.AppUser).where(m.AppUser.email == email)) or auth.create_user(
            s, email
        )
        token = auth.start_session(s, user)
        uid = user.id
    client.cookies.set(deps.COOKIE, token)
    return uid


def recommend_now(user_id: int):
    """What the solve worker does after a sync: the recommendation from the latest run."""
    from topscout.projections import live

    with session_scope() as s:
        live._checked.clear()
        run = live.refresh(s, datetime.now(UTC), force=True)
        team = s.scalar(select(m.Team).where(m.Team.user_id == user_id))
        rnd = teams.next_round(s, datetime.now(UTC))
        return recommend.recommend(s, team, rnd, run, datetime.now(UTC)).id


def test_the_friend_onboarding_path(client, world):
    """Critical path 1: signed in -> sync (the web app posts the fragment payload) ->
    a recommendation job is queued -> This week shows the advice."""
    uid = sign_in(client)
    week = client.get("/api/week").json()
    assert week["round"] == 5 and not week["has_team"] and week["recommendation"] is None

    res = client.post("/api/sync", json={"payload": cw.payload(world, 5), "via": "bookmarklet"})
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "submitted" and res.json()["roles_known"]
    with session_scope() as s:  # the team exists and a solve job waits for it
        team = s.scalar(select(m.Team.id).where(m.Team.user_id == uid))
        queued = s.scalar(
            text(
                "SELECT count(*) FROM procrastinate_jobs WHERE task_name = 'recommend_team' "
                "AND queue_name = 'solve' AND status = 'todo'"
            )
        )
    assert team and queued == 1

    rec_id = recommend_now(uid)
    week = client.get("/api/week").json()
    rec = week["recommendation"]
    assert rec["id"] == rec_id and rec["changed_since_seen"]
    assert sum(p["role"] == "xi" for p in rec["players"]) == 11
    assert sum(p["captain"] for p in rec["players"]) == 1
    assert week["selection"]["status"] == "submitted"

    assert client.post("/api/week/seen", json={"recommendation_id": rec_id}).status_code == 204
    assert not client.get("/api/week").json()["recommendation"]["changed_since_seen"]


def test_a_players_line_says_what_the_page_shows(client, world):
    """What a club's lineup said and the match against his normal one come ready from the
    server (the page parsed and recomputed them before), the same ± as in the editor."""
    uid = sign_in(client)
    client.post("/api/sync", json={"payload": cw.payload(world, 5), "via": "bookmarklet"})
    rec_id = recommend_now(uid)
    with session_scope() as s:  # a confirmed lineup put one starter on the bench
        rec = s.get(m.Recommendation, rec_id)
        benched = rec.starters[0]
        players = {**rec.detail["players"]}
        players[str(benched)] = {**players[str(benched)], "lineup": ["confirmed:bench"]}
        rec.detail = {**rec.detail, "players": players}

    lines = {p["player_id"]: p for p in client.get("/api/week").json()["recommendation"]["players"]}
    assert lines[benched]["lineup_notes"] == [{"kind": "confirmed", "role": "bench"}]
    assert all(p["lineup_notes"] == [] for pid, p in lines.items() if pid != benched)
    assert "lineup" not in lines[benched]

    editor = {p["player_id"]: p for p in client.get("/api/rounds/5/lineup").json()["players"]}
    shown = [p for p in lines.values() if p["breakdown"]]
    assert len(shown) >= 10
    for p in shown:
        b = p["breakdown"]
        assert "normal_start" not in b
        assert p["vs_normal"] is not None and p["vs_normal"] > -1
        assert p["vs_normal"] == editor[p["player_id"]]["vs_normal"]


def test_what_you_fielded(client, world):
    """ "Advies gebruikt", an own lineup, a refused one, the rounds page and "Wissen"."""
    uid = sign_in(client)
    client.post("/api/sync", json={"payload": cw.payload(world, 5), "via": "bookmarklet"})
    recommend_now(uid)
    entry = client.post("/api/rounds/5/lineup/advice")
    assert entry.status_code == 200, entry.text
    body = entry.json()
    assert body["entered"] and body["source"] == "manual" and body["differences"]["same"]
    assert len(body["players"]) == 18 and not body["deadline_passed"]
    week = client.get("/api/week").json()
    assert week["selection"]["source"] == "manual" and week["selection"]["matches_recommendation"]

    xi = [p["player_id"] for p in body["players"] if p["role"] == "xi"]
    bench = [p["player_id"] for p in body["players"] if p["role"] == "bench"]
    other = next(
        p for p in xi if not any(q["captain"] and q["player_id"] == p for q in body["players"])
    )
    res = client.put(
        "/api/rounds/5/lineup",
        json={
            "xi": xi,
            "bench": bench,
            "captain_player_id": other,
            "prediction": {"home": 3, "away": 3},
        },
    )
    assert res.status_code == 200, res.text
    diff = res.json()["differences"]
    assert not diff["same"] and diff["prediction"] is None  # no match of the week here
    assert {p["player_id"] for p in diff["players"] if p["captain"]} == {other}

    bad = client.put(
        "/api/rounds/5/lineup", json={"xi": xi[:10], "bench": bench, "captain_player_id": other}
    )
    assert bad.status_code == 422 and "basisspelers" in bad.json()["detail"]
    assert client.get("/api/rounds/6/lineup").status_code == 404  # after the next round

    rounds = client.get("/api/rounds").json()
    assert rounds["season"] and rounds["compared"] == 0
    assert all(not r["entered"] for r in rounds["rounds"])  # rounds 1-4: nothing entered

    assert client.delete("/api/rounds/5/lineup").status_code == 204
    assert not client.get("/api/rounds/5/lineup").json()["entered"]


def test_someone_elses_recommendation_is_not_theirs_to_mark(client, world):
    uid = sign_in(client, "a@example.nl")
    client.post("/api/team/squad", json={"player_ids": cw.squad_ids(world)})
    rec_id = recommend_now(uid)
    sign_in(client, "b@example.nl")
    assert client.post("/api/week/seen", json={"recommendation_id": rec_id}).status_code == 404


def test_a_bad_sync_is_refused_with_a_reason_and_recorded(client, world):
    sign_in(client)
    body = cw.payload(world, 5)
    body["team"]["selectedTeamPlayerEnrichedIds"][0] = 1
    res = client.post("/api/sync", json={"payload": body})
    assert res.status_code == 422 and "onbekend" in res.json()["detail"]
    with session_scope() as s:
        assert s.scalar(select(m.TeamSync)).error


def test_the_import_token_route(client, world):
    uid = sign_in(client)
    token = client.post("/api/settings/import-token").json()["token"]
    client.cookies.clear()
    scorito = {"Origin": "https://www.scorito.com"}

    pre = client.options(
        "/api/import", headers={**scorito, "Access-Control-Request-Method": "POST"}
    )
    assert pre.headers["access-control-allow-origin"] == "https://www.scorito.com"
    evil = client.options("/api/import", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in evil.headers

    res = client.post("/api/import", json=cw.payload(world, 5),
                      headers={**scorito, "Authorization": f"Bearer {token}"})  # fmt: skip
    assert res.status_code == 200, res.text
    assert res.headers["access-control-allow-origin"] == "https://www.scorito.com"
    with session_scope() as s:
        assert s.scalar(select(m.TeamSync.user_id)) == uid

    assert client.post("/api/import", json={}, headers=scorito).status_code == 401
    evil_post = {"Origin": "https://evil.example", "Authorization": f"Bearer {token}"}
    bad = client.post("/api/import", json=cw.payload(world, 5), headers=evil_post)
    assert bad.status_code == 403
    # The import token opens nothing else.
    client.cookies.set(deps.COOKIE, token)
    assert client.get("/api/week").status_code == 401


def test_a_revoked_import_token_stops_working(client, world):
    sign_in(client)
    token = client.post("/api/settings/import-token").json()["token"]
    assert client.delete("/api/settings/import-token").status_code == 204
    res = client.post("/api/import", json=cw.payload(world, 5),
                      headers={"Authorization": f"Bearer {token}"})  # fmt: skip
    assert res.status_code == 401


def test_the_player_search_and_the_ruleset(client, world):
    sign_in(client)
    found = client.get("/api/players", params={"q": "p0-", "position": "GK"}).json()
    assert found and all(p["position"] == "GK" and p["name"].startswith("P0-") for p in found)
    # The picker loads the whole market at once: every position, with the club's name.
    market = client.get("/api/players").json()
    by_position = sum(len(client.get("/api/players", params={"position": pos}).json())
                      for pos in ("GK", "DEF", "MID", "FWD"))  # fmt: skip
    assert len(market) == by_position and all(p["club_name"] for p in market)
    rules = client.get("/api/ruleset").json()
    assert rules["positions"] == {"GK": 2, "DEF": 5, "MID": 6, "FWD": 5}
    assert rules["formation"]["DEF"] == [3, 5] and rules["super_captain_rounds"] == [11, 17, 26, 34]


def test_settings_prefs_and_the_telegram_link(client, world, monkeypatch):
    sign_in(client)
    s = client.get("/api/settings").json()
    assert s["prefs"]["nudge"] and not s["telegram_linked"] and not s["has_import_token"]
    assert s["prefs"]["email"] is False and client.get("/api/me").json()["email_reminders"] is False
    s = client.put("/api/settings/prefs", json={**s["prefs"], "nudge": False}).json()
    assert s["prefs"]["nudge"] is False
    s = client.put("/api/settings/prefs", json={**s["prefs"], "email": True}).json()
    assert s["prefs"]["email"] is True and client.get("/api/me").json()["email_reminders"] is True
    assert client.post("/api/settings/telegram").status_code == 503  # no bot configured
    from topscout.settings import settings

    monkeypatch.setattr(settings(), "telegram_bot_username", "TopScoutBot")
    link = client.post("/api/settings/telegram").json()
    assert link["url"].startswith("https://t.me/TopScoutBot?start=")


def test_the_telegram_prompt_can_be_dismissed(client, world):
    sign_in(client)
    assert client.get("/api/me").json()["telegram_prompt_dismissed"] is False
    assert client.post("/api/settings/telegram/dismiss").status_code == 204
    assert client.get("/api/me").json()["telegram_prompt_dismissed"] is True


def test_the_golden_subs_a_user_says_they_used(client, world):
    uid = sign_in(client)
    assert client.put("/api/team/golden-subs", json={"used": 1}).status_code == 404  # no team
    client.post("/api/team/squad", json={"player_ids": cw.squad_ids(world)})
    assert client.put("/api/team/golden-subs", json={"used": 3}).status_code == 422
    assert client.put("/api/team/golden-subs", json={"used": -1}).status_code == 422
    assert client.put("/api/team/golden-subs", json={"used": 1}).status_code == 200
    with session_scope() as s:
        team = s.scalar(select(m.Team).where(m.Team.user_id == uid))
        assert (team.golden_subs_used, team.golden_subs_used_round) == (1, 5)


def test_the_golden_sub_calculator(client, world):
    """Wissel doorrekenen: a plan, its candidates, a search, and "Ik heb dit gedaan"."""
    from topscout.projections import live

    uid = sign_in(client)
    assert client.post("/api/team/golden-subs/plan", json={}).status_code == 409  # no team
    client.post("/api/team/squad", json={"player_ids": cw.squad_ids(world)})
    with session_scope() as s:
        live._checked.clear()
        live.refresh(s, datetime.now(UTC), force=True)
    out, inn = world.players[(4, 9)].id, world.players[(5, 9)].id
    plan = client.post("/api/team/golden-subs/plan", json={"outs": [out], "ins": []}).json()
    assert plan["open"] == {"FWD": 1} and plan["gain_points"] is None and plan["subs_left"] == 2
    found = client.post(
        "/api/team/golden-subs/candidates", json={"outs": [out], "position": "FWD"}
    ).json()
    assert inn in {c["player_id"] for c in found}
    plan = client.post("/api/team/golden-subs/plan", json={"outs": [out], "ins": [inn]}).json()
    assert plan["complete"] and plan["issues"] == [] and plan["gain_points"] is not None
    # Nothing guessed: no search (it would repeat the advice).
    assert client.post("/api/team/golden-subs/search", json={"returns": {}}).status_code == 422
    week = client.post("/api/team/golden-subs/done", json={"outs": [out], "ins": [inn]})
    assert week.status_code == 200
    with session_scope() as s:
        team = s.scalar(select(m.Team).where(m.Team.user_id == uid))
        squad = teams.roster_players(s, teams.current_roster(s, team.id).id)
        assert inn in squad and out not in squad and team.golden_subs_used == 1
    again = client.post("/api/team/golden-subs/done", json={"outs": [out], "ins": [inn]})
    assert again.status_code == 422  # he is no longer in the squad


def test_me_shows_the_owners_invite_code(client, world):
    uid = sign_in(client, "owner@example.nl")
    with session_scope() as s:
        s.get(m.AppUser, uid).is_owner = True
        lg = m.League(name="Vrienden", invite_code="code123456", owner_user_id=uid)
        s.add(lg)
        s.flush()
        s.add(m.LeagueMember(league_id=lg.id, user_id=uid))
    me = client.get("/api/me").json()
    assert me["is_owner"] and me["invite_code"] == "code123456" and me["league"] == "Vrienden"


def test_coach_routes_need_a_session(client):
    for method, path in [("get", "/api/week"), ("get", "/api/me"), ("get", "/api/settings"),
                         ("post", "/api/sync"), ("get", "/api/players"),
                         ("post", "/api/settings/import-token"), ("get", "/api/rounds"),
                         ("get", "/api/rounds/5/lineup"),
                         ("post", "/api/rounds/5/lineup/advice")]:  # fmt: skip
        assert getattr(client, method)(path).status_code == 401, path
    assert {"https://www.scorito.com", "https://scorito.com"} == coach_api.SCORITO_ORIGINS


# --- the team from Scorito screenshots (owner, 2026-11-02) ---------------------------------

LETTER = {"GK": "K", "DEF": "V", "MID": "M", "FWD": "A"}


def tiles(world, *, captain_index: int = 14) -> list[dict]:
    """What the model reads off the two screenshots for the world's squad: the XI of
    `cw.payload`, then bench and stand, the captain a forward."""
    ids = cw.squad_ids(world)
    xi = [ids[0], *ids[2:6], *ids[7:10], *ids[13:16]]
    rest = [p for p in ids if p not in xi]
    section = {**dict.fromkeys(xi, "basis"), **dict.fromkeys(rest[:4], "bank"),
               **dict.fromkeys(rest[4:], "tribune")}  # fmt: skip
    with session_scope() as s:
        rows = s.execute(
            select(m.MarketListing.player_id, m.Player.name, m.Club.short_name,
                   m.MarketListing.position)
            .join(m.Player, m.Player.id == m.MarketListing.player_id)
            .join(m.Club, m.Club.id == m.MarketListing.club_id)
            .where(m.MarketListing.player_id.in_(ids))
        ).all()  # fmt: skip
    info = {r[0]: r for r in rows}
    return [
        {"name": info[p][1], "position": LETTER[info[p][3]], "club": info[p][2],
         "match": f"{info[p][2]} - XXX", "section": section[p], "captain": p == ids[captain_index]}
        for p in ids
    ]  # fmt: skip


@pytest.fixture
def reads(monkeypatch):
    """The model call, replaced: `reads.next` is what it returns."""
    from topscout.coach import screenshot

    class Fake:
        next: screenshot.Read | None = None
        calls = 0

    fake = Fake()

    def read(api, model, images):
        fake.calls += 1
        return fake.next

    monkeypatch.setattr(screenshot, "read", read)
    monkeypatch.setattr(coach_api.settings(), "anthropic_api_key", "sk-test")
    return fake


IMAGE = {"images": [{"media_type": "image/jpeg", "data": "aGk="}]}


def test_screenshots_read_off_without_a_key(client, world, monkeypatch):
    monkeypatch.setattr(coach_api.settings(), "anthropic_api_key", "")
    sign_in(client)
    assert not client.get("/api/me").json()["reads_screenshots"]
    assert client.post("/api/team/screenshot", json=IMAGE).status_code == 503


def test_screenshots_give_the_squad_and_the_lineup(client, world, reads):
    from topscout.coach import screenshot

    sign_in(client)
    assert client.get("/api/me").json()["reads_screenshots"]
    read = tiles(world)
    reads.next = screenshot.Read(5, [*read, read[0]])  # the keeper on both screenshots
    out = client.post("/api/team/screenshot", json=IMAGE).json()
    assert out["lineup_round"] == 5 and out["lineup_note"] is None
    assert len(out["players"]) == 18 and all(p["status"] == "ok" for p in out["players"])
    ids = [p["player"]["player_id"] for p in out["players"]]
    assert sorted(ids) == sorted(cw.squad_ids(world))
    xi = [p["player"]["player_id"] for p in out["players"] if p["section"] == "basis"]
    bench = [p["player"]["player_id"] for p in out["players"] if p["section"] == "bank"]
    captain = next(p["player"]["player_id"] for p in out["players"] if p["captain"])

    # A captain outside the XI: nothing is saved, not even the squad.
    bad = {"player_ids": ids, "round": 5, "xi": xi, "bench": bench, "captain_player_id": bench[0]}
    assert client.post("/api/team/screenshot/save", json=bad).status_code == 422
    assert not client.get("/api/me").json()["has_team"]

    body = {**bad, "captain_player_id": captain}
    res = client.post("/api/team/screenshot/save", json=body)
    assert res.status_code == 200, res.text
    assert res.json()["has_team"]
    entered = client.get("/api/rounds/5/lineup").json()
    assert entered["entered"] and entered["source"] == "manual"
    roles = {p["player_id"]: p["role"] for p in entered["players"]}
    assert {p for p, r in roles.items() if r == "xi"} == set(xi)
    assert next(p["player_id"] for p in entered["players"] if p["captain"]) == captain


def test_screenshots_without_a_readable_lineup_give_the_squad_only(client, world, reads):
    from topscout.coach import screenshot

    sign_in(client)
    read = tiles(world)
    for t in read:
        t["captain"] = False
    reads.next = screenshot.Read(5, read)
    out = client.post("/api/team/screenshot", json=IMAGE).json()
    assert out["lineup_round"] is None and out["lineup_note"] == "De kapitein is niet te lezen."
    reads.next = screenshot.Read(9, tiles(world))
    out = client.post("/api/team/screenshot", json=IMAGE).json()
    assert out["lineup_note"] == "Ronde 9 kun je (nog) niet invullen."
    ids = [p["player"]["player_id"] for p in out["players"]]
    res = client.post("/api/team/screenshot/save", json={"player_ids": ids})
    assert res.status_code == 200 and res.json()["has_team"]


def test_screenshot_reads_are_rationed(client, world, reads):
    from topscout.coach import screenshot

    sign_in(client)
    reads.next = screenshot.Read(5, tiles(world))
    codes = [client.post("/api/team/screenshot", json=IMAGE).status_code for _ in range(7)]
    assert codes == [200] * 6 + [429] and reads.calls == 6
