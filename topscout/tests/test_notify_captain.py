"""The captain alert (owner, 2026-10-19): from the confirmed lineup of the captain's match,
whether he starts, and when he doesn't, whom of the user's XI to switch to before his
kickoff. Round 5 of the test world: the deadline (Friday 18:00 UTC) is C0–C4's kickoff,
C5–C3 plays Saturday 14:00 UTC (16:00 local), C1–C2 Sunday 10:00 UTC (12:00 local)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from topscout import mail
from topscout.coach import recommend, selection, sync, teams
from topscout.core import models as m
from topscout.core.db import session_scope
from topscout.notify import captain, plan, telegram
from topscout.worker import tasks

import coach_world as cw
import projection_world as pw

CHAT = 1001


@pytest.fixture(autouse=True)
def clean_sent():
    telegram.sent.clear()
    mail.outbox.clear()
    yield
    telegram.sent.clear()
    mail.outbox.clear()


def texts() -> list[str]:
    return [s.text for s in telegram.sent if s.chat_id == CHAT]


def captain_rows():
    with session_scope() as s:
        return [
            (r.key, r.sent_at, r.cancel_reason)
            for r in s.scalars(select(m.Notification).where(m.Notification.kind == "captain"))
        ]


class Round5:
    """A user with the test squad, the live run before round 5, and its advice."""

    def __init__(self, session):
        self.session = session
        self.world = world = cw.build(session)
        self.user = cw.user(session, "vriend@example.nl")
        session.add(m.TelegramLink(user_id=self.user.id, chat_id=CHAT, linked_at=pw.SEASON_START))
        selection.set_squad(session, self.user.id, cw.squad_ids(world), pw.SEASON_START)
        self.rnd = world.rounds[5]
        run, now = cw.run_before(session, world, 5)
        team = teams.team_for(session, self.user.id, world.season.id)
        self.advice = recommend.recommend(session, team, self.rnd, run, now)
        self.saturday, self.sunday = sorted(world.fixtures[5], key=lambda f: f.kickoff_at)[1:]
        session.commit()

    def p(self, club: int, slot: int) -> int:
        return self.world.players[(club, slot)].id

    def name(self, pid: int) -> str:
        return self.session.get(m.Player, pid).name

    def sync(self, xi: list[int], captain_id: int) -> None:
        """What the user fielded, synced an hour after the deadline."""
        body = cw.payload(self.world, 5, xi=xi, captain=captain_id)
        sync.apply(self.session, self.user.id, body, "bookmarklet",
                   self.rnd.deadline_at + timedelta(hours=1))  # fmt: skip
        self.session.commit()

    def lineup(self, fixture, observed, *, bench=(), out=(), sides=None, source="sportsgambler"):
        """A confirmed lineup: every club's usual XI starts, except who is benched or out;
        `sides` limits it to some clubs (the other side not covered yet)."""
        clubs = sides or (fixture.home_club_id, fixture.away_club_id)
        lu = m.Lineup(
            fixture_id=fixture.id, source=source, kind="confirmed", observed_at=observed,
            last_seen_at=observed, content_hash=f"{fixture.id}{source}{observed}",
            provenance=source,
        )  # fmt: skip
        self.session.add(lu)
        self.session.flush()
        for (i, slot), player in self.world.players.items():
            club = self.world.clubs[i].id
            if club not in clubs or player.id in out:
                continue
            side = "home" if club == fixture.home_club_id else "away"
            if player.id in bench:
                role = "bench"
            elif slot in pw.STARTERS:
                role = "starting"
            else:
                continue
            self.session.add(m.LineupPlayer(lineup_id=lu.id, side=side, role=role,
                                            player_id=player.id, name=player.name))  # fmt: skip
        self.session.commit()


# The default synced XI (cw.payload) with C3's forward up front: GK and two DEF, two MID and
# the third FWD of C0 (in the deadline match), the rest of C1, C2's and C3's forwards.
def xi_with_c3(r: Round5) -> list[int]:
    ids = cw.squad_ids(r.world)
    return [ids[0], *ids[2:6], *ids[7:10], ids[14], ids[15], r.p(3, 9)]


def test_a_captain_in_the_lineup_gets_a_confirmation(session):
    r = Round5(session)
    cap = r.p(2, 9)  # C2 plays Sunday
    r.sync(xi_with_c3(r), cap)
    kickoff = r.sunday.kickoff_at
    tasks.tick(kickoff - timedelta(minutes=50))
    assert texts() == []  # no lineup yet
    r.lineup(r.sunday, kickoff - timedelta(minutes=45))
    tasks.tick(kickoff - timedelta(minutes=44))
    [text] = texts()
    assert text.startswith(f"✅ Kapitein <b>{r.name(cap)}</b> staat in de basis (C1–C2, 12:00).")
    assert "de kapitein uit je laatste sync" in text


def test_a_captain_on_the_bench_gets_a_warning_and_the_best_alternatives(session):
    r = Round5(session)
    cap = r.p(3, 9)  # C3 plays Saturday 16:00 local
    r.sync(xi_with_c3(r), cap)
    kickoff = r.saturday.kickoff_at
    r.lineup(r.saturday, kickoff - timedelta(minutes=40), bench={cap})
    tasks.tick(kickoff - timedelta(minutes=39))
    [text] = texts()
    lines = text.splitlines()
    assert lines[0] == (
        f"⚠️ Kapitein <b>{r.name(cap)}</b> speelt niet (op de bank). Wissel je kapitein vóór 16:00!"
    )
    assert "<b>Beste vervangers</b> (×2)" in text
    options = [x for x in lines if "C1–C2 zo 6 sep 12:00" in x]
    assert len(options) == 2  # C0 already played on Friday: none of them is offered
    assert all("⏳ nog niet bevestigd" in x for x in options)


def test_a_captain_left_out_of_the_squad_is_not_playing(session):
    r = Round5(session)
    cap = r.p(3, 9)
    r.sync(xi_with_c3(r), cap)
    kickoff = r.saturday.kickoff_at
    r.lineup(r.saturday, kickoff - timedelta(minutes=40), out={cap})
    tasks.tick(kickoff - timedelta(minutes=39))
    [text] = texts()
    assert f"Kapitein <b>{r.name(cap)}</b> speelt niet (niet in de selectie)" in text


def test_without_a_sync_after_the_deadline_the_advised_captain_is_checked(session):
    r = Round5(session)
    cap = r.p(1, 9)  # the advice named C1's forward (Sunday)
    with session_scope() as s:
        s.get(m.Recommendation, r.advice.id).captain_player_id = cap
    kickoff = r.sunday.kickoff_at
    r.lineup(r.sunday, kickoff - timedelta(minutes=45), bench={cap})
    tasks.tick(kickoff - timedelta(minutes=44))
    [text] = texts()
    assert f"Kapitein <b>{r.name(cap)}</b> speelt niet (op de bank)" in text
    assert "de kapitein uit het TopScout-advies (geen sync na de deadline)" in text
    # The alternatives come from the advised XI: C1's starters in this very match.
    options = text.split("<b>Beste vervangers</b>")[1].splitlines()[1:]
    assert len(options) == 2 and all("✅ basis" in x for x in options)
    assert not any(r.name(cap) in x for x in options)


def test_a_lineup_that_only_shows_after_kickoff_sends_nothing(session):
    r = Round5(session)
    cap = r.p(3, 9)
    r.sync(xi_with_c3(r), cap)
    kickoff = r.saturday.kickoff_at
    r.lineup(r.saturday, kickoff + timedelta(minutes=2), bench={cap})
    for minutes in (3, 10, 60):
        tasks.tick(kickoff + timedelta(minutes=minutes))
    assert texts() == [] and captain_rows() == []


def test_a_message_planned_before_kickoff_but_due_after_it_is_cancelled(session):
    r = Round5(session)
    cap = r.p(3, 9)
    r.sync(xi_with_c3(r), cap)
    kickoff = r.saturday.kickoff_at
    r.lineup(r.saturday, kickoff - timedelta(minutes=5), bench={cap})
    with session_scope() as s:
        assert plan.plan_captains(s, kickoff - timedelta(minutes=1)) == 1
    tasks.tick(kickoff)  # the worker sends only from kickoff on
    assert texts() == [] and [reason for *_, reason in captain_rows()] == ["too_late"]


def test_alternatives_rank_confirmed_starters_by_points_per_start_and_the_rest_by_xp(session):
    r = Round5(session)
    cap = r.p(3, 9)
    r.sync(xi_with_c3(r), cap)
    kickoff = r.saturday.kickoff_at
    now = kickoff - timedelta(minutes=30)
    r.lineup(r.saturday, now - timedelta(minutes=10), bench={cap})
    # Sunday's C1 side is already out (C2's isn't): C1's left back on the bench.
    benched = r.p(1, 2)
    r.lineup(r.sunday, now - timedelta(minutes=5), bench={benched},
             sides=(r.world.clubs[1].id,))  # fmt: skip
    rnd = session.get(m.Round, r.rnd.id)
    ck = captain.checked(session, teams.team_for(session, r.user.id, r.world.season.id), rnd)
    assert ck.source == "sync" and ck.player_id == cap
    options = captain.alternatives(session, rnd, ck, now, limit=20)
    ids = [o.call.player_id for o in options]
    c0 = {pl.id for (i, _), pl in r.world.players.items() if i == 0}
    assert not c0 & set(ids)  # their match kicked off at the deadline
    assert benched not in ids and cap not in ids
    assert {o.call.confirmed for o in options} == {"starting", None}
    run_id = session.get(m.Recommendation, r.advice.id).projection_run_id  # the only run
    proj = {
        row.player_id: row
        for row in session.scalars(
            select(m.PlayerRoundProjection).where(
                m.PlayerRoundProjection.projection_run_id == run_id,
                m.PlayerRoundProjection.round_id == rnd.id,
            )
        )
    }
    for o in options:
        row = proj[o.call.player_id]
        if o.call.confirmed == "starting":
            [entry] = [f for f in row.components["fixtures"] if f["fixture"] == r.sunday.id]
            assert o.points == pytest.approx(entry["pts_start"] * 2)
        else:
            assert o.points == pytest.approx(float(row.xp) * 2)
    assert [o.points for o in options] == sorted((o.points for o in options), reverse=True)
    # The message shows the best two, in that order.
    tasks.tick(now)
    [text] = texts()
    listed = [x for x in text.splitlines() if "C1–C2" in x]
    assert [x.split(" (")[0] for x in listed] == [r.name(p) for p in ids[:2]]


def test_the_alert_goes_once_per_round_and_match_on_each_channel(session):
    r = Round5(session)
    cap = r.p(3, 9)
    r.sync(xi_with_c3(r), cap)
    with session_scope() as s:
        s.get(m.NotificationPref, r.user.id).email = True
    kickoff = r.saturday.kickoff_at
    r.lineup(r.saturday, kickoff - timedelta(minutes=45), bench={cap})
    tasks.tick(kickoff - timedelta(minutes=44))
    # Scorito's copy comes in later, then sportsgambler's again: still one message.
    r.lineup(r.saturday, kickoff - timedelta(minutes=30), bench={cap}, source="scorito")
    for minutes in (29, 20, 10, 1):
        tasks.tick(kickoff - timedelta(minutes=minutes))
    assert len(texts()) == 1
    assert len([x for x in mail.outbox if x.to == "vriend@example.nl"]) == 1
    assert sorted(k for k, *_ in captain_rows()) == [
        f"captain:{r.user.id}:{r.rnd.id}:{r.saturday.id}",
        f"captain:{r.user.id}:{r.rnd.id}:{r.saturday.id}:email",
    ]


def test_switched_off_means_no_captain_alert(session):
    r = Round5(session)
    cap = r.p(3, 9)
    r.sync(xi_with_c3(r), cap)
    with session_scope() as s:
        s.get(m.NotificationPref, r.user.id).captain = False
    kickoff = r.saturday.kickoff_at
    r.lineup(r.saturday, kickoff - timedelta(minutes=45), bench={cap})
    tasks.tick(kickoff - timedelta(minutes=44))
    assert texts() == [] and captain_rows() == []
