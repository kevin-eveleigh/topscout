"""The admin page's users and leagues sections: personal invites, disable, enable and
delete; creating and managing leagues and their members; and the Origin wall in front of
their forms."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from topscout import mail
from topscout.api import deps
from topscout.api.app import app
from topscout.core import auth
from topscout.core import models as m
from topscout.core.db import session_scope

NOW = datetime(2026, 10, 9, 12, tzinfo=UTC)
ORIGIN = {"origin": "https://testserver"}


def owner_and_league(session) -> tuple[m.AppUser, m.League]:
    owner = auth.create_user(session, "kevin@example.nl", owner=True)
    league = m.League(name="De Vrienden", invite_code="abcdefgh23", owner_user_id=owner.id)
    session.add(league)
    session.flush()
    session.add(m.LeagueMember(league_id=league.id, user_id=owner.id))
    session.flush()
    return owner, league


def count(session, model) -> int:
    return session.scalar(select(func.count()).select_from(model))


# --- the core functions --------------------------------------------------------------------


def test_an_invite_lasts_days_and_creates_the_account_when_used(session):
    _, league = owner_and_league(session)
    link = auth.invite(session, " Anna@Example.nl ", league, now=NOW)
    assert link.purpose == "join" and link.email == "anna@example.nl"
    [pending] = auth.open_invites(session, now=NOW + timedelta(days=6))
    assert pending.requested_from == auth.ADMIN_INVITE
    user, created = auth.use_link(session, link.token, now=NOW + timedelta(days=6))
    assert created and user.email == "anna@example.nl"
    assert session.get(m.LeagueMember, (league.id, user.id)) is not None
    assert auth.open_invites(session, now=NOW + timedelta(days=6)) == []


def test_an_invite_expires_after_a_week(session):
    _, league = owner_and_league(session)
    link = auth.invite(session, "anna@example.nl", league, now=NOW)
    assert auth.open_invites(session, now=NOW + timedelta(days=8)) == []
    with pytest.raises(auth.LinkError) as err:
        auth.use_link(session, link.token, now=NOW + timedelta(days=8))
    assert err.value.code == "expired"


@pytest.mark.parametrize("email", ["kevin@example.nl", "not-an-address"])
def test_no_invite_for_an_existing_account_or_a_bad_address(session, email):
    _, league = owner_and_league(session)
    with pytest.raises(auth.Refused):
        auth.invite(session, email, league, now=NOW)


def test_a_revoked_invite_can_not_be_used(session):
    _, league = owner_and_league(session)
    link = auth.invite(session, "anna@example.nl", league, now=NOW)
    [pending] = auth.open_invites(session, now=NOW)
    assert auth.revoke_invite(session, pending.id, now=NOW + timedelta(minutes=1))
    with pytest.raises(auth.LinkError) as err:
        auth.use_link(session, link.token, now=NOW + timedelta(minutes=2))
    assert err.value.code == "expired"


def test_disabling_signs_the_user_out_and_enabling_lets_them_sign_in_again(session):
    owner_and_league(session)
    anna = auth.create_user(session, "anna@example.nl")
    cookie = auth.start_session(session, anna, now=NOW)
    auth.disable_user(session, anna, now=NOW)
    assert auth.session_user(session, cookie, now=NOW) is None
    assert auth.request_link(session, "anna@example.nl", now=NOW) is None
    auth.enable_user(session, anna)
    assert auth.session_user(session, cookie, now=NOW) is None  # revoked, not paused
    assert auth.request_link(session, "anna@example.nl", now=NOW).purpose == "login"


def test_the_owner_can_not_be_disabled_or_deleted(session):
    owner, _ = owner_and_league(session)
    with pytest.raises(auth.Refused):
        auth.disable_user(session, owner)
    with pytest.raises(auth.Refused):
        auth.delete_user(session, owner)


def test_a_league_owner_can_not_be_deleted(session):
    owner_and_league(session)
    other = auth.create_user(session, "anna@example.nl")
    session.add(m.League(name="Anna's", invite_code="zzzzzzzz23", owner_user_id=other.id))
    session.flush()
    with pytest.raises(auth.Refused):
        auth.delete_user(session, other)


def test_deleting_a_user_removes_everything_of_theirs(session):
    _, league = owner_and_league(session)
    link = auth.invite(session, "anna@example.nl", league, now=NOW)
    anna, _ = auth.use_link(session, link.token, now=NOW)
    auth.start_session(session, anna, now=NOW)
    auth.rotate_import_token(session, anna, now=NOW)
    before = {t: count(session, t) for t in (m.UserSession, m.ImportToken, m.NotificationPref)}
    auth.delete_user(session, anna)
    session.expire_all()
    assert session.get(m.AppUser, anna.id) is None
    assert session.get(m.LeagueMember, (league.id, anna.id)) is None
    for model, n in before.items():
        assert count(session, model) == n - 1, model.__name__


# --- the admin page ------------------------------------------------------------------------


@pytest.fixture
def client(session):
    owner_and_league(session)
    session.commit()
    deps.reset_limits()
    mail.outbox.clear()
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def user_id(email: str) -> int | None:
    with session_scope() as s:
        return s.scalar(select(m.AppUser.id).where(m.AppUser.email == email))


def test_the_page_lists_users_and_the_league_link(client):
    users = client.get("/admin?tab=users")
    assert users.status_code == 200 and 'href="/admin?tab=users" aria-current="page"' in users.text
    assert "kevin@example.nl" in users.text and "Send invite" in users.text
    assert "/join/abcdefgh23" in client.get("/admin?tab=leagues").text


def test_an_invite_from_the_page_is_mailed_and_shown_once(client):
    with session_scope() as s:
        league_id = s.scalar(select(m.League.id))
    res = client.post(
        "/admin/users/invite", data={"email": "anna@example.nl", "league": league_id},
        headers=ORIGIN,
    )  # fmt: skip
    assert res.status_code == 200
    [sent] = mail.outbox
    assert sent.to == "anna@example.nl" and "7 dagen" in sent.text
    token = sent.text.split("#token=")[1].split()[0]
    assert token in res.text and "Open invites (1)" in res.text
    verify = client.post("/api/auth/verify", json={"token": token})
    assert verify.status_code == 200 and verify.json()["new_user"] is True


def test_a_refused_invite_says_why(client):
    res = client.post(
        "/admin/users/invite", data={"email": "kevin@example.nl", "league": "1"}, headers=ORIGIN
    )
    assert res.status_code == 400 and "already has an account" in res.text
    assert mail.outbox == []


def test_disable_enable_and_delete_from_the_page(client):
    with session_scope() as s:
        auth.create_user(s, "anna@example.nl")
    anna = user_id("anna@example.nl")
    res = client.post(f"/admin/users/{anna}/disable", headers=ORIGIN, follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"].startswith(
        "/admin?tab=users&done=disabled"
    )
    assert "is disabled and signed out everywhere" in client.get(res.headers["location"]).text
    assert client.post(f"/admin/users/{anna}/enable", headers=ORIGIN).status_code == 200
    assert client.post(f"/admin/users/{anna}/delete", headers=ORIGIN).status_code == 200
    assert user_id("anna@example.nl") is None


def test_the_owner_is_refused_on_the_page(client):
    owner = user_id("kevin@example.nl")
    res = client.post(f"/admin/users/{owner}/delete", headers=ORIGIN)
    assert res.status_code == 400 and "can&#x27;t be deleted" in res.text
    assert user_id("kevin@example.nl") == owner


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"origin": "https://evil.example"},
        {"origin": "null"},
        {"origin": "https://testserver", "sec-fetch-site": "cross-site"},
    ],
)
def test_forms_only_accept_posts_from_the_page_itself(client, headers):
    with session_scope() as s:
        auth.create_user(s, "anna@example.nl")
    anna = user_id("anna@example.nl")
    assert client.post(f"/admin/users/{anna}/delete", headers=headers).status_code == 403
    assert user_id("anna@example.nl") == anna


def test_each_tab_renders_and_an_unknown_tab_falls_back_to_the_overview(client):
    for tab in ("overview", "users", "leagues", "data", "projections", "availability"):
        res = client.get(f"/admin?tab={tab}")
        assert res.status_code == 200 and f'tab={tab}" aria-current="page"' in res.text, tab
    fallback = client.get("/admin?tab=nope")
    assert 'tab=overview" aria-current="page"' in fallback.text and "Owner alerts" in fallback.text


def test_forms_answer_only_on_admin_hosts(client):
    headers = {"host": "topscout.keyup.nl", "origin": "https://topscout.keyup.nl"}
    assert client.post("/admin/users/1/disable", headers=headers).status_code == 404


def test_a_hostile_address_can_not_break_out_of_the_delete_confirm(client):
    with session_scope() as s:
        auth.create_user(s, "o'neil\"x@example.nl")
    page = client.get("/admin?tab=users").text
    assert "confirm(&quot;Delete o&#x27;neil\\&quot;x@example.nl and all" in page


# --- leagues -------------------------------------------------------------------------------


def test_a_new_league_belongs_to_the_owner(session):
    owner, _ = owner_and_league(session)
    league = auth.create_league(session, "  Het   Kantoor ", 4)
    assert (league.name, league.max_members, league.owner_user_id) == ("Het Kantoor", 4, owner.id)
    assert session.get(m.LeagueMember, (league.id, owner.id)) is not None
    assert auth.open_league(session, league.invite_code).id == league.id


@pytest.mark.parametrize(("name", "limit"), [("", 12), ("x" * 65, 12), ("Ok", 0), ("Ok", 501)])
def test_a_league_needs_a_name_and_a_sane_limit(session, name, limit):
    owner_and_league(session)
    with pytest.raises(auth.Refused):
        auth.create_league(session, name, limit)


def test_the_limit_can_not_drop_below_the_members(session):
    _, league = owner_and_league(session)
    session.add(m.LeagueMember(league_id=league.id, user_id=auth.create_user(session, "a@x.nl").id))
    with pytest.raises(auth.Refused):
        auth.update_league(session, league, "De Vrienden", 1)
    auth.update_league(session, league, "Nieuwe naam", 2)
    assert (league.name, league.max_members) == ("Nieuwe naam", 2)


def test_closing_and_a_new_code_stop_the_join_link_but_not_personal_invites(session):
    _, league = owner_and_league(session)
    old = league.invite_code
    personal = auth.invite(session, "anna@example.nl", league, now=NOW)
    auth.renew_league_code(session, league)
    assert auth.open_league(session, old) is None
    assert auth.open_league(session, league.invite_code).id == league.id
    auth.set_league_open(session, league, False)
    assert auth.open_league(session, league.invite_code) is None
    auth.set_league_open(session, league, True)
    anna, created = auth.use_link(session, personal.token, now=NOW)
    assert created and session.get(m.LeagueMember, (league.id, anna.id)) is not None


def test_deleting_a_league_keeps_the_accounts(session):
    _, league = owner_and_league(session)
    anna, _ = auth.use_link(session, auth.invite(session, "anna@example.nl", league).token)
    auth.invite(session, "bob@example.nl", league)
    auth.delete_league(session, league)
    session.expire_all()
    assert session.get(m.AppUser, anna.id) is not None
    assert count(session, m.LeagueMember) == 0
    assert auth.open_invites(session) == []


def test_members_can_be_added_moved_and_removed(session):
    owner, league = owner_and_league(session)
    other = auth.create_league(session, "Het Kantoor", 2)
    anna = auth.create_user(session, "anna@example.nl")
    auth.add_member(session, league, anna)
    with pytest.raises(auth.Refused):
        auth.add_member(session, league, anna)  # already in
    auth.remove_member(session, league, anna)
    auth.add_member(session, other, anna)  # moved; `other` now holds the owner and anna
    with pytest.raises(auth.Refused):
        auth.add_member(session, other, auth.create_user(session, "bob@example.nl"))  # full
    with pytest.raises(auth.Refused):
        auth.remove_member(session, league, owner)  # the league owner stays
    with pytest.raises(auth.Refused):
        auth.remove_member(session, league, anna)  # not in it any more


def league_id(name: str) -> int | None:
    with session_scope() as s:
        return s.scalar(select(m.League.id).where(m.League.name == name))


def test_leagues_are_managed_from_the_page(client):
    res = client.post(
        "/admin/leagues", data={"name": "Het Kantoor", "max_members": "5"}, headers=ORIGIN,
        follow_redirects=False,
    )  # fmt: skip
    assert res.status_code == 303 and "tab=leagues" in res.headers["location"]
    page = client.get(res.headers["location"]).text
    assert 'tab=leagues" aria-current="page"' in page and "League Het Kantoor is created." in page
    kantoor = league_id("Het Kantoor")
    with session_scope() as s:
        anna = auth.create_user(s, "anna@example.nl").id
    assert client.post(f"/admin/leagues/{kantoor}/members", data={"user": anna},
                       headers=ORIGIN).status_code == 200  # fmt: skip
    assert "anna@example.nl" in client.get("/admin?tab=leagues").text
    client.post(f"/admin/leagues/{kantoor}/members/{anna}/remove", headers=ORIGIN)
    client.post(f"/admin/leagues/{kantoor}/close", headers=ORIGIN)
    client.post(f"/admin/leagues/{kantoor}/edit", data={"name": "Kantoor", "max_members": "8"},
                headers=ORIGIN)  # fmt: skip
    with session_scope() as s:
        league = s.get(m.League, kantoor)
        assert (league.name, league.max_members) == ("Kantoor", 8)
        assert league.invites_closed_at is not None
        assert s.get(m.LeagueMember, (kantoor, anna)) is None
    assert client.post(f"/admin/leagues/{kantoor}/delete", headers=ORIGIN).status_code == 200
    assert league_id("Kantoor") is None and user_id("anna@example.nl") == anna


def test_a_refused_league_change_says_why_in_the_leagues_section(client):
    vrienden = league_id("De Vrienden")
    res = client.post(f"/admin/leagues/{vrienden}/edit", data={"name": "X", "max_members": "0"},
                      headers=ORIGIN)  # fmt: skip
    assert res.status_code == 400
    leagues = res.text
    assert 'tab=leagues" aria-current="page"' in leagues
    assert "The member limit is a number from 1 to 500." in leagues


def test_league_forms_have_the_origin_wall_too(client):
    vrienden = league_id("De Vrienden")
    res = client.post(
        f"/admin/leagues/{vrienden}/delete", headers={"origin": "https://evil.example"}
    )
    assert res.status_code == 403 and league_id("De Vrienden") == vrienden
