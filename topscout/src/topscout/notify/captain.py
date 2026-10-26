"""The captain alert's reading of a user's round (owner, 2026-10-19).

In Scorito the captain can still be changed after the deadline, until his own match
kicks off, to a player whose match hasn't started. So once a confirmed lineup of the
captain's match is out, the user hears whether he starts (a captain on the bench counts
as not playing) and, when he doesn't, the best one or two of their own XI to switch to.

- **Which captain:** the one from the user's last sync after the deadline (what they
  fielded); without one, TopScout's advised captain. The message says which.
- **Which XI:** the synced XI when that sync had the roles, else the advised one.
- **Alternatives:** XI players whose match hasn't kicked off and who aren't confirmed on
  the bench or out. While news is on (slice 7, R15), nor reported out, on the bench or
  out of the squad by a trusted source; a "gerucht" report is shown next to a player.
  A confirmed starter is worth his points per start (the projection's
  `pts_start`, which already carries that fixture's multipliers), anyone not yet
  confirmed his expected points (xp), both times the round's captain factor. The run is
  the last live one before the deadline, the one the round was decided on.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.coach import teams
from topscout.core import models as m
from topscout.notify import lineups
from topscout.notify import news as newsfeed
from topscout.projections import live


@dataclass(frozen=True)
class Checked:
    player_id: int
    source: str  # sync | manual | advice
    synced_at: datetime | None  # when the sync (or the entry) that set him arrived
    xi: list[int]


@dataclass(frozen=True)
class Option:
    call: lineups.PlayerCall
    points: float  # expected captain points (already × the captain factor)
    rumour: str | None = None  # an untrusted adverse report ("VI: begint op de bank")


def advice(session: Session, team_id: int, rnd: m.Round) -> m.Recommendation | None:
    """The last recommendation before the deadline: the advice the round was played on."""
    R = m.Recommendation
    return session.scalars(
        select(R)
        .where(R.team_id == team_id, R.round_id == rnd.id, R.created_at <= rnd.deadline_at)
        .order_by(R.created_at.desc(), R.id.desc())
        .limit(1)
    ).first()


def checked(session: Session, team: m.Team, rnd: m.Round) -> Checked | None:
    sel = session.scalar(
        select(m.RoundSelection).where(
            m.RoundSelection.team_id == team.id, m.RoundSelection.round_id == rnd.id
        )
    )
    # A sync counts from after the deadline; a lineup entered by hand (coach/lineup.py)
    # whenever it was entered: it is the user's own word.
    synced = sel is not None and (
        (sel.source == "sync" and sel.locked_at is not None) or sel.source == "manual"
    )
    xi: list[int] = []
    if synced:
        xi = list(
            session.scalars(
                select(m.RoundSelectionSlot.player_id).where(
                    m.RoundSelectionSlot.selection_id == sel.id,
                    m.RoundSelectionSlot.role == "xi",
                )
            )
        )
    rec = advice(session, team.id, rnd)
    ok = rec is not None and rec.status == "ok"
    if not xi and ok:
        xi = list(rec.starters)
    if synced and sel.captain_player_id is not None:
        at = sel.locked_at if sel.source == "sync" else sel.updated_at
        return Checked(sel.captain_player_id, sel.source, at, xi)
    if ok and rec.captain_player_id is not None:
        return Checked(rec.captain_player_id, "advice", None, xi)
    return None


def factor(session: Session, rnd: m.Round) -> int:
    if rnd.scorito_captain_factor:
        return rnd.scorito_captain_factor
    return teams.ruleset_for(session, rnd.season_id).captain_factor_for(rnd.number)


def alternatives(
    session: Session, rnd: m.Round, ck: Checked, now: datetime, limit: int = 2
) -> list[Option]:
    others = [p for p in ck.xi if p != ck.player_id]
    run_id = live.last_before_deadline(session, rnd)
    if not others or run_id is None:
        return []
    P = m.PlayerRoundProjection
    proj = {
        row.player_id: row
        for row in session.scalars(
            select(P).where(
                P.projection_run_id == run_id, P.round_id == rnd.id, P.player_id.in_(others)
            )
        )
    }
    times = factor(session, rnd)
    calls = lineups.calls(session, rnd, others, now)
    reports = (
        newsfeed.current_claims(session, others, {c.fixture_id for c in calls if c.fixture_id})
        if newsfeed.enabled()
        else {}
    )
    out = []
    for c in calls:
        row = proj.get(c.player_id)
        if c.kickoff_at is None or c.kickoff_at <= now or row is None:
            continue
        if c.confirmed in ("bench", "out"):
            continue
        currents = reports.get((c.player_id, c.fixture_id), [])
        if newsfeed.trigger(currents) is not None:
            continue  # a trusted source has him out, on the bench or out of the squad
        rumours = [x for x in currents if x.claim.value in newsfeed.ADVERSE]
        rumour = newsfeed.line(rumours[-1]) if rumours else None
        if c.confirmed == "starting":
            fixtures = (row.components or {}).get("fixtures") or []
            per_start = next(
                (f["pts_start"] for f in fixtures if f.get("fixture") == c.fixture_id), None
            )
            value = float(per_start) if per_start is not None else float(row.xp)
        else:
            value = float(row.xp)
        out.append(Option(c, value * times, rumour))
    out.sort(key=lambda o: (-o.points, o.call.kickoff_at, o.call.name))
    return out[:limit]
