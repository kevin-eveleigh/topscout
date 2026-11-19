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
    r.lineup(r.saturday, kickoff - timedelta(minutes=40), out={cap}, bench={r.p(3, 1)})
    tasks.tick(kickoff - timedelta(minutes=39))
    [text] = texts()
    assert f"Kapitein <b>{r.name(cap)}</b> speelt niet (niet in de selectie)" in text


def test_a_captain_missing_from_an_xi_without_its_bench_is_not_starting(session):
    """An XI without a bench can't prove he is out of the squad (owner, 2026-11-19)."""
    r = Round5(session)
    cap = r.p(3, 9)
    r.sync(xi_with_c3(r), cap)
    kickoff = r.saturday.kickoff_at
    r.lineup(r.saturday, kickoff - timedelta(minutes=40), out={cap})
    tasks.tick(kickoff - timedelta(minutes=39))
    [text] = texts()
    assert f"Kapitein <b>{r.name(cap)}</b> speelt niet (niet in de basis)" in text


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


# --- the captain early warning (slice 7) ---------------------------------------------------------


@pytest.fixture
def news_on(monkeypatch):
    s = tasks.settings()
    monkeypatch.setattr(s, "news_enabled", True)
    monkeypatch.setattr(s, "news_feed", "everyone")


class News:
    """Sources and claims about round 5 in the captain world."""

    def __init__(self, r: Round5):
        self.r = r
        self.n = 0
        at = pw.SEASON_START
        self.sources = {}
        for name, trust in (("1908.nl", "trusted"), ("ED", "trusted"), ("VI", "watch")):
            src = m.NewsSource(
                name=name,
                base_url=f"https://www.{name.lower()}",
                kind="club_blog",
                discovery="rss",
                discovery_url=f"https://www.{name.lower()}/feed",
                enabled=True,
                trust=trust,
                created_at=at,
                updated_at=at,
            )
            r.session.add(src)
            r.session.flush()
            art = m.NewsArticle(
                source_id=src.id, url=f"https://www.{name.lower()}/a", discovered_at=at
            )
            r.session.add(art)
            r.session.flush()
            self.sources[name] = (src, art)
        r.session.commit()

    def claim(self, source, player_id, fixture, value, at, **kw):
        src, art = self.sources[source]
        self.n += 1
        kind = "role" if value in ("start", "bench", "not_in_squad") else "availability"
        club = self.r.session.scalar(
            select(m.MarketListing.club_id).where(m.MarketListing.player_id == player_id).limit(1)
        )
        c = m.NewsClaim(
            article_id=art.id,
            source_id=src.id,
            player_id=player_id,
            club_id=club,
            fixture_id=fixture.id,
            kind=kind,
            value=value,
            quote=f"citaat {self.n}",
            observation_type="x",
            first_seen_at=at,
            available_at=at,
            ordering_at=at,
            extractor_version="t",
            claim_key=f"k{self.n}",
            created_at=at,
            **kw,
        )
        self.r.session.add(c)
        self.r.session.commit()
        return c


def news_rows(kind="captain_news"):
    with session_scope() as s:
        return [
            (r.key, r.sent_at is not None, r.cancel_reason, r.context)
            for r in s.scalars(select(m.Notification).where(m.Notification.kind == kind))
        ]


def test_a_trusted_bench_report_warns_after_the_deadline_once(session, news_on):
    r = Round5(session)
    news = News(r)
    cap = r.p(3, 9)
    deadline = r.rnd.deadline_at
    news.claim("1908.nl", cap, r.saturday, "bench", deadline - timedelta(hours=20))
    tasks.tick(deadline - timedelta(hours=1))
    assert texts() == []  # before the deadline the feed covers it
    r.sync(xi_with_c3(r), cap)
    tasks.tick(deadline + timedelta(hours=2))
    [text] = texts()
    assert text.startswith(
        f"📰 <b>Vroeg bericht</b> over je kapitein: 1908.nl meldt dat "
        f"<b>{r.name(cap)}</b> op de bank begint (C5–C3, za 5 sep 16:00)."
    )
    assert "“citaat 1”" in text and "de bevestigde opstelling volgt" in text
    (row,) = news_rows()
    assert row[3]["claim"]["source"] == "1908.nl" and row[3]["claim"]["value"] == "bench"
    # The same news again, from another trusted source: no second message.
    news.claim("ED", cap, r.saturday, "not_in_squad", deadline + timedelta(hours=3))
    tasks.tick(deadline + timedelta(hours=4))
    assert len(texts()) == 1


def test_rumours_and_doubtful_reports_never_warn(session, news_on):
    r = Round5(session)
    news = News(r)
    cap = r.p(3, 9)
    deadline = r.rnd.deadline_at
    news.claim("VI", cap, r.saturday, "bench", deadline + timedelta(hours=1))
    news.claim("1908.nl", cap, r.saturday, "doubtful", deadline + timedelta(hours=1))
    r.sync(xi_with_c3(r), cap)
    tasks.tick(deadline + timedelta(hours=2))
    assert texts() == [] and news_rows() == []


