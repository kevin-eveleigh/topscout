"""The round selection's one owner: which advice a round is judged on, whose captain the
captain alert checks, and what counts as unconfirmed, the same answer for every reader."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from test_coach_lineup import advised
from test_coach_results import play_round

from topscout.coach import results, round_selection
from topscout.core import models as m
from topscout.notify import captain as captaincy


def a_second_advice(session, rec, *, captain: int, at: datetime) -> m.Recommendation:
    cols = {c.key: getattr(rec, c.key) for c in m.Recommendation.__table__.columns if c.key != "id"}
    other = m.Recommendation(**{**cols, "captain_player_id": captain, "answer_hash": "x",
                                "created_at": at, "checked_at": at})  # fmt: skip
    session.add(other)
    session.flush()
    return other


def test_the_stored_advice_is_judged_by_scoring_and_the_captain_alert_alike(session):
    """A later advice before the deadline that was never stored (a deadline moved earlier
    after it, say): scoring, the editor and the captain alert all judge on the stored one."""
    world, _, team, rnd, rec, now = advised(session)
    captain = next(p for p in rec.starters if p != rec.captain_player_id)
    a_second_advice(session, rec, captain=captain, at=now + timedelta(minutes=5))
    sel = round_selection.of(session, team.id, rnd.id)
    assert sel.recommendation_id == rec.id
    assert round_selection.judged_advice(session, team.id, rnd, sel) == rec
    ck = captaincy.checked(session, team, rnd)
    assert ck.source == "advice" and ck.player_id == rec.captain_player_id
    play_round(session, world, 5)
    results.score_round(session, rnd, rnd.deadline_at + timedelta(days=3), team_id=team.id)
    assert sel.recommended_points is not None


def test_without_a_stored_advice_the_last_before_the_deadline_is_judged(session):
    _, _, team, rnd, rec, _ = advised(session)
    sel = round_selection.of(session, team.id, rnd.id)
    sel.recommendation_id = None
    session.flush()
    assert round_selection.judged_advice(session, team.id, rnd, sel) == rec
    assert round_selection.judged_advice(session, team.id, rnd, None) == rec


def test_advice_without_a_lineup_is_no_judged_advice(session):
    _, _, team, rnd, rec, _ = advised(session)
    rec.status = "no_lineup"
    session.flush()
    sel = round_selection.of(session, team.id, rnd.id)
    assert round_selection.judged_advice(session, team.id, rnd, sel) is None
    assert captaincy.checked(session, team, rnd) is None


AT = datetime(2026, 11, 1, 12, tzinfo=UTC)


@pytest.mark.parametrize(
    ("source", "status", "locked_at", "counts", "unconfirmed"),
    [
        (None, "recommended", None, False, False),  # nothing entered
        ("manual", "submitted", None, True, False),  # the user's own word, whenever
        ("manual", "locked", AT, True, False),
        ("sync", "submitted", None, False, True),  # provisional: before the deadline
        ("sync", "locked", AT, True, False),  # confirmed after the deadline
        ("sync", "scored", None, False, True),  # scored as last synced
        ("sync", "scored", AT, True, False),
    ],
)
def test_whose_captain_counts_and_what_is_unconfirmed(source, status, locked_at, counts,
                                                       unconfirmed):  # fmt: skip
    sel = m.RoundSelection(source=source, status=status, locked_at=locked_at, updated_at=AT)
    assert round_selection.counts_for_captain(sel) is counts
    assert round_selection.unconfirmed(sel) is unconfirmed
    assert round_selection.counts_for_captain(None) is False
