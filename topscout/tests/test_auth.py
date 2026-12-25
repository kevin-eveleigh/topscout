"""The auth matrix (T7): magic links (expiring, single use, clear errors), invites,
sessions, import tokens, and the API's cookie and Origin rules."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from topscout import mail
from topscout.api import deps
from topscout.api.app import app
from topscout.core import auth
from topscout.core import models as m
from topscout.core.db import session_scope

NOW = datetime(2026, 10, 1, 12, tzinfo=UTC)


def league(session, owner: m.AppUser, *, max_members: int = 12) -> m.League:
    row = m.League(name="De Vrienden", invite_code="abcdefgh23", owner_user_id=owner.id,
                   max_members=max_members)  # fmt: skip
    session.add(row)
    session.flush()
    session.add(m.LeagueMember(league_id=row.id, user_id=owner.id))
    session.flush()
    return row


def test_an_unknown_address_without_an_invite_gets_nothing(session):
    assert auth.request_link(session, "nobody@example.nl", now=NOW) is None


def test_a_known_address_gets_a_single_use_login_link(session):
    user = auth.create_user(session, "Kevin@Example.nl", owner=True)
    assert user.email == "kevin@example.nl"
    link = auth.request_link(session, " KEVIN@example.nl ", now=NOW)
    assert link.purpose == "login"
    signed_in, created = auth.use_link(session, link.token, now=NOW + timedelta(minutes=1))
    assert signed_in.id == user.id and not created
    with pytest.raises(auth.LinkError) as err:
        auth.use_link(session, link.token, now=NOW + timedelta(minutes=2))
    assert err.value.code == "used"


def test_links_expire(session):
    auth.create_user(session, "a@example.nl")
    link = auth.request_link(session, "a@example.nl", now=NOW)
    with pytest.raises(auth.LinkError) as err:
        auth.use_link(session, link.token, now=NOW + timedelta(minutes=16))
    assert err.value.code == "expired"


@pytest.mark.parametrize("token", [None, "", "garbage", "tsl_" + "x" * 43, "tss_abc", "tsl_" * 40])
def test_bad_tokens_are_invalid(session, token):
    with pytest.raises(auth.LinkError) as err:
        auth.use_link(session, token, now=NOW)
    assert err.value.code == "invalid"


def test_an_invite_creates_the_user_and_the_membership(session):
    owner = auth.create_user(session, "owner@example.nl", owner=True)
    lg = league(session, owner)
    link = auth.request_link(session, "friend@example.nl", invite="ABCDEFGH23", now=NOW)
    assert link.purpose == "join"
    user, created = auth.use_link(session, link.token, now=NOW)
    assert created and not user.is_owner
    assert session.get(m.LeagueMember, (lg.id, user.id)) is not None
    assert session.get(m.NotificationPref, user.id) is not None


def test_a_wrong_or_full_invite_is_refused(session):
    owner = auth.create_user(session, "owner@example.nl", owner=True)
    league(session, owner, max_members=1)
    with pytest.raises(auth.LinkRefused):
        auth.request_link(session, "friend@example.nl", invite="nope", now=NOW)
    with pytest.raises(auth.LinkRefused):  # the owner already fills it
        auth.request_link(session, "friend@example.nl", invite="abcdefgh23", now=NOW)


def test_too_many_links_for_one_address(session):
    auth.create_user(session, "a@example.nl")
    for i in range(auth.LINKS_PER_HOUR):
        auth.request_link(session, "a@example.nl", now=NOW + timedelta(minutes=i))
    with pytest.raises(auth.LinkRefused, match="Te veel"):
        auth.request_link(session, "a@example.nl", now=NOW + timedelta(minutes=10))
    assert auth.request_link(session, "a@example.nl", now=NOW + timedelta(hours=2))


def test_invalid_addresses_are_refused(session):
    for bad in ("", "no-at", "a@b", "a b@c.nl", "@c.nl", "a@@c.nl"):
        with pytest.raises(auth.LinkRefused):
            auth.request_link(session, bad, now=NOW)


def test_sessions_expire_and_can_be_revoked(session):
    user = auth.create_user(session, "a@example.nl")
    token = auth.start_session(session, user, now=NOW)
    assert auth.session_user(session, token, now=NOW + timedelta(days=1)).id == user.id
    assert auth.session_user(session, token, now=NOW + timedelta(days=200)) is None
    auth.end_session(session, token, now=NOW + timedelta(days=2))
    assert auth.session_user(session, token, now=NOW + timedelta(days=2)) is None
    assert auth.session_user(session, "tss_unknown", now=NOW) is None


def test_a_disabled_user_loses_access(session):
    user = auth.create_user(session, "a@example.nl")
    token = auth.start_session(session, user, now=NOW)
    user.disabled_at = NOW
    assert auth.session_user(session, token, now=NOW) is None
    assert auth.request_link(session, "a@example.nl", now=NOW) is None


def test_import_tokens_rotate_and_revoke(session):
    user = auth.create_user(session, "a@example.nl")
    first = auth.rotate_import_token(session, user, now=NOW)
    assert auth.import_user(session, first).id == user.id
    second = auth.rotate_import_token(session, user, now=NOW)
    assert auth.import_user(session, first) is None
    assert auth.import_user(session, second).id == user.id
    assert auth.revoke_import_tokens(session, user) == 1
    assert auth.import_user(session, second) is None
    # A session token is no import token, and the other way round.
    session_token = auth.start_session(session, user, now=NOW)
    assert auth.import_user(session, session_token) is None


# --- the HTTP side -------------------------------------------------------------------------


@pytest.fixture
def client(session):
    session.commit()
    deps.reset_limits()
    mail.outbox.clear()
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def _signed_in(client, email="kevin@example.nl"):
    with session_scope() as s:
        if s.scalar(select(m.AppUser).where(m.AppUser.email == email)) is None:
            auth.create_user(s, email, owner=True)
    assert client.post("/api/auth/request", json={"email": email}).status_code == 200
    token = mail.outbox[-1].text.split("#token=")[1].split()[0]
    return client.post("/api/auth/verify", json={"token": token})


def test_the_magic_link_signs_in_through_the_api(client):
    res = _signed_in(client)
    assert res.status_code == 200 and res.json()["email"] == "kevin@example.nl"
    cookie = res.headers["set-cookie"]
    assert "ts_session=tss_" in cookie and "HttpOnly" in cookie and "SameSite=lax" in cookie
    assert "Secure" in cookie
    assert client.get("/api/me").status_code == 200


def test_the_same_answer_for_known_and_unknown_addresses(client):
    with session_scope() as s:
        auth.create_user(s, "known@example.nl")
    known = client.post("/api/auth/request", json={"email": "known@example.nl"})
    unknown = client.post("/api/auth/request", json={"email": "unknown@example.nl"})
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()
    assert "unknown@example.nl" not in [sent.to for sent in mail.outbox]


def test_a_used_link_gives_a_clear_error(client):
    _signed_in(client)
    token = mail.outbox[-1].text.split("#token=")[1].split()[0]
    res = client.post("/api/auth/verify", json={"token": token})
    assert res.status_code == 400
    assert res.json()["detail"]["code"] == "used"
    assert "al gebruikt" in res.json()["detail"]["message"]


def test_no_cookie_no_access_and_logout_ends_the_session(client):
    assert client.get("/api/me").status_code == 401
    _signed_in(client)
    assert client.post("/api/auth/logout").status_code == 204
    assert client.get("/api/me").status_code == 401


def test_cross_site_posts_are_refused(client):
    _signed_in(client)
    res = client.post("/api/week/seen", json={"recommendation_id": 1},
                      headers={"Origin": "https://evil.example"})  # fmt: skip
    assert res.status_code == 403
    res = client.post("/api/auth/request", json={"email": "a@example.nl"},
                      headers={"Origin": "https://evil.example"})  # fmt: skip
    assert res.status_code == 403
