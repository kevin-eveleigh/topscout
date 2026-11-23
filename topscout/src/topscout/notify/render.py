"""Message text, rendered when a notification is sent (so it reads the latest data).
Users read Dutch; the owner's ops alerts stay in the language they are raised in. Times
are shown in Europe/Amsterdam."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.coach import round_selection, teams
from topscout.coach.recommend import AdviceChange, advice_change, latest
from topscout.core import models as m
from topscout.core.lineups import ABSENT, BENCH, NOT_IN_XI, NOT_STARTING
from topscout.notify import captain as captaincy
from topscout.notify import lineups
from topscout.notify import news as newsfeed
from topscout.notify.kinds import KINDS
from topscout.notify.plan import AMS, FINAL_CALL, told_advice
from topscout.notify.telegram import esc
from topscout.projections.explanation import Explanation
from topscout.settings import settings

SCORITO_URL = "https://www.scorito.com/"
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
    kind = KINDS.get(row.kind)
    if kind is None:
        return "unknown_kind"
    if not kind.deadline:
        return RENDERERS[row.kind](session, row, now)
    rnd = session.get(m.Round, row.context["round_id"])
    if rnd is None or rnd.deadline_at is None:
        return "round_gone"
    if rnd.deadline_at.isoformat() != row.context["deadline"]:
        return "deadline_moved"
    if now >= rnd.deadline_at:
        return "too_late"
    if row.kind == "nudge" and rnd.deadline_at - now < FINAL_CALL:
        return "too_late"
    return RENDERERS[row.kind](session, row, rnd, now)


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


POS_ORDER = ("GK", "DEF", "MID", "FWD")


def lineup_lines(session: Session, rec: m.Recommendation | None, now: datetime) -> list[str]:
    """The advised XI by position, then bench and tribune, captain marked (C)."""
    if rec is None or rec.status != "ok":
        return []
    team = session.get(m.Team, rec.team_id)
    ids = [*rec.starters, *rec.bench, *rec.tribune]
    names = dict(
        session.execute(select(m.Player.id, m.Player.name).where(m.Player.id.in_(ids))).all()
    )
    listings = teams.listings_for(session, team.season_id, ids, now)

    def name(pid: int) -> str:
        return esc(names.get(pid, "?")) + (" (C)" if pid == rec.captain_player_id else "")

    out = ["<b>Basis</b>"]
    for pos in POS_ORDER:
        group = [p for p in rec.starters if p in listings and listings[p].position == pos]
        if group:
            out.append(f"{pos}: {', '.join(name(p) for p in group)}")
    out.append(f"<b>Bank</b>: {', '.join(name(p) for p in rec.bench)}")
    out.append(f"<b>Tribune</b>: {', '.join(name(p) for p in rec.tribune)}")
    return out


def lineup_buttons() -> list:
    """Before a deadline: the way to Scorito first (black in a mail), then ours."""
    return [[("Open Scorito", SCORITO_URL, "dark")], [("Open TopScout", app_url("/"))]]


def nudge(session, row, rnd, now):
    team = _team(session, row.user_id, rnd.season_id)
    if team is None:
        return "no_team"
    rec = latest(session, team.id, rnd.id)
    _showed(row, rec)
    lines = [f"<b>Speelronde {rnd.number}</b>: deadline {when(rnd.deadline_at)}.", ""]
    lines += _advice_lines(session, rec)
    if rec is not None and rec.status == "ok":
        lines += ["", *lineup_lines(session, rec, now)]
    lines += ["", "Zet je opstelling in Scorito."]
    return "\n".join(lines), lineup_buttons()


def _showed(row: m.Notification, rec: m.Recommendation | None) -> None:
    """Remember which advice a message showed: the next change is measured from it."""
    if rec is not None:
        row.context = {**row.context, "advice_id": rec.id}


def _points(x: float | None) -> str:
    return "?" if x is None else f"{x:.1f}".replace(".", ",")


def _why_out(entry: dict | None) -> str | None:
    """Why a player left the XI, from the advice's own explanation: what a lineup said,
    else his availability."""
    e = Explanation.of_advice(entry)
    for note in e.notes:
        if note.role == "starting":
            continue
        if note.kind == "predicted":  # a guess: never "niet in de selectie" (2026-11-19)
            return "verwachte opstelling: " + ("bank" if note.role == BENCH else "niet in de basis")
        return {BENCH: "op de bank", ABSENT: "niet in de selectie"}.get(
            note.role, "niet in de basis"
        )
    if e.availability and e.availability != "available":
        return STATUS.get(e.availability, e.availability)
    return None


def change_lines(
    session: Session, change: AdviceChange, was: m.Recommendation, now_rec: m.Recommendation,
    now: datetime,
) -> list[str]:  # fmt: skip
    """Erin / Eruit / Kapitein / Wedstrijd van de week, for one material change."""
    team = session.get(m.Team, now_rec.team_id)
    ids = [*change.came_in, *change.went_out, *(change.captain or ())]
    shown = [p for p in ids if p is not None]
    names = dict(
        session.execute(select(m.Player.id, m.Player.name).where(m.Player.id.in_(shown))).all()
    )
    clubs = {c.id: c.short_name for c in session.scalars(select(m.Club))}
    listings = teams.listings_for(session, team.season_id, shown, now)

    def who(pid: int | None) -> str:
        club = clubs.get(listings[pid].club_id, "?") if pid in listings else "?"
        return f"<b>{esc(names.get(pid, '?'))}</b> ({esc(club)})"

    def xp(rec: m.Recommendation, pid: int) -> float | None:
        return (rec.detail.get("players", {}).get(str(pid)) or {}).get("xp")

    out = [f"Erin: {who(p)} · {_points(xp(now_rec, p))} verwacht" for p in change.came_in]
    for p in change.went_out:
        why = _why_out(now_rec.detail.get("players", {}).get(str(p)))
        out.append(
            f"Eruit: {who(p)} · {_points(xp(was, p))} → {_points(xp(now_rec, p))}"
            + (f", {why}" if why else "")
        )
    factor = now_rec.detail.get("captain_factor") or 2
    if change.captain is not None:
        old, new = change.captain
        out.append(f"Kapitein: {who(new)} (×{factor}), was {who(old)}")
    if change.prediction is not None:
        old, new = change.prediction
        if new:
            home, away = clubs.get(new["home_club_id"], "?"), clubs.get(new["away_club_id"], "?")
            score = f"{esc(home)}–{esc(away)}"
            was_score = (
                f" (was {old['home']}-{old['away']})"
                if old and old.get("fixture_id") == new.get("fixture_id")
                else ""
            )
            out.append(
                f"Wedstrijd van de week: {score} <b>{new['home']}-{new['away']}</b>{was_score}"
            )
    return out


def advice_changed(session, row, rnd, now):
    """The advice the user last had changed materially (`notify.plan.plan_advice_changes`).
    Planned 20 minutes after the new advice; by now a newer one, or the Week page, may
    have said it already."""
    team = _team(session, row.user_id, rnd.season_id)
    if team is None:
        return "no_team"
    rec = latest(session, team.id, rnd.id)
    if rec is None or rec.id != row.context["advice_id"]:
        return "superseded"
    sel = round_selection.of(session, team.id, rnd.id)
    if sel is not None and sel.seen_recommendation_id == rec.id:
        return "seen"
    was = session.get(m.Recommendation, row.context["from_id"])
    change = advice_change(was, rec) if was is not None else None
    if change is None:
        return "unchanged"
    captain_kept = []
    if change.captain is None:
        captain = session.get(m.Player, rec.captain_player_id)
        factor = rec.detail.get("captain_factor") or 2
        captain_kept = [
            f"Kapitein: ongewijzigd, {esc(captain.name if captain else '?')} (×{factor})"
        ]
    lines = [
        f"🔁 <b>Advies gewijzigd</b> · speelronde {rnd.number} (deadline {when(rnd.deadline_at)})",
        "",
        *change_lines(session, change, was, rec, now),
        *captain_kept,
        "",
        *lineup_lines(session, rec, now),
        "",
        "Zet je opstelling in Scorito.",
    ]
    return "\n".join(lines), lineup_buttons()


def _call(c: lineups.PlayerCall) -> str:
    if c.confirmed == "starting":
        text = "✅ basis"
    elif c.confirmed == "bench":
        text = "🟡 bank"
    elif c.confirmed == ABSENT:
        text = "❌ niet in de selectie"
    elif c.confirmed == NOT_STARTING:
        text = "❌ niet in de basis"  # the lineup lists no bench: he may be on it
    else:
        # A predicted bench is a guess: never "niet in de selectie" (owner, 2026-11-19).
        pred = {None: None, "starting": "basis", "bench": "bank"}.get(
            c.predicted, "niet in de basis"
        )
        text = "⏳ nog niet bevestigd" + (f" (verwacht: {pred})" if pred else "")
    if c.availability and c.confirmed != "starting":
        text += f", {STATUS.get(c.availability, c.availability)}"
    return text


def final_call(session, row, rnd, now):
    """T-30: for each of the user's players in the first match(es), the confirmed lineup's
    verdict (core.lineups) next to what the advice had him as; later matches get their
    predicted role and injuries. The ⚠️ marks a player the advice starts who won't."""
    team = _team(session, row.user_id, rnd.season_id)
    roster = teams.current_roster(session, team.id) if team else None
    if roster is None:
        return "no_team"
    squad = teams.roster_players(session, roster.id)
    rec = latest(session, team.id, rnd.id)
    advised = {}
    if rec is not None and rec.status == "ok":
        advised = {**dict.fromkeys(rec.starters, "xi"), **dict.fromkeys(rec.bench, "bench")}
    calls = lineups.calls(session, rnd, squad, now)
    first = [c for c in calls if c.first_match]
    later = [c for c in calls if not c.first_match and (c.availability or c.predicted in NOT_IN_XI)]
    lines = [
        f"⏰ <b>Nog 30 minuten</b>: deadline speelronde {rnd.number} om {clock(rnd.deadline_at)}."
    ]
    if first:
        kickoff = first[0].kickoff_at
        lines += ["", f"<b>Eerste wedstrijd ({clock(kickoff)})</b>"]
        for c in first:
            note = {"xi": " · advies: basis", "bench": " · advies: bank"}.get(
                advised.get(c.player_id), ""
            )
            warn = " ⚠️" if advised.get(c.player_id) == "xi" and c.confirmed in NOT_IN_XI else ""
            lines.append(f"{esc(c.name)} ({esc(c.club)}): {_call(c)}{note}{warn}")
    if later:
        lines += ["", "<b>Later dit weekend</b>"]
        for c in later:
            lines.append(f"{esc(c.name)} ({esc(c.club)}): {_call(c)}")
    told = told_advice(session, team, rnd)
    change = advice_change(told, rec) if told and rec and told.id != rec.id else None
    if change is not None:
        lines += ["", "<b>Advies gewijzigd</b>", *change_lines(session, change, told, rec, now)]
    lines += ["", *_advice_lines(session, rec)]
    return "\n".join(lines), lineup_buttons()


