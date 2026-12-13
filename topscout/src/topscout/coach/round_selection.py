"""A team's round selection: what the user fielded in a round, and the advice the round is
judged on. The one place that creates it, moves it through its statuses and answers the
questions asked of it; everything else calls these functions instead of reading its
columns (owner, 2026-10-26: TopScout tracks what friends fielded, not only the squad).

Its life:
- **recommended**: no lineup known. Created when advice is made before the deadline (it
  then stores that advice), or on demand (the editor, "seen").
- **submitted**: a Scorito sync before the deadline (provisional), or an entry by hand
  before it.
- **locked**: a sync after the deadline, or an entry by hand after it.
- **scored**: points counted once all the round's matches are played. A round nobody
  entered stays `recommended` but still gets the advice's points.
"Wissen" takes it back to recommended with nothing entered. The newest of a sync and an
entry wins.

The questions:
- the judged advice: the last advice before the deadline, as stored when it was made,
  else looked up; only advice that has a lineup (status ok);
- the lineup as roles (xi / bench / tribune), empty when nothing was entered;
- whether it counts for the captain alert: an entry by hand always (it is the user's own
  word), a sync only after the deadline;
- unconfirmed: a synced lineup nothing after the deadline confirmed, scored as last synced.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from topscout.core import models as m

S, Slot = m.RoundSelection, m.RoundSelectionSlot


# --- finding it ---------------------------------------------------------------------------


def of(session: Session, team_id: int, round_id: int) -> m.RoundSelection | None:
    return session.scalar(select(S).where(S.team_id == team_id, S.round_id == round_id))


def get_or_create(
    session: Session, team: m.Team, rnd: m.Round, now: datetime, *, status: str = "recommended"
) -> m.RoundSelection:
    row = of(session, team.id, rnd.id)
    if row is None:
        row = S(user_id=team.user_id, team_id=team.id, round_id=rnd.id, status=status,
                updated_at=now)  # fmt: skip
        session.add(row)
        session.flush()
    return row


def of_round(session: Session, round_id: int, team_id: int | None = None) -> list[m.RoundSelection]:
    q = select(S).where(S.round_id == round_id)
    if team_id is not None:
        q = q.where(S.team_id == team_id)
    return list(session.scalars(q))


def last_played(session: Session, team_id: int, now: datetime) -> m.RoundSelection | None:
    """The selection of the team's latest round whose deadline has passed."""
    return session.scalars(
        select(S)
        .join(m.Round, m.Round.id == S.round_id)
        .where(S.team_id == team_id, m.Round.deadline_at <= now)
        .order_by(m.Round.deadline_at.desc())
        .limit(1)
    ).first()


# --- the questions --------------------------------------------------------------------------


def roles(session: Session, sel: m.RoundSelection | None) -> dict[int, str]:
    """What was fielded, player -> xi / bench / tribune; empty when nothing was entered."""
    if sel is None:
        return {}
    return dict(
        session.execute(select(Slot.player_id, Slot.role).where(Slot.selection_id == sel.id)).all()
    )


def advice_roles(rec: m.Recommendation) -> dict[int, str]:
    return {
        **dict.fromkeys(rec.starters, "xi"),
        **dict.fromkeys(rec.bench, "bench"),
        **dict.fromkeys(rec.tribune, "tribune"),
    }


def judged_advice(
    session: Session, team_id: int, rnd: m.Round, sel: m.RoundSelection | None
) -> m.Recommendation | None:
    """The advice the round is judged on (the last before its deadline), if it had a lineup."""
    rec = None
    if sel is not None and sel.recommendation_id:
        rec = session.get(m.Recommendation, sel.recommendation_id)
    if rec is None and rnd.deadline_at is not None:
        R = m.Recommendation
        rec = session.scalars(
            select(R)
            .where(R.team_id == team_id, R.round_id == rnd.id, R.created_at <= rnd.deadline_at)
            .order_by(R.created_at.desc(), R.id.desc())
            .limit(1)
        ).first()
    return rec if rec is not None and rec.status == "ok" else None


def counts_for_captain(sel: m.RoundSelection | None) -> bool:
    """Whether the user's own captain counts for the captain alert: an entry by hand
    whenever it was made, a sync only from after the deadline."""
    return sel is not None and (
        sel.source == "manual" or (sel.source == "sync" and sel.locked_at is not None)
    )


def captain_set_at(sel: m.RoundSelection) -> datetime | None:
    return sel.locked_at if sel.source == "sync" else sel.updated_at


def unconfirmed(sel: m.RoundSelection) -> bool:
    """A synced lineup nothing after the deadline confirmed: scored as last synced. An
    entry by hand is the user's own word, whenever it was entered."""
    return sel.source == "sync" and sel.status in ("submitted", "scored") and sel.locked_at is None


# --- its life -------------------------------------------------------------------------------


