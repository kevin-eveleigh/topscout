"""Each player's effective availability across sources: one rule, read by the projection
model and by the availability alerts alike.

Owner, 2026-09-25, after the first look at the live sources (slice 6):

- **A source's latest statement stands until the source changes it.** A player a source
  stops listing gets a "no longer listed" row: that source then says nothing about him.
- **A match played voids a statement.** A player who played in a match that kicked off
  after the source made its statement, or on or after the statement's own expected
  return, has proved it wrong (fcupdate keeps players listed weeks after their return).
  The statement is ignored until the source says something new, which then counts
  again.
- **blessuresenschorsingen leads, fcupdate fills.** When both list a player, the source
  first in `SOURCE_PRIORITY` counts: blessuresenschorsingen grades a play probability,
  fcupdate only says out or "niet fit". Before this, the most recent statement won, which
  in practice was the order the sources were fetched in.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping
from datetime import date, datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.core import models as m

SOURCE_PRIORITY = ("blessuresenschorsingen", "fcupdate")
NO_LONGER_LISTED = "no longer listed"


class Statement(Protocol):
    @property
    def player_id(self) -> int: ...
    @property
    def source(self) -> str: ...
    @property
    def status(self) -> str: ...
    @property
    def observed_at(self) -> datetime: ...
    @property
    def expected_return(self) -> date | None: ...
    @property
    def listed(self) -> bool: ...


def _rank(source: str) -> tuple[int, str]:
    order = SOURCE_PRIORITY.index(source) if source in SOURCE_PRIORITY else len(SOURCE_PRIORITY)
    return order, source


def _refuted(s: Statement, played: datetime | None) -> bool:
    if played is None:
        return False
    returns = s.expected_return
    return played > s.observed_at or (returns is not None and played.date() >= returns)


def effective[S: Statement](
    statements: Iterable[S], last_played: Mapping[int, datetime]
) -> dict[int, S]:
    """The statement that counts per player. `statements` in the order they were observed;
    `last_played` the kickoff of each player's latest match with minutes. A player missing
    from the result has no standing statement: he counts as available."""
    latest: dict[tuple[int, str], S] = {}
    for s in statements:
        latest[(s.player_id, s.source)] = s
    best: dict[int, S] = {}
    for (pid, _), s in sorted(latest.items()):
        if not s.listed:
            continue
        if s.status != "available" and _refuted(s, last_played.get(pid)):
            continue
        cur = best.get(pid)
        if cur is None or _rank(s.source) < _rank(cur.source):
            best[pid] = s
    return best


def statements(
    session: Session,
    season_id: int,
    *,
    until: datetime | None = None,
    ignore: Collection[str] = (),
) -> list[m.AvailabilitySignal]:
    """A season's statements about matched players, in the order they were observed: the
    one input of `effective` that the projection model and the alerts share. Observed by
    `until` (None: all); sources in `ignore` left out (the paused ones: a list nobody
    reads can't take a player off it). Last season's statements don't count: a season
    starts clean (owner, 2026-11-19)."""
    S = m.AvailabilitySignal
    stmt = select(S).where(
        S.season_id == season_id, S.player_id.is_not(None), S.source.not_in(sorted(ignore))
    )
    if until is not None:
        stmt = stmt.where(S.observed_at <= until)
    return list(session.scalars(stmt.order_by(S.observed_at, S.id)))
