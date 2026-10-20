"""What the news layer tells the captain alerts (slice 7): the current claims about a
player's match, by trust.

- **The early warning** (`plan.plan_captain_news`): between the round deadline and the
  captain's kickoff, a trusted source's current `out`, `bench` or `not_in_squad` claim
  about the user's captain sends one warning per user, captain and match; `doubtful`
  never does. A trusted `start`, or `available` with no standing bench or
  not-in-squad claim, or the triggering claim's withdrawal, sends one correction (R11,
  R12). The confirmed-lineup alert still follows as the definitive check.
- **Alternatives** (R15): a player a trusted source has out, on the bench or out of the
  squad is never offered as the replacement captain; a "gerucht" one is offered with
  that report next to him. Both captain alerts use this, and only while news is on.

Who hears it follows the feed (owner, 2026-10-20): only the owner while
`TOPSCOUT_NEWS_FEED` is "owner".
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.settings import settings

ADVERSE = ("out", "bench", "not_in_squad")
SAYS = {
    "out": "valt af",
    "doubtful": "twijfelt",
    "available": "is weer fit",
    "start": "begint in de basis",
    "bench": "begint op de bank",
    "not_in_squad": "zit niet bij de selectie",
}

# The same, after "dat" (verb last): "1908.nl meldt dat hij op de bank begint".
SAYS_THAT = {
    "out": "afvalt",
    "doubtful": "twijfelachtig is",
    "available": "weer fit is",
    "start": "in de basis begint",
    "bench": "op de bank begint",
    "not_in_squad": "niet bij de selectie zit",
}


def enabled() -> bool:
    return settings().news_enabled


def for_everyone() -> bool:
    return settings().news_feed == "everyone"


def visible_to(session: Session, user_id: int | None) -> bool:
    """Does this user see news (the feed, the early warning, its setting)?"""
    if not enabled() or user_id is None:
        return False
    if for_everyone():
        return True
    user = session.get(m.AppUser, user_id)
    return bool(user and user.is_owner)


@dataclass(frozen=True)
class Current:
    """A source's standing claim of one kind about one player's match."""

    claim: m.NewsClaim
    source: m.NewsSource

    @property
    def trusted(self) -> bool:
        return self.source.trust == "trusted"


def current_claims(
    session: Session, player_ids, fixture_ids
) -> dict[tuple[int, int], list[Current]]:
    """(player, fixture) -> each collecting source's latest active claim per kind; dropped
    sources are left out (a dropped source isn't shown)."""
    if not player_ids or not fixture_ids:
        return {}
    C, S = m.NewsClaim, m.NewsSource
    rows = session.execute(
        select(C, S)
        .join(S, S.id == C.source_id)
        .where(
            C.player_id.in_(list(player_ids)),
            C.fixture_id.in_(list(fixture_ids)),
            C.status == "active",
            S.trust != "dropped",
        )
        .order_by(C.ordering_at, C.id)
    ).all()
    latest: dict[tuple, Current] = {}
    for claim, source in rows:
        latest[(claim.player_id, claim.fixture_id, claim.source_id, claim.kind)] = Current(
            claim, source
        )
    out: dict[tuple[int, int], list[Current]] = {}
    for (pid, fid, _, _), cur in latest.items():
        out.setdefault((pid, fid), []).append(cur)
    return out


def trigger(currents: list[Current]) -> Current | None:
    """The earliest trusted adverse claim standing now, or None."""
    adverse = [c for c in currents if c.trusted and c.claim.value in ADVERSE]
    return min(adverse, key=lambda c: (c.claim.ordering_at, c.claim.id)) if adverse else None


def reversal(currents: list[Current], warned_value: str | None = None) -> Current | None:
    """A trusted claim that takes a warning back (R11): a role `start`, or `available`
    while no trusted source has him on the bench or out of the squad."""
    trusted = [c for c in currents if c.trusted]
    starts = [c for c in trusted if c.claim.kind == "role" and c.claim.value == "start"]
    if starts:
        return max(starts, key=lambda c: c.claim.ordering_at)
    if any(c.claim.kind == "role" and c.claim.value in ("bench", "not_in_squad") for c in trusted):
        return None
    fit = [c for c in trusted if c.claim.kind == "availability" and c.claim.value == "available"]
    return max(fit, key=lambda c: c.claim.ordering_at) if fit else None


def snapshot(cur: Current) -> dict:
    """The triggering claim as it was when the warning went out (R14)."""
    c = cur.claim
    return {
        "claim_id": c.id, "source_id": cur.source.id, "source": cur.source.name,
        "player_id": c.player_id, "club_id": c.club_id, "fixture_id": c.fixture_id,
        "kind": c.kind, "value": c.value, "quote": c.quote,
        "ordering_at": c.ordering_at.isoformat(),
    }  # fmt: skip


def line(cur: Current) -> str:
    """ "1908.nl: begint op de bank", for the alternatives' rumour note."""
    return f"{cur.source.name}: {SAYS.get(cur.claim.value, cur.claim.value)}"