def captain(session, row, now):
    """Whether the captain starts, from the confirmed lineup of his match; when he doesn't,
    the best of the user's XI to switch to before he kicks off (`notify.captain`)."""
    rnd = session.get(m.Round, row.context["round_id"])
    fixture = session.get(m.Fixture, row.context["fixture_id"])
    if rnd is None or fixture is None:
        return "round_gone"
    if now >= fixture.kickoff_at:
        return "too_late"  # from his kickoff on, the captain can't be changed
    team = _team(session, row.user_id, rnd.season_id)
    ck = captaincy.checked(session, team, rnd) if team else None
    if ck is None:
        return "no_team"
    pid = row.context["player_id"]
    call = lineups.calls(session, rnd, [pid], now)[0]
    clubs = {c.id: c.short_name for c in session.scalars(select(m.Club))}

    def match(fixture_id: int | None) -> str:
        f = session.get(m.Fixture, fixture_id) if fixture_id else None
        if f is None:
            return "?"
        return f"{esc(clubs.get(f.home_club_id, '?'))}–{esc(clubs.get(f.away_club_id, '?'))}"

    if row.context["source"] == "sync":
        synced = f" ({when(ck.synced_at)})" if ck.synced_at else ""
        which = f"Gecheckt: de kapitein uit je laatste sync{synced}."
    elif row.context["source"] == "manual":
        which = "Gecheckt: de kapitein die je in TopScout invulde."
    else:
        which = "Gecheckt: de kapitein uit het TopScout-advies (geen sync na de deadline)."
    name = esc(call.name)
    if call.confirmed == "starting":
        text = (
            f"✅ Kapitein <b>{name}</b> staat in de basis "
            f"({match(fixture.id)}, {clock(fixture.kickoff_at)}).\n<i>{which}</i>"
        )
        return text, [[("Open TopScout", app_url("/"))]]
    why = {BENCH: "op de bank", ABSENT: "niet in de selectie"}.get(
        call.confirmed, "niet in de basis"
    )
    lines = [
        f"⚠️ Kapitein <b>{name}</b> speelt niet ({why}). "
        f"Wissel je kapitein vóór {clock(fixture.kickoff_at)}!",
        f"<i>{which}</i>",
        "",
    ]
    options = captaincy.alternatives(session, rnd, ck, now)
    if options:
        lines.append(f"<b>Beste vervangers</b> (×{captaincy.factor(session, rnd)})")
        for o in options:
            c = o.call
            state = "✅ basis" if c.confirmed == "starting" else "⏳ nog niet bevestigd"
            rumour = f" · gerucht: {esc(o.rumour)}" if o.rumour else ""
            lines.append(
                f"{esc(c.name)} ({esc(c.club)}): {match(c.fixture_id)} {when(c.kickoff_at)} · "
                f"{state} · ~{o.points:.0f} pt{rumour}"
            )
    else:
        lines.append("Geen vervanger: de rest van je basis is al begonnen of speelt niet.")
    return "\n".join(lines), lineup_buttons()