def test_switched_off_or_owner_only_a_friend_hears_nothing(session, monkeypatch):
    r = Round5(session)
    news = News(r)
    cap = r.p(3, 9)
    news.claim("1908.nl", cap, r.saturday, "bench", r.rnd.deadline_at + timedelta(hours=1))
    r.sync(xi_with_c3(r), cap)
    tasks.tick(r.rnd.deadline_at + timedelta(hours=2))  # news off
    monkeypatch.setattr(tasks.settings(), "news_enabled", True)  # on, feed for the owner only
    tasks.tick(r.rnd.deadline_at + timedelta(hours=3))
    assert texts() == [] and news_rows() == []


def test_a_trusted_start_after_the_warning_sends_one_correction(session, news_on):
    r = Round5(session)
    news = News(r)
    cap = r.p(3, 9)
    deadline = r.rnd.deadline_at
    news.claim("1908.nl", cap, r.saturday, "bench", deadline + timedelta(hours=1))
    r.sync(xi_with_c3(r), cap)
    tasks.tick(deadline + timedelta(hours=2))
    news.claim("1908.nl", cap, r.saturday, "start", deadline + timedelta(hours=5))
    with session_scope() as s:  # the claim rules supersede the bench claim
        s.execute(
            m.NewsClaim.__table__.update()
            .where(m.NewsClaim.value == "bench")
            .values(status="superseded")
        )
    tasks.tick(deadline + timedelta(hours=6))
    tasks.tick(deadline + timedelta(hours=7))
    _, fix = texts()
    assert fix.startswith(
        f"↩️ <b>Correctie</b>: 1908.nl meldt nu dat <b>{r.name(cap)}</b> in de basis begint"
    )
    assert len(news_rows("captain_news_fix")) == 1


def test_fit_again_next_to_a_standing_bench_report_corrects_nothing(session, news_on):
    r = Round5(session)
    news = News(r)
    cap = r.p(3, 9)
    deadline = r.rnd.deadline_at
    news.claim("1908.nl", cap, r.saturday, "out", deadline + timedelta(hours=1), reason="injury")
    news.claim("ED", cap, r.saturday, "bench", deadline + timedelta(hours=1, minutes=5))
    r.sync(xi_with_c3(r), cap)
    tasks.tick(deadline + timedelta(hours=2))
    # "traint weer mee" while ED still has him on the bench: he still doesn't start (R11).
    news.claim("1908.nl", cap, r.saturday, "available", deadline + timedelta(hours=4))
    tasks.tick(deadline + timedelta(hours=5))
    assert len(texts()) == 1 and news_rows("captain_news_fix") == []


def test_a_withdrawn_triggering_report_sends_one_correction(session, news_on):
    r = Round5(session)
    news = News(r)
    cap = r.p(3, 9)
    deadline = r.rnd.deadline_at
    claim = news.claim("1908.nl", cap, r.saturday, "bench", deadline + timedelta(hours=1))
    r.sync(xi_with_c3(r), cap)
    tasks.tick(deadline + timedelta(hours=2))
    with session_scope() as s:
        s.get(m.NewsClaim, claim.id).status = "withdrawn"
    tasks.tick(deadline + timedelta(hours=3))
    assert "heeft het bericht over" in texts()[-1] and len(texts()) == 2


def test_the_confirmed_lineup_alert_still_follows_an_early_warning(session, news_on):
    r = Round5(session)
    news = News(r)
    cap = r.p(3, 9)
    kickoff = r.saturday.kickoff_at
    news.claim("1908.nl", cap, r.saturday, "bench", r.rnd.deadline_at + timedelta(hours=1))
    r.sync(xi_with_c3(r), cap)
    tasks.tick(r.rnd.deadline_at + timedelta(hours=2))
    r.lineup(r.saturday, kickoff - timedelta(minutes=40), bench={cap})
    tasks.tick(kickoff - timedelta(minutes=39))
    early, confirmed = texts()
    assert early.startswith("📰") and confirmed.startswith("⚠️ Kapitein")


def test_alternatives_leave_out_trusted_adverse_reports_and_mark_rumours(session, news_on):
    r = Round5(session)
    news = News(r)
    cap = r.p(3, 9)
    r.sync(xi_with_c3(r), cap)
    now = r.saturday.kickoff_at - timedelta(minutes=39)
    team = teams.team_for(session, r.user.id, r.world.season.id)
    ck = captain.checked(session, team, r.rnd)
    before = [o.call.player_id for o in captain.alternatives(session, r.rnd, ck, now)]
    assert len(before) == 2
    news.claim("1908.nl", before[0], r.sunday, "out", now - timedelta(hours=3), reason="injury")
    news.claim("VI", before[1], r.sunday, "bench", now - timedelta(hours=2))
    after = captain.alternatives(session, r.rnd, ck, now)
    assert before[0] not in [o.call.player_id for o in after]
    marked = next(o for o in after if o.call.player_id == before[1])
    assert marked.rumour == "VI: begint op de bank"


def test_without_news_the_alternatives_are_unchanged(session, monkeypatch):
    r = Round5(session)
    news = News(r)
    cap = r.p(3, 9)
    r.sync(xi_with_c3(r), cap)
    now = r.saturday.kickoff_at - timedelta(minutes=39)
    team = teams.team_for(session, r.user.id, r.world.season.id)
    ck = captain.checked(session, team, r.rnd)
    plain = captain.alternatives(session, r.rnd, ck, now)
    news.claim("1908.nl", plain[0].call.player_id, r.sunday, "out", now - timedelta(hours=3))
    assert captain.alternatives(session, r.rnd, ck, now) == plain  # the switch is off