def advised(
    session: Session, team: m.Team, rnd: m.Round, rec: m.Recommendation, roster_id: int,
    now: datetime,
) -> None:  # fmt: skip
    """Advice was made: before the deadline it becomes the advice the round is judged on."""
    if rnd.deadline_at is None or now >= rnd.deadline_at:
        return
    sel = of(session, team.id, rnd.id)
    if sel is None:
        sel = S(user_id=team.user_id, team_id=team.id, round_id=rnd.id, status="recommended",
                roster_id=roster_id, updated_at=now)  # fmt: skip
        session.add(sel)
    sel.recommendation_id = rec.id
    session.flush()


def seen(session: Session, team: m.Team, rnd: m.Round, rec: m.Recommendation, now: datetime):
    """The user was shown this advice ("changed since you last looked")."""
    get_or_create(session, team, rnd, now).seen_recommendation_id = rec.id


def synced(
    session: Session, team: m.Team, rnd: m.Round, roster_id: int, fielded: dict[int, str] | None,
    captain: int | None, prediction: dict[str, Any] | None, sync_id: int, now: datetime,
) -> str:  # fmt: skip
    """A Scorito sync showed this lineup: submitted before the deadline, locked after it;
    the same sync again changes nothing. Returns the status."""
    status = "submitted" if now < rnd.deadline_at else "locked"
    sel = get_or_create(session, team, rnd, now, status=status)
    changed = _write(session, sel, roster_id, fielded, captain, prediction)
    if changed or sel.status != status or sel.sync_id != sync_id:
        sel.status = status
        sel.source = "sync"
        sel.sync_id = sync_id
        sel.scored_at = None
        sel.updated_at = now
        if status == "submitted":
            sel.submitted_at = now
        else:
            sel.locked_at = now
            sel.submitted_at = sel.submitted_at or now
    session.flush()
    return status


def entered(
    session: Session, team: m.Team, rnd: m.Round, fielded: dict[int, str], captain: int,
    prediction: dict[str, int] | None, now: datetime,
) -> m.RoundSelection:  # fmt: skip
    """The user told what they fielded: submitted before the deadline, locked after it."""
    sel = get_or_create(session, team, rnd, now)
    _write(session, sel, sel.roster_id, fielded, captain, prediction)
    sel.prediction = prediction
    sel.source = "manual"
    sel.scored_at = None
    sel.updated_at = now
    if now < rnd.deadline_at:
        sel.status, sel.submitted_at, sel.locked_at = "submitted", now, None
    else:
        sel.status, sel.locked_at = "locked", now
        sel.submitted_at = sel.submitted_at or now
    session.flush()
    return sel


def cleared(session: Session, team: m.Team, rnd: m.Round, now: datetime) -> None:
    """ "Wissen": back to nothing entered (also forgets a sync's lineup for the round)."""
    sel = of(session, team.id, rnd.id)
    if sel is None:
        return
    session.execute(delete(Slot).where(Slot.selection_id == sel.id))
    sel.status, sel.source, sel.captain_player_id, sel.prediction = "recommended", None, None, None
    sel.submitted_at = sel.locked_at = sel.scored_at = None
    sel.points_actual, sel.prediction_points, sel.unconfirmed = None, None, False
    sel.updated_at = now
    session.flush()


def squad_changed(
    session: Session, team: m.Team, rnd: m.Round, squad: list[int], now: datetime
) -> bool:
    """The squad for the round changed ("Alles overnemen", slice 8 R10): a lineup entered
    by hand that holds a player no longer in it loses its players and captain, so the
    captain alert follows the new advice; the prediction stays. A synced lineup, or one of
    only kept players, stays as it is. True when one was cleared."""
    sel = of(session, team.id, rnd.id)
    if sel is None or sel.source != "manual":
        return False
    fielded = set(roles(session, sel))
    if sel.captain_player_id is not None:
        fielded.add(sel.captain_player_id)
    if not fielded or fielded <= set(squad):
        return False
    session.execute(delete(Slot).where(Slot.selection_id == sel.id))
    sel.status, sel.source, sel.captain_player_id = "recommended", None, None
    sel.submitted_at = sel.locked_at = sel.scored_at = None
    sel.updated_at = now
    session.flush()
    return True


def scored(sel: m.RoundSelection, now: datetime, *, done: bool) -> None:
    """The points are counted (the caller set them); final once the round is `done`."""
    sel.unconfirmed = unconfirmed(sel)
    if done:
        if sel.status in ("submitted", "locked"):
            sel.status = "scored"
        sel.scored_at = now
    sel.updated_at = now


def _write(session, sel, roster_id, fielded, captain, prediction) -> bool:
    """Write the lineup into the selection; True when anything changed."""
    old = roles(session, sel)
    new = fielded or {}
    changed = (
        old != new
        or sel.roster_id != roster_id
        or sel.captain_player_id != captain
        or (prediction is not None and sel.prediction != prediction)
    )
    if old != new:
        session.execute(delete(Slot).where(Slot.selection_id == sel.id))
        session.add_all(
            Slot(selection_id=sel.id, player_id=p, role=r) for p, r in sorted(new.items())
        )
    sel.roster_id = roster_id
    sel.captain_player_id = captain
    if prediction is not None:
        sel.prediction = prediction
    session.flush()
    return changed
