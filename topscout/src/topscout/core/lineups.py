"""What a club's lineup says about its players: one rule, read by the projection model, the
alerts (T-30, captain, captain news), the Week news feed and the signal audit alike.

Owner, 2026-11-19 (architecture review, candidate A):

- **A side is covered** when a lineup version names at least 8 starters for it, names we
  could not match to a player included: coverage asks whether the source published the
  club's XI, not whether we know every name. A version that doesn't cover a side says
  nothing about it.
- **Which version counts**, per side: a confirmed lineup beats a predicted one; within a
  kind, the newest covering version from any source, as of the time asked.
- **The verdict on a player**: `starting` or `bench` as the version names him; a player
  it doesn't name is `absent` when the version lists the bench, else `not_starting` (an
  XI without a bench can't prove he is out of the squad). No covering version: None.

These are also the words a projection stores in its lineup note ("confirmed:bench").
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.core import models as m

COVERED = 8  # named starters a version needs to cover a side

STARTING, BENCH, ABSENT, NOT_STARTING = "starting", "bench", "absent", "not_starting"
NOT_IN_XI = (BENCH, ABSENT, NOT_STARTING)


@dataclass(frozen=True)
class Side:
    """One lineup version's view of one side of a match."""

    lineup_id: int
    fixture_id: int
    side: str  # home | away
    source: str
    kind: str  # confirmed | predicted
    observed_at: datetime
    starters: int  # starters named, unmatched names included
    bench_listed: bool
    roles: Mapping[int, str] = field(compare=False)  # matched players: starting | bench

    @property
    def covered(self) -> bool:
        return self.starters >= COVERED

    def verdict(self, player_id: int) -> str:
        role = self.roles.get(player_id)
        if role in (STARTING, BENCH):
            return role
        return ABSENT if self.bench_listed else NOT_STARTING


class Lineups:
    """The covering versions of some matches, answering per side as of a time."""

    def __init__(self, sides: Iterable[Side]):
        self._by: dict[tuple[int, str, str], list[Side]] = defaultdict(list)
        for s in sorted(sides, key=lambda s: (s.observed_at, s.lineup_id)):
            if s.covered:
                self._by[(s.fixture_id, s.side, s.kind)].append(s)

    def latest(
        self, fixture_id: int, side: str, kind: str, at: datetime | None = None
    ) -> Side | None:
        """The newest covering version of this kind for the side, observed by `at` (None:
        the newest there is)."""
        for s in reversed(self._by.get((fixture_id, side, kind), ())):
            if at is None or s.observed_at <= at:
                return s
        return None

    def counting(self, fixture_id: int, side: str, at: datetime | None = None) -> Side | None:
        """The version that counts for the side: the confirmed one, else the predicted one."""
        return self.latest(fixture_id, side, "confirmed", at) or self.latest(
            fixture_id, side, "predicted", at
        )

    def confirmed_fixtures(self, at: datetime | None = None) -> set[int]:
        """Matches with at least one side covered by a confirmed version by `at`."""
        return {
            fid
            for (fid, side, kind) in self._by
            if kind == "confirmed" and self.latest(fid, side, kind, at) is not None
        }


def side_of(fixture: m.Fixture, club_id: int) -> str:
    return "home" if fixture.home_club_id == club_id else "away"


def load_sides(
    session: Session, fixture_ids: Collection[int], until: datetime | None = None
) -> list[Side]:
    """Every covering version of these matches observed by `until` (None: all), per side."""
    if not fixture_ids:
        return []
    Lu, Lp = m.Lineup, m.LineupPlayer
    stmt = select(Lu).where(Lu.fixture_id.in_(list(fixture_ids)))
    if until is not None:
        stmt = stmt.where(Lu.observed_at <= until)
    versions = session.scalars(stmt.order_by(Lu.observed_at, Lu.id)).all()
    rows: dict[tuple[int, str], list[tuple[str, int | None]]] = defaultdict(list)
    for lid, side, role, pid in session.execute(
        select(Lp.lineup_id, Lp.side, Lp.role, Lp.player_id)
        .where(Lp.lineup_id.in_([v.id for v in versions]))
        .order_by(Lp.lineup_id, Lp.side, Lp.player_id)
    ):
        rows[(lid, side)].append((role, pid))
    out = []
    for v in versions:
        for side in ("home", "away"):
            mine = rows.get((v.id, side), [])
            starters = sum(r == STARTING for r, _ in mine)
            if starters < COVERED:
                continue
            flag = v.bench_listed_home if side == "home" else v.bench_listed_away
            listed = flag if flag is not None else any(r == BENCH for r, _ in mine)
            out.append(
                Side(
                    lineup_id=v.id,
                    fixture_id=v.fixture_id,
                    side=side,
                    source=v.source,
                    kind=v.kind,
                    observed_at=v.observed_at,
                    starters=starters,
                    bench_listed=listed,
                    roles={pid: r for r, pid in mine if pid is not None},
                )
            )
    return out


def load(session: Session, fixture_ids: Collection[int], until: datetime | None = None) -> Lineups:
    return Lineups(load_sides(session, fixture_ids, until))
