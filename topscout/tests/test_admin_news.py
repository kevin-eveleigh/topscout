"""The admin's News tab (slice 7): its walls on every route (R21), the source form
(DR14), Test discovery and Resume as revision-checked news jobs (R20, R28), the trust
controls and proposals (DR16), the leaderboard (DR15) and the claim review (DR17)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from topscout.api import admin_news, deps
from topscout.api.app import app
from topscout.core import models as m
from topscout.core.db import session_scope

ORIGIN = {"origin": "https://testserver"}
T0 = datetime(2026, 10, 1, tzinfo=UTC)


@pytest.fixture
def client(session):
    deps.reset_limits()
    session.commit()
    with TestClient(app, base_url="https://testserver") as c:
        yield c


def source(session, **kw) -> int:
    values = {
        "name": "1908.nl",
        "base_url": "https://www.1908.nl",
        "kind": "club_blog",
        "discovery": "rss",
        "discovery_url": "https://www.1908.nl/feed",
        "created_at": T0,
        "updated_at": T0,
        **kw,
    }
    src = m.NewsSource(**values)
    session.add(src)
    session.commit()
    return src.id


def queued(session, task: str) -> list[dict]:
    return [
        args
        for (args,) in session.execute(
            text("SELECT args FROM procrastinate_jobs WHERE task_name = :t AND status = 'todo'"),
            {"t": task},
        )
    ]


def form(**kw) -> dict:
    values = {
        "name": "1908.nl",
        "base_url": "https://www.1908.nl",
        "kind": "club_blog",
        "coverage": "general",
        "discovery": "rss",
        "discovery_url": "https://www.1908.nl/feed",
        "interval_min": "45",
        "hosts": "",
        "link_pattern": "",
        "notes": "",
    }
    values.update(kw)
    return values


# --- the walls ------------------------------------------------------------------------------------

GETS = ["/admin?tab=news", "/admin/news/source/new", "/admin/news/source/{id}"]
POSTS = [
    "/admin/news/source/new",
    "/admin/news/source/{id}",
    "/admin/news/source/{id}/test",
    "/admin/news/source/{id}/pause",
    "/admin/news/source/{id}/resume",
    "/admin/news/source/{id}/trust",
    "/admin/news/source/{id}/trust/clear",
    "/admin/news/source/{id}/proposal",
]


def test_every_news_page_is_404_off_the_admin_hosts(client, session):
    sid = source(session)
    for path in GETS:
        url = path.format(id=sid)
        assert client.get(url).status_code == 200, url
        assert client.get(url, headers={"host": "topscout.keyup.nl"}).status_code == 404, url


@pytest.mark.parametrize("path", POSTS)
def test_every_news_post_needs_the_admin_host_and_the_same_origin(client, session, path):
    sid = source(session)
    url = path.format(id=sid)
    public = {"host": "topscout.keyup.nl", "origin": "https://topscout.keyup.nl"}
    assert client.post(url, headers=public, data={"trust": "watch"}).status_code == 404
    for headers in (
        {},
        {"origin": "https://evil.example"},
        {"origin": "https://testserver", "sec-fetch-site": "cross-site"},
    ):
        assert client.post(url, headers=headers, data={"trust": "watch"}).status_code == 403
    session.expire_all()
    assert session.get(m.NewsSource, sid).revision == 1  # nothing changed


def test_the_admin_module_imports_without_a_cycle():
    import importlib

    import topscout.api.admin as admin

    importlib.reload(admin_news)
    assert ("news", "News") in [(k, label) for k, label, _ in admin.TABS]


# --- the tab --------------------------------------------------------------------------------------


def test_the_strip_says_what_is_off_and_where_to_look(client, session, monkeypatch):
    page = client.get("/admin?tab=news").text
    assert "news off" in page and "TOPSCOUT_NEWS_ENABLED=true" in page
    assert "API key missing" in page and "waiting for eval" in page
    assert "run `topscout news eval` on the box" in page
    assert "feed: owner" in page
    s = admin_news.settings()
    monkeypatch.setattr(s, "news_enabled", True)
    monkeypatch.setattr(s, "anthropic_api_key", "sk")
    page = client.get("/admin?tab=news").text
    assert "news on" in page and "API key set" in page


def test_the_sources_table_shows_collection_trust_and_no_body(client, session):
    sid = source(session, enabled=False, paused_reason="robots", paused_at=T0)
    source(
        session,
        name="VI",
        base_url="https://www.vi.nl",
        discovery_url="https://www.vi.nl/f",
        enabled=True,
        trust="trusted",
        trust_set_by_owner_at=T0,
    )
    session.add(
        m.NewsArticle(source_id=sid, url="https://www.1908.nl/a", discovered_at=T0, no_body=True)
    )
    session.commit()
    page = client.get("/admin?tab=news").text
    assert "paused: robots" in page and "collecting" in page
    assert "(set by owner)" in page and "no_body 1" in page and "general" in page


def test_the_leaderboard_toggles_windows_and_names_its_clock(client, session):
    page = client.get("/admin?tab=news&window=captain").text
    assert "<b>Captain</b>" in page and "Earliness clock:" in page
    assert "Trust is proposed at n ≥ 5 informative claims and a gain ≥ +2." in page


def test_the_claim_review_filters_by_reason_with_counts_and_has_no_approve(client, session):
    sid = source(session)
    session.add(
        m.NewsArticle(
            source_id=sid,
            url="https://www.1908.nl/x",
            discovered_at=T0,
            status="extract_failed",
            extract_error="refusal (cyber)",
            extracted_at=T0,
        )
    )
    session.flush()
    art = session.scalar(select(m.NewsArticle))
    for i, reason in enumerate(("unmatched_player", "unmatched_player", "past_match")):
        session.add(
            m.NewsClaimRejected(
                article_id=art.id,
                source_id=sid,
                player_name="Messi",
                quote=f"q{i}",
                reason=reason,
                extractor_version="v",
                dedupe_key=f"k{i}",
                created_at=T0 + timedelta(minutes=i),
            )
        )
    session.commit()
    page = client.get("/admin?tab=news").text
    assert "unmatched player (2)" in page and "past match (1)" in page
    assert "extraction failed (1)" in page and "approve" not in page.lower()
    only = client.get("/admin?tab=news&reason=past_match").text
    assert "q2" in only and "q0" not in only
    failed = client.get("/admin?tab=news&reason=extract_failed").text
    assert "refusal (cyber)" in failed


# --- the source form ------------------------------------------------------------------------------


def test_a_new_source_is_saved_disabled_with_its_clubs(client, session):
    club = m.Club(name="Feyenoord", short_name="FEY", provenance="manual")
    session.add(club)
    session.commit()
    data = {**form(coverage="clubs", hosts="cdn.1908.nl"), "club": [str(club.id)]}
    res = client.post("/admin/news/source/new", headers=ORIGIN, data=data, follow_redirects=False)
    assert res.status_code == 303 and res.headers["location"].endswith("?done=created")
    src = session.scalar(select(m.NewsSource))
    assert (src.enabled, src.revision, src.hosts) == (False, 1, ["cdn.1908.nl"])
    assert session.scalar(select(m.NewsSourceClub.club_id)) == club.id
    page = client.get(res.headers["location"]).text
    assert "Saved, collection off" in page and "off (new)" in page


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("coverage", "", "choose General or Selected clubs"),  # no silent default
        ("base_url", "http://www.1908.nl", "an https:// address"),
        ("discovery_url", "https://www.elders.nl/feed", "is not one of this source&#x27;s hosts"),
        ("interval_min", "5", "15 to 1440"),
        ("link_pattern", "(", "not a regular expression"),
    ],
)
def test_field_errors_sit_next_to_their_field_and_keep_the_input(
    client, session, field, value, message
):
    res = client.post(
        "/admin/news/source/new", headers=ORIGIN, data=form(**{field: value}, name="Mijn bron")
    )
    assert res.status_code == 400 and message in res.text
    assert 'value="Mijn bron"' in res.text  # the input stays
    assert session.scalar(select(m.NewsSource)) is None


def test_selected_clubs_need_a_club(client, session):
    res = client.post("/admin/news/source/new", headers=ORIGIN, data=form(coverage="clubs"))
    assert res.status_code == 400 and "tick at least one club" in res.text


def test_saving_an_edit_bumps_the_revision(client, session):
    sid = source(session)
    res = client.post(
        f"/admin/news/source/{sid}", headers=ORIGIN, data=form(name="1908"), follow_redirects=False
    )
    assert res.status_code == 303
    session.expire_all()
    src = session.get(m.NewsSource, sid)
    assert (src.name, src.revision) == ("1908", 2)


# --- the queued jobs (R20, R28) ---------------------------------------------------------------


def test_test_discovery_queues_one_news_job_with_the_revision_and_shows_its_state(client, session):
    sid = source(session, revision=4)
    for _ in range(2):  # a double click queues it once
        client.post(f"/admin/news/source/{sid}/test", headers=ORIGIN)
    assert queued(session, "news_test_discovery") == [{"source_id": sid, "revision": 4}]
    page = client.get(f"/admin/news/source/{sid}").text
    assert "Test discovery queued since" in page
    with session_scope() as s:  # the worker ran it, then the owner edited the source
        src = s.get(m.NewsSource, sid)
        src.test_result = {**src.test_result, "done_at": T0.isoformat(), "links": 23}
        src.revision = 5
    page = client.get(f"/admin/news/source/{sid}").text
    assert "Test discovery: 23 links" in page and "for an older version of this source" in page


def test_a_test_discovery_error_shows_after_the_reload(client, session):
    sid = source(
        session,
        test_result={
            "revision": 1,
            "queued_at": T0.isoformat(),
            "done_at": T0.isoformat(),
            "error": "HTTP 503",
        },
    )
    assert "Test discovery: error: HTTP 503" in client.get(f"/admin/news/source/{sid}").text


def test_resume_queues_a_robots_recheck_and_pause_supersedes_it(client, session):
    sid = source(session, paused_reason="robots")
    client.post(f"/admin/news/source/{sid}/resume", headers=ORIGIN)
    session.expire_all()
    src = session.get(m.NewsSource, sid)
    assert queued(session, "news_resume") == [{"source_id": sid, "revision": src.revision}]
    assert src.resume_requested_at is not None and not src.enabled
    client.post(f"/admin/news/source/{sid}/pause", headers=ORIGIN)
    session.expire_all()
    src = session.get(m.NewsSource, sid)
    assert src.resume_requested_at is None and src.paused_reason == "owner"
    assert src.revision == 3  # the queued job carries 2: it will be discarded


# --- trust ----------------------------------------------------------------------------------------


def test_trust_set_by_hand_pauses_the_rule_until_cleared(client, session):
    sid = source(session)
    client.post(f"/admin/news/source/{sid}/trust", headers=ORIGIN, data={"trust": "trusted"})
    page = client.get(f"/admin/news/source/{sid}").text
    assert "Set by owner" in page and ">Clear<" in page
    client.post(f"/admin/news/source/{sid}/trust/clear", headers=ORIGIN)
    session.expire_all()
    src = session.get(m.NewsSource, sid)
    assert src.trust == "trusted" and src.trust_set_by_owner_at is None


def test_drop_asks_for_a_confirm_that_states_its_effect(client, session):
    sid = source(session)
    page = client.get(f"/admin/news/source/{sid}").text
    assert "Its reports leave the feed and it is no longer fetched; its history stays" in page


def test_a_stale_or_repeated_accept_is_refused_and_applied_at_most_once(
    client, session, monkeypatch
):
    sid = source(session)
    fingerprint = f"trusted:lineup:6:3:{1}"
    monkeypatch.setattr(
        admin_news, "proposals", lambda rows, sources: {sid: ("trusted", fingerprint)}
    )
    res = client.post(
        f"/admin/news/source/{sid}/proposal",
        headers=ORIGIN,
        data={"action": "accept", "fingerprint": fingerprint},
        follow_redirects=False,
    )
    assert res.status_code == 303
    session.expire_all()
    assert session.get(m.NewsSource, sid).trust == "trusted"
    # The second click: the source changed (revision 2), the proposal is no longer this one.
    monkeypatch.setattr(admin_news, "proposals", lambda rows, sources: {})
    again = client.post(
        f"/admin/news/source/{sid}/proposal",
        headers=ORIGIN,
        data={"action": "accept", "fingerprint": fingerprint},
    )
    assert again.status_code == 409 and "nothing was applied" in again.text
    session.expire_all()
    assert session.get(m.NewsSource, sid).revision == 2
