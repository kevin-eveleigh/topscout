"""Ruleset parity (D8): compare Scorito's own game data with the season's ruleset YAML.

It never changes the ruleset. A mismatch opens an owner alert (kind `ruleset_parity`),
because Scorito disagrees with itself too: its `gamePhase` puts the second-half team
deadline on 2027-02-05 while its info page says 13-02-2027 (round 22, ruleset v4). The
owner decides and, if needed, publishes a new ruleset version.

Checked per half-season (ruleset half <-> Scorito game phase, in date order): budget,
squad shape, max per club, golden subs, the lock deadline and which round it locks,
and the rounds the phase spans. Per round: the captain factor.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from engine.ruleset import Ruleset, load_ruleset
from topscout.core import alerts
from topscout.core import models as m

log = logging.getLogger(__name__)
AMSTERDAM = ZoneInfo("Europe/Amsterdam")


@dataclass(frozen=True)
class Check:
    key: str
    ok: bool
    summary: str
    details: dict[str, Any] = field(default_factory=dict)


def _deadline(value: Any) -> datetime | date | None:
    """The ruleset's lock deadline: a full timestamp, or only a date (Scorito's info page
    names a day, not a time)."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC)
    if isinstance(value, date):
        return value
    text = str(value)
    if "T" in text:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)
    return date.fromisoformat(text)


def _fmt(at: datetime | None) -> str:
    return "none" if at is None else f"{at:%Y-%m-%d %H:%M} UTC"


def checks(session: Session, season: m.Season, ruleset: Ruleset) -> list[Check]:
    out: list[Check] = []
    rounds = {
        r.number: r for r in session.scalars(select(m.Round).where(m.Round.season_id == season.id))
    }
    phases = session.scalars(
        select(m.GamePhase)
        .where(m.GamePhase.season_id == season.id)
        .order_by(m.GamePhase.opens_at, m.GamePhase.scorito_game_phase_id)
    ).all()
    if len(phases) != len(ruleset.halves):
        out.append(
            Check(
                "halves",
                False,
                f"Scorito has {len(phases)} game phases, the ruleset {len(ruleset.halves)} halves",
            )
        )
    for half, phase in zip(ruleset.halves, phases, strict=False):
        h = f"{half.name} half"
        pairs = [
            ("budget", half.budget, phase.budget),
            ("squad", ruleset.positions, phase.squad),
            ("max_per_club", ruleset.max_per_club, phase.max_per_club),
            ("golden_subs", half.golden_subs.count, phase.golden_subs),
            ("golden_sub_bonus", half.golden_subs.unused_bonus, phase.golden_sub_bonus),
        ]
        for name, ours, theirs in pairs:
            out.append(
                Check(
                    f"{half.name}:{name}",
                    ours == theirs,
                    f"{h} {name}: ruleset {ours}, Scorito {theirs}",
                    {"ruleset": ours, "scorito": theirs, "status": half.status},
                )
            )

        # The lock deadline, and the round whose deadline it is.
        ours = _deadline(half.lock_deadline)
        theirs = phase.deadline_at
        if isinstance(ours, datetime):
            same = theirs is not None and ours == theirs
        else:
            same = theirs is not None and ours == theirs.astimezone(AMSTERDAM).date()
        out.append(
            Check(
                f"{half.name}:lock_deadline",
                same,
                f"{h} lock deadline: ruleset {ours} ({half.status}), "
                f"Scorito gamePhase {_fmt(theirs)}",
                {"ruleset": str(ours), "scorito": _fmt(theirs), "status": half.status},
            )
        )
        first_locked = half.locked_rounds[0]
        locking = next(
            (r.number for r in rounds.values() if theirs and r.deadline_at == theirs), None
        )
        lock_round = rounds.get(first_locked)
        out.append(
            Check(
                f"{half.name}:lock_round",
                locking == first_locked,
                f"{h} lock round: ruleset {first_locked} (deadline "
                f"{_fmt(lock_round.deadline_at if lock_round else None)}); Scorito's gamePhase "
                f"deadline {_fmt(theirs)} is "
                + (f"round {locking}'s deadline" if locking else "no round's deadline"),
                {"ruleset": first_locked, "scorito": locking},
            )
        )

        span = sorted(
            r.number
            for r in rounds.values()
            if r.scorito_market_phase_id in set(phase.scorito_market_phase_ids)
        )
        if span:
            theirs_span = (span[0], span[-1])
            ours_span = (half.first_round, half.last_round)
            out.append(
                Check(
                    f"{half.name}:rounds",
                    theirs_span == ours_span,
                    f"{h} rounds: ruleset {ours_span[0]}-{ours_span[1]}, "
                    f"Scorito {theirs_span[0]}-{theirs_span[1]}",
                    {"ruleset": list(ours_span), "scorito": list(theirs_span)},
                )
            )

    wrong = [
        (n, ruleset.captain_factor_for(n), r.scorito_captain_factor)
        for n, r in sorted(rounds.items())
        if r.scorito_captain_factor is not None
        and 1 <= n <= ruleset.rounds
        and ruleset.captain_factor_for(n) != r.scorito_captain_factor
    ]
    known = sum(r.scorito_captain_factor is not None for r in rounds.values())
    out.append(
        Check(
            "captain_factors",
            not wrong,
            f"captain factors: {known} rounds known, "
            + ("all match" if not wrong else "mismatch in " + ", ".join(
                f"round {n} (ruleset x{a}, Scorito x{b})" for n, a, b in wrong)),
            {"mismatches": [{"round": n, "ruleset": a, "scorito": b} for n, a, b in wrong]},
        )
    )  # fmt: skip
    return out


def run(session: Session, season_slug: str | None = None) -> list[Check]:
    """Check the season (default: the latest with a ruleset) and sync owner alerts."""
    stmt = select(m.Season).order_by(m.Season.year_start.desc())
    if season_slug:
        stmt = stmt.where(m.Season.slug == season_slug)
    season = session.scalars(stmt.limit(1)).first()
    if season is None:
        return []
    try:
        ruleset = load_ruleset(season.slug)
    except FileNotFoundError:
        log.warning("no ruleset for %s: parity not checked", season.slug)
        return []
    results = checks(session, season, ruleset)
    failing = set()
    for c in results:
        if not c.ok:
            key = f"{season.slug}:{c.key}"
            failing.add(key)
            # No version in the text: a changed summary re-sends an accepted alert, and
            # amending an unrelated rule (v3: the budget) is no news about this one.
            alerts.raise_alert(
                session,
                "ruleset_parity",
                key,
                f"Ruleset vs Scorito: {c.summary}",
                details={**c.details, "ruleset_version": ruleset.version},
            )
    alerts.resolve(session, "ruleset_parity", keep=failing or {"<none>"})
    return results