def _match_line(session, fixture: m.Fixture) -> str:
    clubs = {c.id: c.short_name for c in session.scalars(select(m.Club))}
    home, away = clubs.get(fixture.home_club_id, "?"), clubs.get(fixture.away_club_id, "?")
    return f"{esc(home)}–{esc(away)}, {when(fixture.kickoff_at)}"


def captain_news(session, row, now):
    """The early warning (slice 7): a trusted source reports that the captain won't start.
    Re-checked at send time: the same captain, the claim still the source's latest."""
    rnd = session.get(m.Round, row.context["round_id"])
    fixture = session.get(m.Fixture, row.context["fixture_id"])
    if rnd is None or fixture is None:
        return "round_gone"
    if now >= fixture.kickoff_at:
        return "too_late"
    if not newsfeed.visible_to(session, row.user_id):
        return "news_off"
    team = _team(session, row.user_id, rnd.season_id)
    ck = captaincy.checked(session, team, rnd) if team else None
    if ck is None or ck.player_id != row.context["player_id"]:
        return "captain_changed"
    snap = row.context["claim"]
    claim = session.get(m.NewsClaim, snap["claim_id"])
    if claim is None or claim.status != "active":
        return "claim_gone"
    player = session.get(m.Player, ck.player_id)
    says = newsfeed.SAYS_THAT.get(snap["value"], snap["value"])
    lines = [
        f"📰 <b>Vroeg bericht</b> over je kapitein: {esc(snap['source'])} meldt dat "
        f"<b>{esc(player.name)}</b> {says} ({_match_line(session, fixture)}).",
        f"<i>“{esc(snap['quote'][:300])}”</i>",
        "Kapitein wisselen? Dit is een vroeg bericht: de bevestigde opstelling volgt ongeveer "
        "40 minuten voor de aftrap, en dan hoor je het opnieuw.",
        "",
    ]
    options = captaincy.alternatives(session, rnd, ck, now)
    if options:
        lines.append(f"<b>Beste vervangers</b> (×{captaincy.factor(session, rnd)})")
        for o in options:
            c = o.call
            rumour = f" · gerucht: {esc(o.rumour)}" if o.rumour else ""
            lines.append(
                f"{esc(c.name)} ({esc(c.club)}): {when(c.kickoff_at)} · ~{o.points:.0f} pt{rumour}"
            )
    return "\n".join(lines), lineup_buttons()


