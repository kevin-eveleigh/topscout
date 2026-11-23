"""Every kind of message the outbox sends, and what holds for all of its rows: the switch a
user turns it off with, how long an unsent one stays worth sending, and whether it belongs
to a round's deadline. Planning a kind (`notify.plan`) and writing its text
(`notify.render`) stay with their phase; this table is what they share.

The switch is read twice: when a row is planned (`plan.audience`) and again when it is
sent (`outbox.send_due`), because reminders are planned up to 8 days ahead. Checking at
send time rather than cancelling on the switch means turning it off and on again before
the message is due loses nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from topscout.core import models as m


@dataclass(frozen=True)
class Kind:
    switch: str | None  # the NotificationPref column; None: the owner's ops alerts
    stale: timedelta | None = None  # unsent this long after it was due: cancelled "stale"
    deadline: bool = False  # before a round's deadline: void once it moves or passes


KINDS: dict[str, Kind] = {
    "nudge": Kind("nudge", deadline=True),
    "advice": Kind("advice_changes", deadline=True),
    "final": Kind("final_call", deadline=True),
    "moved": Kind("deadline_moves", stale=timedelta(hours=12), deadline=True),
    # An availability alert a day late helps nobody.
    "avail": Kind("availability", stale=timedelta(hours=12)),
    "captain": Kind("captain"),
    "captain_news": Kind("captain_news"),
    "captain_news_fix": Kind("captain_news"),  # the correction follows its warning's switch
    "ops": Kind(None, stale=timedelta(days=2)),
}


def switched_on(pref: m.NotificationPref | None, kind: str) -> bool:
    """Whether this user wants this kind (every switch is on until they turn it off)."""
    switch = KINDS[kind].switch
    return switch is None or pref is None or getattr(pref, switch) is not False
