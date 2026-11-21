"""The advice-changed alert (2026-11-21): when the advice a user was sent changes materially
before the deadline, one message 20 minutes later; nothing for bench order, a flip that
settles back, or advice the Week page already showed; the T-30 alert carries a late one."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from topscout import mail
from topscout.coach import recommend, round_selection, selection, teams
from topscout.core import models as m
from topscout.core.db import session_scope
from topscout.notify import telegram
from topscout.worker import tasks

import coach_world as cw
import projection_world as pw

CHAT = 3003
NUDGE = datetime(2026, 9, 4, 12, 0, tzinfo=UTC)  # 14:00 local; round 5's deadline is 20:00


@pytest.fixture(autouse=True)
def clean_sent():
    telegram.sent.clear()
    mail.outbox.clear()
    yield
    telegram.sent.clear()
    mail.outbox.clear()


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 9, 4, hour, minute, tzinfo=UTC)


def setup(session, *, advice_changes: bool = True):
    world = cw.build(session)
    user = cw.user(session)
    session.add(m.TelegramLink(user_id=user.id, chat_id=CHAT, linked_at=pw.SEASON_START))
    session.get(m.NotificationPref, user.id).advice_changes = advice_changes
    selection.set_squad(session, user.id, cw.squad_ids(world), pw.SEASON_START)
    team = teams.team_for(session, user.id, world.season.id)
    session.commit()
    return world, team


def advise(session, world, team, created, *, xi=None, bench=None, captain=None, score=(1, 0),
           players=None):  # fmt: skip
    """An advice row as the solver would store it; by default the first 11 start."""
    ids = cw.squad_ids(world)
    xi = xi or ids[:11]
    bench = bench or [p for p in ids if p not in xi][:4]
    tribune = [p for p in ids if p not in xi and p not in bench]
    fixture = world.fixtures[5][0]
    rec = m.Recommendation(
        user_id=team.user_id, team_id=team.id, round_id=world.rounds[5].id,
        roster_id=teams.current_roster(session, team.id).id, ruleset_version=1,
        ruleset_hash="x", engine_version="test", answer_hash=f"{created}", status="ok",
        starters=xi, bench=bench, tribune=tribune, captain_player_id=captain or xi[0],
        prediction={"fixture_id": fixture.id, "home_club_id": fixture.home_club_id,
                    "away_club_id": fixture.away_club_id,
                    "home": score[0], "away": score[1]},
        detail={"players": players or {}, "captain_factor": 2},
        created_at=created, checked_at=created,
    )  # fmt: skip
    session.add(rec)
    session.commit()
    return rec


def texts() -> list[str]:
    return [s.text for s in telegram.sent if s.chat_id == CHAT]


def advice_rows():
    with session_scope() as s:
        rows = s.scalars(
            select(m.Notification)
            .where(m.Notification.kind == "advice")
            .order_by(m.Notification.id)
        )
        return [(r.context["advice_id"], r.sent_at, r.cancel_reason) for r in rows]


def name(session, pid) -> str:
    return session.get(m.Player, pid).name


def friday(session, world, team):
    """The advice before the nudge, and the nudge sent."""
    first = advise(session, world, team, at(9))
    tasks.tick(NUDGE - timedelta(days=3))
    tasks.tick(NUDGE)
    assert len(texts()) == 1 and "Speelronde 5" in texts()[0]
    return first


def test_a_swap_in_the_xi_is_said_once_20_minutes_later_with_why(session):
    world, team = setup(session)
    first = friday(session, world, team)
    ids = cw.squad_ids(world)
    out, into = first.starters[10], first.bench[0]
    players = {
        str(out): {"xp": 29.57, "lineup": ["predicted:not_starting"]},
        str(into): {"xp": 36.65},
    }
    first.detail = {**first.detail, "players": {str(out): {"xp": 47.53}}}
    session.commit()
    xi = [*first.starters[:10], into]
    advise(session, world, team, at(14), xi=xi, players=players,
           bench=[out, *[p for p in ids if p not in xi and p != out][:3]])  # fmt: skip
    tasks.tick(at(14))
    tasks.tick(at(14, 19))
    assert len(texts()) == 1
    tasks.tick(at(14, 20))
    assert len(texts()) == 2
    msg = texts()[1]
    assert msg.startswith("🔁 <b>Advies gewijzigd</b> · speelronde 5")
    assert f"Erin: <b>{name(session, into)}</b>" in msg and "36,6 verwacht" in msg
    assert f"Eruit: <b>{name(session, out)}</b>" in msg
    assert "47,5 → 29,6, verwachte opstelling: niet in de basis" in msg
    assert "Kapitein: ongewijzigd" in msg and "<b>Basis</b>" in msg
    for minute in (21, 40):
        tasks.tick(at(14, minute))
    assert len(texts()) == 2


def test_a_flip_that_settles_back_says_nothing(session):
    world, team = setup(session)
    first = friday(session, world, team)
    swapped = [*first.starters[:10], first.bench[0]]
    advise(session, world, team, at(14), xi=swapped)
    tasks.tick(at(14))
    advise(session, world, team, at(14, 10), xi=list(first.starters), bench=list(first.bench))
    tasks.tick(at(14, 10))
    tasks.tick(at(14, 20))
    tasks.tick(at(14, 40))
    assert len(texts()) == 1
    assert [reason for _, _, reason in advice_rows()] == ["superseded"]


def test_bench_order_alone_is_no_change(session):
    world, team = setup(session)
    first = friday(session, world, team)
    advise(session, world, team, at(14), xi=list(first.starters), bench=first.bench[::-1])
    tasks.tick(at(14))
    tasks.tick(at(14, 30))
    assert len(texts()) == 1 and advice_rows() == []


def test_a_second_change_is_measured_from_the_last_message(session):
    world, team = setup(session)
    first = friday(session, world, team)
    swapped = [*first.starters[:10], first.bench[0]]
    advise(session, world, team, at(14), xi=swapped)
    tasks.tick(at(14))
    tasks.tick(at(14, 20))
    assert len(texts()) == 2
    advise(session, world, team, at(15), xi=swapped, captain=swapped[1], score=(2, 1))
    tasks.tick(at(15))
    tasks.tick(at(15, 20))
    assert len(texts()) == 3
    msg = texts()[2]
    assert "Erin:" not in msg and "Eruit:" not in msg
    assert f"Kapitein: <b>{name(session, swapped[1])}</b>" in msg and "was <b>" in msg
    assert "<b>2-1</b> (was 1-0)" in msg


def test_advice_the_week_page_showed_needs_no_message(session):
    world, team = setup(session)
    friday(session, world, team)
    ids = cw.squad_ids(world)
    later = advise(session, world, team, at(14), xi=[*ids[:10], ids[11]])
    tasks.tick(at(14))
    round_selection.seen(session, team, world.rounds[5], later, at(14, 5))
    session.commit()
    tasks.tick(at(14, 20))
    assert len(texts()) == 1
    assert [reason for _, _, reason in advice_rows()] == ["seen"]


def test_without_an_advice_message_or_with_the_switch_off_nothing_is_said(session):
    world, team = setup(session, advice_changes=False)
    first = friday(session, world, team)
    advise(session, world, team, at(14), xi=[*first.starters[:10], first.bench[0]])
    tasks.tick(at(14))
    tasks.tick(at(14, 30))
    assert len(texts()) == 1 and advice_rows() == []


def test_a_late_change_is_left_to_the_t30_alert(session):
    world, team = setup(session)
    first = friday(session, world, team)
    into = first.bench[0]
    advise(session, world, team, at(17, 0), xi=[*first.starters[:10], into])
    tasks.tick(at(17, 0))
    tasks.tick(at(17, 20))
    assert len(texts()) == 1 and advice_rows() == []
    tasks.tick(at(17, 30))
    final = texts()[1]
    assert final.startswith("⏰ <b>Nog 30 minuten</b>")
    assert "<b>Advies gewijzigd</b>" in final and f"Erin: <b>{name(session, into)}</b>" in final


def test_advice_change_counts_xi_captain_and_score_only(session):
    world, team = setup(session)
    ids = cw.squad_ids(world)
    a = advise(session, world, team, at(9))
    same_xi = advise(session, world, team, at(10), bench=ids[11:15][::-1])
    assert recommend.advice_change(a, same_xi) is None
    captain = advise(session, world, team, at(11), captain=ids[1])
    assert recommend.advice_change(a, captain).captain == (ids[0], ids[1])
    score = advise(session, world, team, at(12), score=(0, 0))
    change = recommend.advice_change(a, score)
    assert change.prediction is not None and not change.came_in and change.captain is None