def captain_news_fix(session, row, now):
    """The one correction after an early warning: a trusted source now has him starting
    or fit, or the reported article was changed (R11, R12)."""
    fixture = session.get(m.Fixture, row.context["fixture_id"])
    if fixture is None:
        return "round_gone"
    if now >= fixture.kickoff_at:
        return "too_late"
    player = session.get(m.Player, row.context["player_id"])
    warned = row.context["warned"]
    if row.context["why"] == "withdrawn":
        text = (
            f"↩️ <b>Correctie</b>: {esc(warned['source'])} heeft het bericht over "
            f"<b>{esc(player.name)}</b> aangepast; het staat er niet meer. De bevestigde "
            "opstelling volgt voor de aftrap."
        )
    else:
        snap = row.context["claim"]
        says = newsfeed.SAYS_THAT.get(snap["value"], snap["value"])
        text = (
            f"↩️ <b>Correctie</b>: {esc(snap['source'])} meldt nu dat <b>{esc(player.name)}</b> "
            f"{says} ({_match_line(session, fixture)}).\n<i>“{esc(snap['quote'][:300])}”</i>"
        )
    return text, [[("Open TopScout", app_url("/"))]]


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


def ops(session, row, now):
    alert = session.get(m.OpsAlert, row.context["alert_id"])
    # Only a resolved alert is dropped: `info` notices are acknowledged as soon as the
    # healthchecks forwarder has seen them, which may be before this send.
    if alert is None or alert.resolved_at is not None:
        return "resolved"
    icon = {"critical": "🚨", "warning": "⚠️", "info": "\u2139\ufe0f"}.get(alert.severity, "")
    return f"{icon} <b>{esc(alert.kind)}</b>: {esc(alert.summary)}", None


# Each kind's text (`notify.kinds` lists the kinds). A deadline kind's renderer also gets
# its round, checked above to be still open under the same deadline.
RENDERERS = {
    "nudge": nudge,
    "advice": advice_changed,
    "final": final_call,
    "moved": moved,
    "avail": availability,
    "captain": captain,
    "captain_news": captain_news,
    "captain_news_fix": captain_news_fix,
    "ops": ops,
}
