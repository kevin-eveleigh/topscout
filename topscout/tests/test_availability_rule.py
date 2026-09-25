"""The statement that counts per player across sources (core.availability, owner
2026-09-25): blessuresenschorsingen leads, fcupdate fills, a match played voids."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from topscout.core.availability import effective

T0 = datetime(2026, 10, 1, 12, tzinfo=UTC)
B, F = "blessuresenschorsingen", "fcupdate"


@dataclass(frozen=True)
class St:
    player_id: int
    source: str
    status: str
    observed_at: datetime
    listed: bool = True
    expected_return: date | None = None


def at(hours: float) -> datetime:
    return T0 + timedelta(hours=hours)


def test_blessures_leads_whatever_changed_last():
    got = effective([St(1, B, "doubtful", at(0)), St(1, F, "out", at(1))], {})
    assert got[1].source == B and got[1].status == "doubtful"
    # A graded 100% on blessuresenschorsingen beats fcupdate's out too (Kasius, 09-25).
    got = effective([St(2, F, "out", at(0)), St(2, B, "available", at(1))], {})
    assert got[2].status == "available"


def test_fcupdate_fills_where_blessures_says_nothing():
    got = effective([St(1, F, "out", at(0))], {})
    assert got[1].source == F
    stopped = [St(1, B, "out", at(0)), St(1, F, "out", at(0)), St(1, B, "available", at(2), False)]
    assert effective(stopped, {})[1].source == F
    assert effective([St(1, B, "out", at(0)), St(1, B, "available", at(2), False)], {}) == {}


def test_a_match_played_voids_a_statement_until_the_source_changes_it():
    stale = [St(1, B, "out", at(0)), St(1, F, "out", at(0))]
    assert effective(stale, {1: at(24)}) == {}  # he played after both said out
    assert effective(stale, {1: at(-24)})[1].source == B  # he played before: it stands
    # The source restating something new after the match counts again.
    restated = [*stale, St(1, F, "doubtful", at(30))]
    assert effective(restated, {1: at(24)})[1].status == "doubtful"
    # Only blessures is voided: fcupdate, made after the match, fills.
    mixed = [St(1, B, "out", at(0)), St(1, F, "out", at(30))]
    assert effective(mixed, {1: at(24)})[1].source == F


def test_a_match_on_or_after_the_expected_return_voids_it_too():
    # Linssen, 2026-09-25: fcupdate first seen 09-23 saying back 09-12; he played 09-20.
    listed = St(1, F, "doubtful", at(0), expected_return=date(2026, 9, 12))
    assert effective([listed], {1: datetime(2026, 9, 20, 14, tzinfo=UTC)}) == {}
    assert effective([listed], {1: datetime(2026, 9, 12, 14, tzinfo=UTC)}) == {}  # that day
    assert effective([listed], {1: datetime(2026, 9, 11, 14, tzinfo=UTC)})[1] == listed
