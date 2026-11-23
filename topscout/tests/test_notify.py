"""Alerts (critical path 4, T8): reminders keyed on (round, deadline) with fake clocks
across DST and a moved deadline, exactly one alert per availability change, the T-30
lineup states, the owner's ops alerts, and the Telegram webhook."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy import update as sql_update

from topscout import mail
from topscout.coach import selection
from topscout.core import alerts
from topscout.core import models as m
from topscout.core.db import session_scope
from topscout.notify import plan, telegram
from topscout.worker import tasks

import coach_world as cw
import projection_world as pw


@pytest.fixture(autouse=True)
def clean_sent():
    telegram.sent.clear()
    mail.outbox.clear()
    yield
    telegram.sent.clear()
    mail.outbox.clear()


def linked_user(session, world, email="vriend@example.nl", chat=1001, owner=False):
    user = cw.user(session, email, owner=owner)
    session.add(m.TelegramLink(user_id=user.id, chat_id=chat, linked_at=pw.SEASON_START))
    selection.set_squad(session, user.id, cw.squad_ids(world), pw.SEASON_START)
    session.commit()
    return user


def texts(chat=1001) -> list[str]:
    return [s.text for s in telegram.sent if s.chat_id == chat]


def rows(kind=None):
    with session_scope() as s:
        stmt = select(m.Notification).order_by(m.Notification.id)
        if kind:
            stmt = stmt.where(m.Notification.kind == kind)
        return [(r.key, r.sent_at, r.cancel_reason) for r in s.scalars(stmt)]


# --- times -----------------------------------------------------------------------------------


def test_the_nudge_keeps_its_local_hour_across_the_dst_change():
    before = datetime(2026, 10, 23, 18, 0, tzinfo=UTC)  # Friday 20:00 CEST
    after = datetime(2026, 10, 30, 19, 0, tzinfo=UTC)  # Friday 20:00 CET
    assert plan.nudge_time(before) == datetime(2026, 10, 23, 12, 0, tzinfo=UTC)  # 14:00 CEST
    assert plan.nudge_time(after) == datetime(2026, 10, 30, 13, 0, tzinfo=UTC)  # 14:00 CET
    spring = datetime(2027, 3, 28, 12, 30, tzinfo=UTC)  # Sunday 14:30 CEST, DST began 02:00
    assert plan.nudge_time(spring) == datetime(2027, 3, 27, 18, 0, tzinfo=UTC)  # Sat 19:00 CET


# --- the weekly loop with a fake clock ---------------------------------------------------------


def test_nudge_and_final_call_are_sent_once_each_on_time(session):
    world = cw.build(session)
    linked_user(session, world)
    deadline = world.rounds[5].deadline_at  # Friday 2026-09-04 18:00 UTC, 20:00 CEST
    tasks.tick(deadline - timedelta(days=3))
    assert {k.split(":")[0] for k, _, _ in rows()} == {"nudge", "final"}
    assert texts() == []
    tasks.tick(datetime(2026, 9, 4, 12, 0, tzinfo=UTC))  # 14:00 local
    assert len(texts()) == 1 and "Speelronde 5" in texts()[0]
    tasks.tick(deadline - timedelta(minutes=31))
    assert len(texts()) == 1
    tasks.tick(deadline - timedelta(minutes=30))
    assert len(texts()) == 2 and "Nog 30 minuten" in texts()[1]
    for minutes in (29, 20, 5):
        tasks.tick(deadline - timedelta(minutes=minutes))
    assert len(texts()) == 2


def test_a_worker_that_was_down_sends_late_but_never_after_the_deadline(session):
    world = cw.build(session)
    linked_user(session, world)
    deadline = world.rounds[5].deadline_at
    tasks.tick(deadline - timedelta(days=3))
    tasks.tick(deadline + timedelta(minutes=1))  # the box was down through both
    assert texts() == []
    round5 = f":{world.rounds[5].id}:"
    assert {reason for key, _, reason in rows() if round5 in key} == {"too_late"}


def test_a_moved_deadline_replans_and_the_old_reminder_never_fires(session):
    world = cw.build(session)
    linked_user(session, world)
    rnd = world.rounds[5]
    old = rnd.deadline_at
    tasks.tick(old - timedelta(days=1))  # plans nudge + final for the old deadline
    tasks.tick(old - timedelta(hours=5))  # the nudge (14:00 local) went out
    assert len(texts()) == 1
    new = old + timedelta(days=1, hours=-3)  # first match postponed to Saturday 17:00 local
    with session_scope() as s:
        r = s.get(m.Round, rnd.id)
        r.deadline_at = new
        s.add(
            m.RoundDeadlineChange(
                round_id=r.id, previous_at=old, deadline_at=new,
                observed_at=old - timedelta(hours=2), provenance="scorito",
            )
        )  # fmt: skip
    tasks.tick(old - timedelta(minutes=30))  # the old T-30 moment
    sent = texts()
    assert len(sent) == 2 and "Deadline verschoven" in sent[1]
    assert not any("Nog 30 minuten" in t for t in sent)
    cancelled = [k for k, _, reason in rows("final") if reason == "deadline_moved"]
    assert len(cancelled) == 1
    tasks.tick(new - timedelta(minutes=30))
    assert sum("Nog 30 minuten" in t for t in texts()) == 1
    tasks.tick(new - timedelta(minutes=29))
    assert sum("Nog 30 minuten" in t for t in texts()) == 1


def test_the_final_call_across_the_dst_change_fires_30_minutes_before(session):
    world = cw.build(session)
    linked_user(session, world)
    deadline = world.rounds[13].deadline_at  # 2026-10-30 18:00 UTC = 19:00 CET, after DST
    tasks.tick(deadline - timedelta(days=2))
    tasks.tick(deadline - timedelta(minutes=31))
    assert not any("Nog 30 minuten" in t for t in texts())
    tasks.tick(deadline - timedelta(minutes=30))
    final = [t for t in texts() if "Nog 30 minuten" in t]
    assert len(final) == 1 and "om 19:00" in final[0]


def test_unlinked_users_get_nothing_and_opted_out_users_get_no_nudge(session):
    world = cw.build(session)
    user = linked_user(session, world)
    with session_scope() as s:
        s.get(m.NotificationPref, user.id).nudge = False
    deadline = world.rounds[5].deadline_at
    tasks.tick(deadline - timedelta(days=3))
    assert [k.split(":")[0] for k, _, _ in rows()] == ["final"]


def test_a_switch_turned_off_after_planning_stops_the_message(session):
    """Reminders are planned days ahead: the sender checks the switch again, and turning
    it back on before the message is due loses nothing."""
    world = cw.build(session)
    user = linked_user(session, world)
    deadline = world.rounds[5].deadline_at
    tasks.tick(deadline - timedelta(days=3))
    assert sorted(k.split(":")[0] for k, _, _ in rows()) == ["final", "nudge"]
    with session_scope() as s:
        pref = s.get(m.NotificationPref, user.id)
        pref.nudge = pref.final_call = False
    with session_scope() as s:
        s.get(m.NotificationPref, user.id).final_call = True  # changed their mind
    for before in (timedelta(hours=6), timedelta(minutes=30)):
        tasks.tick(deadline - before)
    assert not any("Speelronde 5" in t for t in texts())
    assert [t for t in texts() if "Nog 30 minuten" in t]
    assert [reason for _, _, reason in rows("nudge")] == ["switched_off"]


def test_every_kind_has_a_text_and_a_switch_users_can_reach():
    from topscout.api.coach import Prefs
    from topscout.notify import kinds, render

    assert set(render.RENDERERS) == set(kinds.KINDS)
    switches = {k.switch for k in kinds.KINDS.values()} - {None}
    assert switches <= set(Prefs.model_fields)
    assert switches <= set(m.NotificationPref.__table__.c.keys())


# --- T-30 content --------------------------------------------------------------------------------


def add_lineup(session, fixture, kind, starters, bench, observed):
    lu = m.Lineup(fixture_id=fixture.id, source="sportsgambler", kind=kind, observed_at=observed,
                  last_seen_at=observed, content_hash=f"{fixture.id}{kind}{observed}",
                  provenance="sportsgambler")  # fmt: skip
    session.add(lu)
    session.flush()
    for side, club in (("home", fixture.home_club_id), ("away", fixture.away_club_id)):
        for p, role in [*((p, "starting") for p in starters.get(club, [])),
                        *((p, "bench") for p in bench.get(club, []))]:  # fmt: skip
            session.add(
                m.LineupPlayer(lineup_id=lu.id, side=side, role=role, player_id=p, name="x")
            )
    session.flush()


def test_the_final_call_says_starting_bench_or_out_for_first_match_players(session):
    world = cw.build(session)
    linked_user(session, world)
    rnd = world.rounds[5]
    first = min(world.fixtures[5], key=lambda f: f.kickoff_at)
    sides = (first.home_club_id, first.away_club_id)

    def club_of(pid: int) -> int:
        return session.scalar(
            select(m.MarketListing.club_id).where(m.MarketListing.player_id == pid)
        )

    mine = [p for p in cw.squad_ids(world) if club_of(p) in sides]
    assert len(mine) >= 3
    starting, benched, dropped = mine[:3]
    # Every club's usual XI starts, except the two we bench and drop; `starting` starts.
    starters = {c: [] for c in sides}
    for (i, slot), player in world.players.items():
        c = world.clubs[i].id
        if c in sides and slot in pw.STARTERS and player.id not in (benched, dropped):
            starters[c].append(player.id)
    if starting not in starters[club_of(starting)]:
        starters[club_of(starting)].append(starting)
    bench = {c: [benched] if club_of(benched) == c else [] for c in sides}
    add_lineup(
        session, first, "confirmed", starters, bench, rnd.deadline_at - timedelta(minutes=55)
    )
    session.commit()
    tasks.tick(rnd.deadline_at - timedelta(days=1))
    tasks.tick(rnd.deadline_at - timedelta(minutes=30))
    final = next(t for t in texts() if "Nog 30 minuten" in t)
    names = {p.id: p.name for p in world.players.values()}

    def line(pid: int) -> str:
        return next(x for x in final.splitlines() if x.startswith(names[pid] + " "))

    assert "✅ basis" in line(starting)
    assert "🟡 bank" in line(benched)
    assert "❌ niet in de selectie" in line(dropped)


def test_without_a_confirmed_lineup_the_final_call_says_so(session):
    world = cw.build(session)
    linked_user(session, world)
    rnd = world.rounds[5]
    tasks.tick(rnd.deadline_at - timedelta(days=1))
    tasks.tick(rnd.deadline_at - timedelta(minutes=30))
    final = next(t for t in texts() if "Nog 30 minuten" in t)
    assert "nog niet bevestigd" in final


# --- availability ------------------------------------------------------------------------------


def signal(session, world, player_id, status, source, observed, reason=None):
    session.add(m.AvailabilitySignal(
        season_id=world.season.id, player_id=player_id, source=source, subject=str(player_id),
        status=status, reason=reason, observed_at=observed, last_seen_at=observed,
        content_hash=f"{player_id}{status}{source}{observed}", provenance=source,
    ))  # fmt: skip
    session.commit()


def test_one_alert_per_availability_change_and_none_at_first_run(session):
    world = cw.build(session)
    linked_user(session, world)
    owned, other = cw.squad_ids(world)[0], world.players[(5, 5)].id
    t0 = world.rounds[5].deadline_at - timedelta(days=6)
    signal(session, world, owned, "doubtful", "fcupdate", t0 - timedelta(days=1), "injury")
    tasks.tick(t0)  # the first run only seeds the state
    assert rows("avail") == []
    signal(
        session, world, owned, "out", "blessuresenschorsingen", t0 + timedelta(minutes=5), "injury"
    )
    signal(session, world, other, "out", "blessuresenschorsingen", t0 + timedelta(minutes=5))
    tasks.tick(t0 + timedelta(minutes=10))
    tasks.tick(t0 + timedelta(minutes=11))
    avail = [t for t in texts() if "valt af" in t]
    assert len(avail) == 1 and world.players[(0, 0)].name in avail[0] and "blessure" in avail[0]
    # Another source saying the same thing is no news.
    signal(session, world, owned, "out", "fcupdate", t0 + timedelta(minutes=20), "injury")
    tasks.tick(t0 + timedelta(minutes=21))
    assert len([t for t in texts() if "valt af" in t]) == 1
    # fcupdate clearing him is no news while blessuresenschorsingen, which leads, says out.
    signal(session, world, owned, "available", "fcupdate", t0 + timedelta(hours=3))
    tasks.tick(t0 + timedelta(hours=3, minutes=1))
    assert [t for t in texts() if "weer fit" in t] == []
    signal(session, world, owned, "available", "blessuresenschorsingen", t0 + timedelta(hours=4))
    tasks.tick(t0 + timedelta(hours=4, minutes=1))
    assert len([t for t in texts() if "weer fit" in t]) == 1
    assert len(rows("avail")) == 2


def test_a_match_he_played_makes_him_fit_again(session):
    world = cw.build(session)
    linked_user(session, world)
    owned, bench = cw.squad_ids(world)[0], world.players[(5, 1)].id  # the bench never plays
    t0 = world.rounds[5].deadline_at - timedelta(days=6)
    signal(session, world, bench, "out", "fcupdate", t0 - timedelta(days=1))
    tasks.tick(t0)  # the first run only seeds the state
    signal(session, world, owned, "out", "fcupdate", t0 + timedelta(minutes=5), "injury")
    tasks.tick(t0 + timedelta(minutes=10))
    tasks.tick(t0 + timedelta(minutes=11))
    assert len([t for t in texts() if "valt af" in t]) == 1
    fixture = next(f for f in world.fixtures[5] if world.clubs[0].id in
                   (f.home_club_id, f.away_club_id))  # fmt: skip
    fixture.status, fixture.kickoff_at = "played", t0 + timedelta(days=1)
    session.add(m.Appearance(fixture_id=fixture.id, player_id=owned, club_id=world.clubs[0].id,
                             minutes=90, started=True, provenance="manual"))  # fmt: skip
    session.commit()
    tasks.tick(t0 + timedelta(days=1, hours=3))
    tasks.tick(t0 + timedelta(days=1, hours=3, minutes=1))
    assert len([t for t in texts() if "weer fit" in t]) == 1


# --- the owner's ops alerts ------------------------------------------------------------------


def test_owner_alerts_reach_the_owners_telegram_once_per_summary(session):
    world = cw.build(session)
    linked_user(session, world, "owner@example.nl", chat=42, owner=True)
    now = world.rounds[5].deadline_at - timedelta(days=5)
    with session_scope() as s:
        alerts.raise_alert(s, "stale", "agent", "no agent upload for 2 days", now=now)
    tasks.tick(now)
    tasks.tick(now + timedelta(minutes=1))
    assert [t for t in texts(42) if "stale" in t] == ["⚠️ <b>stale</b>: no agent upload for 2 days"]
    with session_scope() as s:
        alerts.raise_alert(s, "stale", "agent", "no agent upload for 3 days", now=now)
    tasks.tick(now + timedelta(minutes=2))
    assert len([t for t in texts(42) if "stale" in t]) == 2


# --- the webhook ----------------------------------------------------------------------------


@pytest.fixture
def client(session, monkeypatch):
    from topscout.settings import settings

    monkeypatch.setattr(settings(), "telegram_webhook_secret", "s3cret")
    session.commit()
    with TestClient(app_(), base_url="https://testserver") as c:
        yield c


def app_():
    from topscout.api.app import app

    return app


def update(text, chat=555):
    return {"update_id": 1, "message": {"chat": {"id": chat, "type": "private"}, "text": text,
                                        "from": {"username": "vriend"}}}  # fmt: skip


def test_the_webhook_needs_the_secret(client):
    assert client.post("/telegram/webhook", json=update("/start")).status_code == 401
    bad = client.post("/telegram/webhook", json=update("/start"),
                      headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"})  # fmt: skip
    assert bad.status_code == 401


def test_linking_a_chat_from_telegram(client, session):
    world = cw.build(session)
    user = cw.user(session)
    _, now = cw.run_before(session, world, 5)
    selection.set_squad(session, user.id, cw.squad_ids(world), now)
    code, _ = telegram.new_link_code(session, user.id, datetime.now(UTC))
    session.commit()
    h = {"X-Telegram-Bot-Api-Secret-Token": "s3cret"}
    res = client.post("/telegram/webhook", json=update(f"/start {code}"), headers=h)
    assert res.status_code == 200 and "Gekoppeld" in res.json()["text"]
    again = client.post("/telegram/webhook", json=update(f"/start {code}", chat=556), headers=h)
    assert "verlopen" in again.json()["text"]  # single use
    with session_scope() as s:
        assert s.get(m.TelegramLink, user.id).chat_id == 555
    stranger = client.post("/telegram/webhook", json=update("/advies", chat=999), headers=h)
    assert "niet gekoppeld" in stranger.json()["text"]
    mine = client.post("/telegram/webhook", json=update("/advies"), headers=h)
    assert mine.json()["method"] == "sendMessage"
    stop = client.post("/telegram/webhook", json=update("/stop"), headers=h)
    assert "Ontkoppeld" in stop.json()["text"]
    with session_scope() as s:
        assert s.get(m.TelegramLink, user.id).chat_id is None


def test_nothing_is_planned_for_an_unlinked_user_until_they_link(session):
    world = cw.build(session)
    user = cw.user(session)
    selection.set_squad(session, user.id, cw.squad_ids(world), pw.SEASON_START)
    session.commit()
    deadline = world.rounds[5].deadline_at
    tasks.tick(deadline - timedelta(days=3))
    assert rows() == []  # no row that could burn the key
    with session_scope() as s:
        s.add(m.TelegramLink(user_id=user.id, chat_id=1001, linked_at=deadline))
    tasks.tick(deadline - timedelta(minutes=30))
    assert sum("Nog 30 minuten" in t for t in texts()) == 1


def test_advies_shows_the_whole_lineup(session):
    from topscout.coach import recommend, teams
    from topscout.notify import bot

    world = cw.build(session)
    user = cw.user(session)
    session.add(m.TelegramLink(user_id=user.id, chat_id=777, linked_at=pw.SEASON_START))
    run, now = cw.run_before(session, world, 5)
    selection.set_squad(session, user.id, cw.squad_ids(world), now)
    team = teams.team_for(session, user.id, world.season.id)
    rec = recommend.recommend(session, team, world.rounds[5], run, now)
    reply = bot.handle(session, update("/advies", chat=777), now)
    text = reply["text"]
    assert "<b>Basis</b>" in text and "<b>Bank</b>" in text and "<b>Tribune</b>" in text
    assert text.count("(C)") == 1
    for pid in [*rec.starters, *rec.bench, *rec.tribune]:
        assert session.get(m.Player, pid).name in text
    assert all(f"{pos}:" in text for pos in ("GK", "DEF", "MID", "FWD"))


# --- email ---------------------------------------------------------------------------------------


def email_user(session, world, email="mail@example.nl", telegram_chat=None):
    user = cw.user(session, email)
    if telegram_chat:
        session.add(
            m.TelegramLink(user_id=user.id, chat_id=telegram_chat, linked_at=pw.SEASON_START)
        )
    session.get(m.NotificationPref, user.id).email = True
    selection.set_squad(session, user.id, cw.squad_ids(world), pw.SEASON_START)
    session.commit()
    return user


def mails(to="mail@example.nl") -> list[mail.Mail]:
    return [x for x in mail.outbox if x.to == to]


def test_email_reminders_reach_users_without_telegram(session):
    world = cw.build(session)
    email_user(session, world)
    deadline = world.rounds[5].deadline_at
    tasks.tick(deadline - timedelta(days=3))
    assert sorted(k.split(":", 1)[0] for k, _, _ in rows()) == ["final", "nudge"]
    assert all(k.endswith(":email") for k, _, _ in rows())
    tasks.tick(datetime(2026, 9, 4, 12, 0, tzinfo=UTC))  # 14:00 local
    tasks.tick(deadline - timedelta(minutes=30))
    nudge, final = mails()
    assert nudge.subject.startswith("Speelronde 5: deadline") and "<b>" not in nudge.text
    assert "Open TopScout" in nudge.html and "/instellingen" in nudge.html
    scorito = nudge.html.index("https://www.scorito.com/")
    assert "background:#111111" in nudge.html[scorito:] and scorito < nudge.html.index(
        "Open TopScout"
    )
    assert "Open Scorito: https://www.scorito.com/" in nudge.text
    assert final.subject.startswith("Nog 30 minuten")  # the clock icon is left out
    assert final.html.index("https://www.scorito.com/") < final.html.index("Open TopScout")
    assert final.sender == "TopScout <herinneringen@topscout.keyup.nl>"
    assert texts() == []  # no Telegram


def test_both_channels_get_each_message_once(session):
    world = cw.build(session)
    email_user(session, world, telegram_chat=2002)
    deadline = world.rounds[5].deadline_at
    tasks.tick(deadline - timedelta(days=3))
    tasks.tick(datetime(2026, 9, 4, 12, 0, tzinfo=UTC))
    tasks.tick(datetime(2026, 9, 4, 12, 5, tzinfo=UTC))
    assert len(texts(2002)) == 1 and len(mails()) == 1
    keyboard = telegram.message(2002, "x", telegram.sent[0].buttons)["reply_markup"]
    assert keyboard["inline_keyboard"] == [
        [{"text": "Open Scorito", "url": "https://www.scorito.com/"}],
        [{"text": "Open TopScout", "url": "https://topscout.keyup.nl/"}],
    ]
    round5 = [(k, sent) for k, sent, _ in rows("nudge") if f":{world.rounds[5].id}:" in k]
    assert len(round5) == 2 and all(sent for _, sent in round5)
    assert sorted(k.endswith(":email") for k, _ in round5) == [False, True]


def test_email_switched_off_after_planning_sends_nothing(session):
    world = cw.build(session)
    user = email_user(session, world)
    deadline = world.rounds[5].deadline_at
    tasks.tick(deadline - timedelta(days=3))
    with session_scope() as s:
        s.get(m.NotificationPref, user.id).email = False
    tasks.tick(datetime(2026, 9, 4, 12, 0, tzinfo=UTC))
    assert mails() == []
    assert "no_channel" in {reason for _, _, reason in rows("nudge")}


def test_availability_news_by_email(session):
    world = cw.build(session)
    email_user(session, world)
    owned = cw.squad_ids(world)[0]
    t0 = world.rounds[5].deadline_at - timedelta(days=6)
    signal(session, world, owned, "doubtful", "fcupdate", t0 - timedelta(days=1), "injury")
    tasks.tick(t0)  # seeds
    signal(
        session, world, owned, "out", "blessuresenschorsingen", t0 + timedelta(minutes=5), "injury"
    )
    tasks.tick(t0 + timedelta(minutes=10))
    [news] = [x for x in mails() if "valt af" in x.subject]
    assert news.subject.startswith(world.players[(0, 0)].name)


def test_pausing_a_source_drops_its_statements_without_news(session, monkeypatch):
    """2026-11-18: pausing fcupdate made 30 fcupdate-only players fit at once. Nobody said
    so; only a source that still speaks makes news."""
    world = cw.build(session)
    linked_user(session, world)
    owned, also = cw.squad_ids(world)[0], world.players[(5, 1)].id  # he never plays
    t0 = world.rounds[5].deadline_at - timedelta(days=6)
    signal(session, world, owned, "out", "fcupdate", t0 - timedelta(days=1), "injury")
    signal(session, world, also, "out", "blessuresenschorsingen", t0 - timedelta(days=1))
    tasks.tick(t0)  # the first run only seeds the state
    monkeypatch.setattr(plan.settings(), "paused_sources", "fcupdate")
    tasks.tick(t0 + timedelta(minutes=1))
    tasks.tick(t0 + timedelta(minutes=2))
    assert [t for t in texts() if "weer fit" in t] == []
    states = {s.player_id: s.status for s in session.scalars(select(m.AvailabilityState))}
    assert states[owned] == "available" and states[also] == "out"
    # The source still read speaks as before.
    signal(session, world, also, "available", "blessuresenschorsingen", t0 + timedelta(hours=1))
    tasks.tick(t0 + timedelta(hours=1, minutes=1))
    changes = session.scalars(select(m.AvailabilityChange.player_id)).all()
    assert changes == [also]


def test_last_seasons_statements_stop_counting_without_news(session):
    """A season starts clean (owner, 2026-11-19): a player last season's list left out
    counts as fit, as in the projections, and nobody is told he is fit again."""
    world = cw.build(session)
    linked_user(session, world)
    owned = cw.squad_ids(world)[0]
    t0 = world.rounds[5].deadline_at - timedelta(days=6)
    signal(session, world, owned, "out", "blessuresenschorsingen", t0 - timedelta(days=1))
    tasks.tick(t0)  # the first run only seeds the state
    last = m.Season(
        slug="2025-26", name="Eredivisie 2025-26", year_start=2025, provenance="scorito"
    )
    session.add(last)
    session.flush()
    session.execute(sql_update(m.AvailabilitySignal).values(season_id=last.id))
    session.commit()
    tasks.tick(t0 + timedelta(minutes=1))
    assert [t for t in texts() if "weer fit" in t] == []
    states = {s.player_id: s.status for s in session.scalars(select(m.AvailabilityState))}
    assert states[owned] == "available"
