"""Message text, rendered when a notification is sent (so it reads the latest data).
Users read Dutch; the owner's ops alerts stay in the language they are raised in. Times
are shown in Europe/Amsterdam."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.coach import teams
from topscout.coach.recommend import latest
from topscout.core import models as m
from topscout.notify import lineups
from topscout.notify.plan import AMS, FINAL_CALL
from topscout.notify.telegram import esc
from topscout.settings import settings

DAYS = ("ma", "di", "wo", "do", "vr", "za", "zo")
MONTHS = ("jan", "feb", "mrt", "apr", "mei", "jun", "jul", "aug", "sep", "okt", "nov", "dec")
STATUS = {"out": "valt af", "doubtful": "twijfelachtig", "available": "weer fit"}
REASON = {"injury": "blessure", "suspension": "schorsing", "illness": "ziekte", "other": "overig"}


def when(at: datetime) -> str:
    local = at.astimezone(AMS)
    return f"{DAYS[local.weekday()]} {local.day} {MONTHS[local.month - 1]} {local:%H:%M}"


def clock(at: datetime) -> str:
    return f"{at.astimezone(AMS):%H:%M}"


def app_url(path: str = "/") -> str:
    return settings().public_url.rstrip("/") + path


def render(session: Session, row: m.Notification, now: datetime):
    """(text, buttons) to send, or a reason to cancel."""
    if row.kind in ("nudge", "final", "moved"):
        rnd = session.get(m.Round, row.context["round_id"])
        if rnd is None or rnd.deadline_at is None:
            return "round_gone"
        if rnd.deadline_at.isoformat() != row.context["deadline"]:
            return "deadline_moved"
        if now >= rnd.deadline_at:
            return "too_late"
        if row.kind == "nudge" and rnd.deadline_at - now < FINAL_CALL:
            return "too_late"
        return {"nudge": nudge, "final": final_call, "moved": moved}[row.kind](
            session, row, rnd, now
        )
    if row.kind == "avail":
        return availability(session, row, now)
    if row.kind == "ops":
        return ops(session, row)
    return "unknown_kind"


def _team(session: Session, user_id: int, season_id: int) -> m.Team | None:
    return session.scalar(
        select(m.Team).where(m.Team.user_id == user_id, m.Team.season_id == season_id)
    )


def _advice_lines(session: Session, rec: m.Recommendation | None) -> list[str]:
    if rec is None or rec.status != "ok":
        return ["Er is nog geen advies voor je selectie."]
    captain = session.get(m.Player, rec.captain_player_id)
    factor = rec.detail.get("captain_factor") or 2
    out = [f"Kapitein: <b>{esc(captain.name if captain else '?')}</b> (×{factor})"]
    if rec.prediction:
        clubs = {c.id: c.short_name for c in session.scalars(select(m.Club))}
        p = rec.prediction
        out.append(
            f"Wedstrijd van de week: {esc(clubs.get(p['home_club_id'], '?'))}–"
            f"{esc(clubs.get(p['away_club_id'], '?'))} <b>{p['home']}-{p['away']}</b>"
        )
    return out


def _selection(session, team, rnd) -> m.RoundSelection | None:
    return session.scalar(
        select(m.RoundSelection).where(
            m.RoundSelection.team_id == team.id, m.RoundSelection.round_id == rnd.id
        )
    )


def nudge(session, row, rnd, now):
    team = _team(session, row.user_id, rnd.season_id)
    if team is None:
        return "no_team"
    rec = latest(session, team.id, rnd.id)
    sel = _selection(session, team, rnd)
    lines = [f"<b>Speelronde {rnd.number}</b>: deadline {when(rnd.deadline_at)}.", ""]
    lines += _advice_lines(session, rec)
    if sel is not None and sel.status == "submitted":
        lines += ["", "Je opstelling is gesynct. Wijzig je nog iets in Scorito? Sync dan opnieuw."]
    else:
        lines += ["", "Zet je opstelling in Scorito en sync, of tik op 'Advies gebruikt'."]
    buttons = [[("Open TopScout", app_url("/"))]]
    if rec is not None and rec.status == "ok":
        buttons.insert(0, [("Advies gebruikt ✓", f"cb:use:{rec.id}")])
    return "\n".join(lines), buttons


def _call(c: lineups.PlayerCall) -> str:
    if c.confirmed == "starting":
        text = "✅ basis"
    elif c.confirmed == "bench":
        text = "🟡 bank"
    elif c.confirmed == "out":
        text = "❌ niet in de selectie"
    else:
        pred = {"starting": "basis", "bench": "bank", "absent": "niet in de basis"}.get(
            c.predicted or ""
        )
        text = "⏳ nog niet bevestigd" + (f" (verwacht: {pred})" if pred else "")
    if c.availability and c.confirmed != "starting":
        text += f", {STATUS.get(c.availability, c.availability)}"
    return text


def final_call(session, row, rnd, now):
    """T-30: for each of the user's players in the first match(es), starting / bench / out
    from the confirmed lineups; later matches get their predicted role and injuries."""
    team = _team(session, row.user_id, rnd.season_id)
    roster = teams.current_roster(session, team.id) if team else None
    if roster is None:
        return "no_team"
    squad = teams.roster_players(session, roster.id)
    sel = _selection(session, team, rnd)
    roles = {}
    if sel is not None:
        roles = dict(session.execute(
            select(m.RoundSelectionSlot.player_id, m.RoundSelectionSlot.role)
            .where(m.RoundSelectionSlot.selection_id == sel.id)
        ).all())  # fmt: skip
    rec = latest(session, team.id, rnd.id)
    calls = lineups.calls(session, rnd, squad, now)
    first = [c for c in calls if c.first_match]
    later = [
        c
        for c in calls
        if not c.first_match and (c.availability or c.predicted in ("bench", "absent"))
    ]
    lines = [
        f"⏰ <b>Nog 30 minuten</b>: deadline speelronde {rnd.number} om {clock(rnd.deadline_at)}."
    ]
    if first:
        kickoff = first[0].kickoff_at
        lines += ["", f"<b>Eerste wedstrijd ({clock(kickoff)})</b>"]
        for c in first:
            mine = {"xi": " · jouw basis", "bench": " · jouw bank"}.get(roles.get(c.player_id), "")
            warn = (
                " ⚠️" if roles.get(c.player_id) == "xi" and c.confirmed in ("bench", "out") else ""
            )
            lines.append(f"{esc(c.name)} ({esc(c.club)}): {_call(c)}{mine}{warn}")
    if later:
        lines += ["", "<b>Later dit weekend</b>"]
        for c in later:
            lines.append(f"{esc(c.name)} ({esc(c.club)}): {_call(c)}")
    lines += ["", *_advice_lines(session, rec)]
    if sel is None or sel.status == "recommended":
        lines.append("Je hebt deze ronde nog niet gesynct.")
    elif (
        rec is not None
        and rec.status == "ok"
        and sel.captain_player_id not in (None, rec.captain_player_id)
    ):
        lines.append("Let op: je kapitein wijkt af van het advies.")
    buttons = [[("Open TopScout", app_url("/"))]]
    if rec is not None and rec.status == "ok":
        buttons.insert(0, [("Advies gebruikt ✓", f"cb:use:{rec.id}")])
    return "\n".join(lines), buttons


def moved(session, row, rnd, now):
    previous = datetime.fromisoformat(row.context["previous"])
    text = (
        f"📅 <b>Deadline verschoven</b>: speelronde {rnd.number} sluit nu {when(rnd.deadline_at)} "
        f"(was {when(previous)}). Je herinneringen zijn aangepast."
    )
    return text, [[("Open TopScout", app_url("/"))]]


def availability(session, row, now):
    change = session.get(m.AvailabilityChange, row.context["change_id"])
    if change is None:
        return "change_gone"
    player = session.get(m.Player, change.player_id)
    club = session.scalar(
        select(m.Club.short_name)
        .join(m.MarketListing, m.MarketListing.club_id == m.Club.id)
        .where(m.MarketListing.player_id == change.player_id)
        .order_by(m.MarketListing.valid_from.desc())
        .limit(1)
    )
    icon = {"out": "❌", "doubtful": "🟡", "available": "✅"}.get(change.status, "\u2139\ufe0f")
    status = STATUS.get(change.status, change.status)
    text = f"{icon} <b>{esc(player.name)}</b> ({esc(club or '?')}) {status}"
    details = []
    if change.reason and change.status != "available":
        details.append(REASON.get(change.reason, change.reason))
    if change.expected_return and change.status != "available":
        details.append(f"terug verwacht {change.expected_return:%d-%m}")
    if details:
        text += f" ({', '.join(details)})"
    text += "."
    if change.detail and change.status != "available":
        text += f"\n<i>{esc(change.detail[:200])}</i>"
    return text, [[("Bekijk je advies", app_url("/"))]]


def ops(session, row):
    alert = session.get(m.OpsAlert, row.context["alert_id"])
    # Only a resolved alert is dropped: `info` notices are acknowledged as soon as the
    # healthchecks forwarder has seen them, which may be before this send.
    if alert is None or alert.resolved_at is not None:
        return "resolved"
    icon = {"critical": "🚨", "warning": "⚠️", "info": "\u2139\ufe0f"}.get(alert.severity, "")
    return f"{icon} <b>{esc(alert.kind)}</b>: {esc(alert.summary)}", None
