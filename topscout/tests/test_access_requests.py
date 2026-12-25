"""Access requests: a sign-in attempt by an address without an account is noted for the
owner (one mail, a row on the admin page), and the visitor can't tell."""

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
from topscout.settings import settings
from topscout.worker import tasks

NOW = datetime(2026, 12, 25, 12, tzinfo=UTC)
ORIGIN = {"origin": "https://testserver"}
OWNER_MAIL = "owner@example.org"


def owner_and_league(session) -> m.League:
    owner = auth.create_user(session, "kevin@example.nl", owner=True)
    league = m.League(name="De Vrienden", invite_code="abcdefgh23", owner_user_id=owner.id)
    session.add(league)
    session.flush()
    session.add(m.LeagueMember(league_id=league.id, user_id=owner.id))
    session.flush()
    return league


def rows(session) -> int:
    return session.scalar(select(func.count()).select_from(m.AccessRequest))


# --- the core functions --------------------------------------------------------------------


def test_the_first_attempt_notifies_and_later_ones_only_count(session):
    assert auth.note_access_request(session, " Anna@Example.nl ", now=NOW) == "anna@example.nl"
    later = NOW + timedelta(days=2)
    assert auth.note_access_request(session, "anna@example.nl", now=later) is None
    [row] = auth.access_requests(session)
    session.refresh(row)
    assert (row.email, row.attempts) == ("anna@example.nl", 2)
    assert (row.first_requested_at, row.last_requested_at) == (NOW, later)


def test_accounts_open_invites_and_bad_addresses_are_not_noted(session):
    league = owner_and_league(session)
    bob = auth.create_user(session, "bob@example.nl")
    auth.disable_user(session, bob, now=NOW)
    auth.invite(session, "anna@example.nl", league, now=NOW)
    for email in ("kevin@example.nl", "bob@example.nl", "anna@example.nl", "nonsense"):
        assert auth.note_access_request(session, email, now=NOW) is None, email
    assert rows(session) == 0
    # The invite expired unused: asking again is a request.
    assert auth.note_access_request(session, "anna@example.nl", now=NOW + timedelta(days=8))


def test_an_invite_or_an_account_settles_the_request(session):
    league = owner_and_league(session)
    for email in ("anna@example.nl", "bob@example.nl", "carl@example.nl"):
        auth.note_access_request(session, email, now=NOW)
    auth.invite(session, "anna@example.nl", league, now=NOW)
    auth.create_user(session, "bob@example.nl")
    assert [r.email for r in auth.access_requests(session)] == ["carl@example.nl"]


def test_a_dismissed_request_stays_away_until_it_is_forgotten(session):
    auth.note_access_request(session, "anna@example.nl", now=NOW)
    [row] = auth.access_requests(session)
    assert auth.dismiss_access_request(session, row.id, now=NOW) == "anna@example.nl"
    assert auth.dismiss_access_request(session, row.id, now=NOW) is None
    again = NOW + timedelta(days=20)
    assert auth.note_access_request(session, "anna@example.nl", now=again) is None
    assert auth.access_requests(session) == []
    # Kept 30 days after the last attempt, not the first.
    assert auth.forget_access_requests(session, NOW + timedelta(days=31)) == 0
    assert auth.forget_access_requests(session, again + timedelta(days=31)) == 1
    assert rows(session) == 0


def test_a_flood_is_bounded_in_mail_and_in_rows(session, monkeypatch):
    monkeypatch.setattr(auth, "ACCESS_MAILS_PER_DAY", 2)
    monkeypatch.setattr(auth, "MAX_ACCESS_REQUESTS", 4)
    noted = [auth.note_access_request(session, f"u{i}@example.nl", now=NOW) for i in range(6)]
    assert noted == ["u0@example.nl", "u1@example.nl", None, None, None, None]
    assert rows(session) == 4
    # A known address still counts while the table is full, and the next day mails again.
    auth.note_access_request(session, "u0@example.nl", now=NOW)
    auth.forget_access_requests(session, NOW + timedelta(days=31))
    later = NOW + timedelta(days=31)
    assert auth.note_access_request(session, "new@example.nl", now=later) == "new@example.nl"


def test_the_nightly_cleanup_is_registered():
    assert tasks.app.tasks["forget_access_requests"].queue == "default"


# --- the login route -----------------------------------------------------------------------


@pytest.fixture
def client(session, monkeypatch):
    owner_and_league(session)
    session.commit()
    monkeypatch.setattr(settings(), "access_request_mail_to", OWNER_MAIL)
    deps.reset_limits()
    mail.outbox.clear()
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def ask(client, email: str, **extra):
    return client.post("/api/auth/request", json={"email": email, **extra})


def test_an_unknown_address_mails_the_owner_once_and_gets_the_usual_answer(client, monkeypatch):
    monkeypatch.setattr(settings(), "admin_url", "https://box.example.ts.net/admin")
    known, unknown = ask(client, "kevin@example.nl"), ask(client, "Anna@example.nl")
    assert known.status_code == unknown.status_code == 200
    assert known.json() == unknown.json()
    ask(client, "anna@example.nl")
    [_, sent] = mail.outbox
    assert sent.to == OWNER_MAIL and "anna@example.nl" in sent.subject
    assert "https://box.example.ts.net/admin?tab=users" in sent.text
    assert "#token=" not in sent.text


def test_without_an_owner_address_the_request_is_still_listed(client, monkeypatch):
    monkeypatch.setattr(settings(), "access_request_mail_to", "")
    ask(client, "anna@example.nl")
    assert mail.outbox == []
    assert "anna@example.nl" in client.get("/admin?tab=users").text


def test_a_join_link_is_no_access_request(client):
    ask(client, "anna@example.nl", invite="abcdefgh23")
    assert [x.to for x in mail.outbox] == ["anna@example.nl"]
    with session_scope() as s:
        assert rows(s) == 0


# --- the admin page ------------------------------------------------------------------------


def test_inviting_from_the_list_mails_the_link_and_clears_the_request(client):
    ask(client, "anna@example.nl")
    page = client.get("/admin?tab=users").text
    assert "Access requests (1)" in page and 'Users <span class="count">1</span>' in page
    with session_scope() as s:
        league_id = s.scalar(select(m.League.id))
    mail.outbox.clear()
    res = client.post(
        "/admin/users/invite", data={"email": "anna@example.nl", "league": league_id},
        headers=ORIGIN,
    )  # fmt: skip
    assert res.status_code == 200 and "Access requests (0)" in res.text
    assert [x.to for x in mail.outbox] == ["anna@example.nl"]


def test_dismissing_from_the_list(client):
    ask(client, "anna@example.nl")
    with session_scope() as s:
        request_id = s.scalar(select(m.AccessRequest.id))
    path = f"/admin/requests/{request_id}/dismiss"
    assert client.post(path, headers={"origin": "https://evil.example"}).status_code == 403
    res = client.post(path, headers=ORIGIN)
    assert "The access request from anna@example.nl is dismissed." in res.text
    assert "Access requests (0)" in res.text
    assert client.post(path, headers=ORIGIN).status_code == 400


def test_a_hostile_address_is_escaped_on_the_page_and_in_the_mail(client):
    hostile = '"><script>x</script>@example.nl'
    assert ask(client, hostile).status_code == 200
    assert "<script>x" not in client.get("/admin?tab=users").text
    assert "<script>x" not in mail.outbox[0].html
