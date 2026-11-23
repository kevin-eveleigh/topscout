"""What should be sent: deadline reminders, deadline-moved notices, availability alerts,
captain alerts and the owner's ops alerts, each enqueued once under its key.

**Reminders are keyed on (round, deadline)** (T8). A moved deadline plans new rows under
new keys and cancels the pending ones for the old deadline, so an old reminder can never
fire. Times are computed in Europe/Amsterdam, so the Friday nudge stays at its local
hour across the DST change; the T-30 alert is simply 30 minutes before the (UTC)
deadline.

- **Nudge:** 14:00 local on the deadline's day for an evening deadline (17:00 or later),
  else 19:00 local the evening before.
- **Final call (T-30):** 30 minutes before the deadline.
- **Availability:** each player's effective status is the statement that counts across
  sources (`core.availability`, the rule the model reads). A change of status writes one
  `availability_change`, which fans out once to every user whose current roster holds
  the player. The first run only seeds the table, so a deploy doesn't flood anyone.
- **Captain:** after the deadline, as soon as a confirmed lineup (sportsgambler's or
  Scorito's, whichever comes first) covers the side of a user's captain and his match
  hasn't kicked off: whether he starts, and if not whom to switch to (`notify.captain`).
  Once per user, round and match; a lineup that only shows after kickoff plans nothing.
- **Advice changed:** before the deadline, when the advice the user last had (the last
  message that showed it, or the Week page when they looked later) changed materially
  (`coach.recommend.advice_change`): once per new advice, 20 minutes after it, so a flip
  settles first. Nothing once the T-30 alert is near: that alert shows the change.
- **Captain early warning** (slice 7, `notify.news`): after the deadline and before the
  captain's confirmed lineup, a trusted source's report that he is out, on the bench
  or out of the squad: once per user, captain and match, plus at most one correction.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from topscout.coach import recommend, round_selection, teams
from topscout.core import alerts, availability
from topscout.core import models as m
from topscout.core.lineups import load as load_lineups
from topscout.ingest.parsers.lineups import is_placeholder
from topscout.notify import captain, lineups, outbox
from topscout.notify import news as newsfeed
from topscout.notify.kinds import KINDS
from topscout.settings import settings

AMS = ZoneInfo("Europe/Amsterdam")
FINAL_CALL = timedelta(minutes=30)
PLAN_AHEAD = timedelta(days=8)
MOVED_RECENT = timedelta(hours=6)
CAPTAIN_AHEAD = timedelta(hours=2)  # confirmed lineups come 10-60 minutes before kickoff
ADVICE_SETTLE = timedelta(minutes=20)  # re-solves follow the 10-minute projection runs
ADVICE_LAST = FINAL_CALL + timedelta(minutes=15)  # later than this, the T-30 alert tells it
ADVICE_KINDS = ("nudge", "advice")  # the messages that show the advice


def nudge_time(deadline: datetime) -> datetime:
    local = deadline.astimezone(AMS)
    if local.time() >= time(17, 0):
        at = datetime.combine(local.date(), time(14, 0), AMS)
    else:
        at = datetime.combine(local.date() - timedelta(days=1), time(19, 0), AMS)
    return at.astimezone(deadline.tzinfo)


def _key_time(at: datetime) -> str:
    return at.astimezone(AMS).isoformat(timespec="minutes")


def audience(session: Session, season_id: int, kind: str) -> list[tuple[int, str]]:
    """(user, channel) for users with a roster this season who want this kind of message
    (its switch in `notify.kinds`; the sender checks it again at send time),
    once per channel that reaches them: Telegram when linked (and not blocked), email
    when switched on. Only reachable users get a row: a message planned for someone who
    links Telegram later is planned then, not cancelled now and lost to its key."""
    P, T = m.NotificationPref, m.TelegramLink
    switch = getattr(P, KINDS[kind].switch)
    rows = session.execute(
        select(m.Team.user_id, T.chat_id.is_not(None) & T.blocked_at.is_(None), P.email)
        .join(m.AppUser, m.AppUser.id == m.Team.user_id)
        .outerjoin(T, T.user_id == m.Team.user_id)
        .outerjoin(P, P.user_id == m.Team.user_id)
        .where(
            m.Team.season_id == season_id,
            m.AppUser.disabled_at.is_(None),
            select(m.TeamRoster.id).where(m.TeamRoster.team_id == m.Team.id).exists(),
            switch.is_(None) | switch.is_(True),
        )
        .order_by(m.Team.user_id)
    ).all()
    out = []
    for user_id, telegram, email in rows:
        out += [(user_id, "telegram")] if telegram else []
        out += [(user_id, "email")] if email else []
    return out


def channel_key(key: str, channel: str) -> str:
    """Telegram keeps the keys it had before email existed; an email's ends in `:email`."""
    return key if channel == "telegram" else f"{key}:{channel}"


def plan_reminders(session: Session, now: datetime) -> int:
    rounds = session.scalars(
        select(m.Round).where(m.Round.deadline_at > now, m.Round.deadline_at <= now + PLAN_AHEAD)
    ).all()
    added = 0
    for rnd in rounds:
        deadline = rnd.deadline_at
        # Anything pending for this round under another deadline is void.
        for row in session.scalars(
            select(m.Notification).where(
                m.Notification.kind.in_(("nudge", "final")),
                m.Notification.sent_at.is_(None),
                m.Notification.cancelled_at.is_(None),
                m.Notification.context["round_id"].as_integer() == rnd.id,
            )
        ):
            if row.context.get("deadline") != deadline.isoformat():
                outbox.cancel(session, row, "deadline_moved", now)
        context = {"round_id": rnd.id, "round": rnd.number, "deadline": deadline.isoformat()}
        for kind, due in (("nudge", nudge_time(deadline)), ("final", deadline - FINAL_CALL)):
            # Planned late (a deploy, a moved deadline): a nudge still makes sense until
            # the final call; a final call only while its moment hasn't passed by much.
            late_limit = (
                deadline - FINAL_CALL if kind == "nudge" else deadline - timedelta(minutes=10)
            )
            if due < now - timedelta(hours=1) or now > late_limit:
                continue
            for user_id, channel in audience(session, rnd.season_id, kind):
                key = channel_key(f"{kind}:{user_id}:{rnd.id}:{_key_time(deadline)}", channel)
                added += outbox.enqueue(
                    session, key, kind, user_id, max(due, now), now, context, channel
                )
    return added


def plan_deadline_moves(session: Session, now: datetime) -> int:
    added = 0
    for change in session.scalars(
        select(m.RoundDeadlineChange).where(
            m.RoundDeadlineChange.observed_at > now - MOVED_RECENT,
            m.RoundDeadlineChange.previous_at.is_not(None),
            m.RoundDeadlineChange.deadline_at.is_not(None),
        )
    ):
        rnd = session.get(m.Round, change.round_id)
        if rnd.deadline_at != change.deadline_at or rnd.deadline_at <= now:
            continue  # superseded by a later move, or already past
        context = {"round_id": rnd.id, "round": rnd.number, "deadline": rnd.deadline_at.isoformat(),
                   "previous": change.previous_at.isoformat()}  # fmt: skip
        for user_id, channel in audience(session, rnd.season_id, "moved"):
            key = channel_key(f"moved:{user_id}:{rnd.id}:{_key_time(rnd.deadline_at)}", channel)
            added += outbox.enqueue(session, key, "moved", user_id, now, now, context, channel)
    return added


# --- the advice changed (2026-11-21) -------------------------------------------------------


def told_advice(session: Session, team: m.Team, rnd: m.Round) -> m.Recommendation | None:
    """The advice the user last had for this round: the one the last message that showed
    it carried (the Friday message, an advice-changed message, any channel), or the one
    the Week page showed when that is newer. None when no message showed this round's
    advice: then there is nothing to say changed."""
    N, R = m.Notification, m.Recommendation
    msg = session.scalars(
        select(N)
        .where(
            N.user_id == team.user_id,
            N.kind.in_(ADVICE_KINDS),
            N.sent_at.is_not(None),
            N.context["round_id"].as_integer() == rnd.id,
        )
        .order_by(N.sent_at.desc(), N.id.desc())
        .limit(1)
    ).first()
    if msg is None:
        return None
    if msg.context.get("advice_id"):
        told = session.get(R, msg.context["advice_id"])
    else:  # messages from before 2026-11-21 don't say: the newest advice when it was sent
        told = session.scalars(
            select(R)
            .where(R.team_id == team.id, R.round_id == rnd.id, R.created_at <= msg.sent_at)
            .order_by(R.created_at.desc(), R.id.desc())
            .limit(1)
        ).first()
    sel = round_selection.of(session, team.id, rnd.id)
    seen = (
        session.get(R, sel.seen_recommendation_id) if sel and sel.seen_recommendation_id else None
    )
    if seen is not None and (
        told is None or (seen.created_at, seen.id) > (told.created_at, told.id)
    ):
        return seen
    return told


def plan_advice_changes(session: Session, now: datetime) -> int:
    rnd = teams.next_round(session, now)
    if rnd is None or now >= rnd.deadline_at - ADVICE_LAST:
        return 0
    channels: dict[int, list[str]] = {}
    for user_id, channel in audience(session, rnd.season_id, "advice"):
        channels.setdefault(user_id, []).append(channel)
    added = 0
    for user_id, reach in channels.items():
        team = session.scalar(
            select(m.Team).where(m.Team.user_id == user_id, m.Team.season_id == rnd.season_id)
        )
        told = told_advice(session, team, rnd) if team else None
        current = recommend.latest(session, team.id, rnd.id) if told else None
        if current is None or current.id == told.id:
            continue
        if recommend.advice_change(told, current) is None:
            continue
        due = max(current.created_at + ADVICE_SETTLE, now)
        if due > rnd.deadline_at - ADVICE_LAST:
            continue  # the T-30 alert shows it
        context = {"round_id": rnd.id, "round": rnd.number, "deadline": rnd.deadline_at.isoformat(),
                   "from_id": told.id, "advice_id": current.id}  # fmt: skip
        for channel in reach:
            key = channel_key(f"advice:{user_id}:{rnd.id}:{current.id}", channel)
            added += outbox.enqueue(session, key, "advice", user_id, due, now, context, channel)
    return added


# --- the captain ------------------------------------------------------------------------


def plan_captains(session: Session, now: datetime) -> int:
    F, R = m.Fixture, m.Round
    # Matches about to kick off in a round whose deadline has passed (usually one round;
    # two when a midweek round's deadline comes before the last round's last match).
    upcoming = [
        f
        for f in session.scalars(
            select(F)
            .join(R, R.id == F.round_id)
            .where(R.deadline_at <= now, F.kickoff_at > now, F.kickoff_at <= now + CAPTAIN_AHEAD)
        )
        if f.status != "postponed" and not is_placeholder(f.kickoff_at)
    ]
    if not upcoming:
        return 0
    # A match counts once a confirmed lineup covers one of its sides (core.lineups).
    with_lineup = load_lineups(session, [f.id for f in upcoming], until=now).confirmed_fixtures()
    added = 0
    for round_id in sorted({f.round_id for f in upcoming if f.id in with_lineup}):
        added += _plan_round_captains(session, session.get(R, round_id), with_lineup, now)
    return added


def _plan_round_captains(
    session: Session, rnd: m.Round, with_lineup: set[int], now: datetime
) -> int:
    channels: dict[int, list[str]] = {}
    for user_id, channel in audience(session, rnd.season_id, "captain"):
        channels.setdefault(user_id, []).append(channel)
    added = 0
    for user_id, reach in channels.items():
        team = session.scalar(
            select(m.Team).where(m.Team.user_id == user_id, m.Team.season_id == rnd.season_id)
        )
        ck = captain.checked(session, team, rnd) if team else None
        if ck is None:
            continue
        call = lineups.calls(session, rnd, [ck.player_id], now)[0]
        # His own side must be covered: a lineup of the other club alone says nothing.
        if call.fixture_id not in with_lineup or call.confirmed is None:
            continue
        context = {"round_id": rnd.id, "round": rnd.number, "fixture_id": call.fixture_id,
                   "player_id": ck.player_id, "source": ck.source}  # fmt: skip
        for channel in reach:
            key = channel_key(f"captain:{user_id}:{rnd.id}:{call.fixture_id}", channel)
            added += outbox.enqueue(session, key, "captain", user_id, now, now, context, channel)
    return added


def plan_captain_news(session: Session, now: datetime) -> int:
    """The early warning and its correction (slice 7). Warnings are keyed on (user,
    fixture, captain), so later claims with the same value add nothing; a correction
    has its own key, so there is at most one."""
    if not newsfeed.enabled():
        return 0
    F, R = m.Fixture, m.Round
    rounds = session.scalars(
        select(R)
        .where(
            R.deadline_at <= now,
            select(F.id)
            .where(F.round_id == R.id, F.kickoff_at > now, F.kickoff_at <= now + PLAN_AHEAD)
            .exists(),
        )
        .order_by(R.deadline_at)
    ).all()
    added = 0
    for rnd in rounds:
        channels: dict[int, list[str]] = {}
        for user_id, channel in audience(session, rnd.season_id, "captain_news"):
            if newsfeed.visible_to(session, user_id):
                channels.setdefault(user_id, []).append(channel)
        for user_id, reach in channels.items():
            team = session.scalar(
                select(m.Team).where(m.Team.user_id == user_id, m.Team.season_id == rnd.season_id)
            )
            ck = captain.checked(session, team, rnd) if team else None
            if ck is None:
                continue
            call = lineups.calls(session, rnd, [ck.player_id], now)[0]
            if call.fixture_id is None or call.kickoff_at is None or call.kickoff_at <= now:
                continue
            base = f"{user_id}:{call.fixture_id}:{ck.player_id}"
            currents = newsfeed.current_claims(session, [ck.player_id], [call.fixture_id]).get(
                (ck.player_id, call.fixture_id), []
            )
            context = {"round_id": rnd.id, "fixture_id": call.fixture_id,
                       "player_id": ck.player_id, "source": ck.source}  # fmt: skip
            warned = session.scalars(
                select(m.Notification).where(
                    m.Notification.key.in_([channel_key(f"captain_news:{base}", c) for c in reach]),
                    m.Notification.sent_at.is_not(None),
                )
            ).first()
            if warned is None:
                if call.confirmed is not None:
                    continue  # the confirmed lineup is in: its own alert is the check
                hit = newsfeed.trigger(currents)
                if hit is None:
                    continue
                for channel in reach:
                    key = channel_key(f"captain_news:{base}", channel)
                    ctx = {**context, "claim": newsfeed.snapshot(hit)}
                    added += outbox.enqueue(session, key, "captain_news", user_id, now, now, ctx,
                                            channel)  # fmt: skip
                continue
            claim = session.get(m.NewsClaim, warned.context["claim"]["claim_id"])
            back = newsfeed.reversal(currents)
            withdrawn = claim is None or claim.status == "withdrawn"
            if back is None and not withdrawn:
                continue
            fix = {**context, "warned": warned.context["claim"],
                   "why": "withdrawn" if back is None else "reversal",
                   "claim": newsfeed.snapshot(back) if back else None}  # fmt: skip
            for channel in reach:
                key = channel_key(f"captain_news_fix:{base}", channel)
                added += outbox.enqueue(session, key, "captain_news_fix", user_id, now, now, fix,
                                        channel)  # fmt: skip
    return added


# --- availability ------------------------------------------------------------------------


def effective_statements(session: Session, season_id: int) -> dict[int, m.AvailabilitySignal]:
    """Per player, the statement that counts (`core.availability`, the model's rule, on
    the model's input: this season's statements, the paused sources left out)."""
    signals = availability.statements(session, season_id, ignore=settings().paused)
    A, F = m.Appearance, m.Fixture
    last_played = dict(
        session.execute(
            select(A.player_id, func.max(F.kickoff_at))
            .join(F, F.id == A.fixture_id)
            .where(A.minutes > 0, F.status == "played")
            .group_by(A.player_id)
        ).all()
    )
    return availability.effective((_Listed(s) for s in signals), last_played)


def _stopped_counting(session: Session, signal_id: int, season_id: int) -> bool:
    """Whether a statement no longer counts though nobody said anything new: its source
    is paused (2026-11-18: 30 fcupdate-only players), or it is last season's."""
    row = session.get(m.AvailabilitySignal, signal_id)
    return row is None or row.source in settings().paused or row.season_id != season_id


class _Listed:
    """An `availability_signal` row as a `core.availability.Statement`."""

    def __init__(self, row: m.AvailabilitySignal):
        self.row = row
        self.player_id, self.source, self.status = row.player_id, row.source, row.status
        self.observed_at, self.expected_return = row.observed_at, row.expected_return
        self.listed = row.detail != availability.NO_LONGER_LISTED


def detect_availability(session: Session, now: datetime) -> int:
    """Record every change of a player's effective status. Returns how many.

    - Same status as before: only the details (reason, expected return) are refreshed.
    - A player seen for the first time: news only if he isn't available (and never
      while seeding an empty table).
    - No statement counts any more (every source stopped listing him, or a match he
      played voided them): he is available.
    - A different status: news."""
    season = teams.current_season(session, now)
    if season is None:
        return 0
    current = {s.player_id: s for s in session.scalars(select(m.AvailabilityState))}
    seeding = not current
    standing = {pid: x.row for pid, x in effective_statements(session, season.id).items()}
    changes = 0
    for pid in sorted(set(standing) | set(current)):
        row = standing.get(pid)
        status = row.status if row is not None else "available"
        state = current.get(pid)
        previous = state.status if state is not None else None
        # A statement that stopped counting without anyone saying anything new: no news.
        quiet = (
            state is not None
            and state.signal_id is not None
            and previous != status
            and _stopped_counting(session, state.signal_id, season.id)
        )
        changed_at = row.observed_at if row is not None else now
        if state is None:
            state = m.AvailabilityState(player_id=pid, changed_at=changed_at)
            session.add(state)
        elif previous != status:
            state.changed_at = changed_at
        state.status = status
        state.reason = row.reason if row is not None else None
        state.expected_return = row.expected_return if row is not None else None
        state.signal_id = row.id if row is not None else None
        first_seen = previous is None
        news = (previous != status) and not (first_seen and (seeding or status == "available"))
        if not news or quiet:
            continue
        session.add(
            m.AvailabilityChange(
                player_id=pid, previous_status=previous, status=status,
                reason=state.reason, expected_return=state.expected_return,
                detail=row.detail if row is not None else None,
                source=row.source if row is not None else None,
                signal_id=state.signal_id, changed_at=now,
            )
        )  # fmt: skip
        changes += 1
    session.flush()
    return changes


def fan_out_availability(session: Session, now: datetime) -> int:
    pending = session.scalars(
        select(m.AvailabilityChange)
        .where(m.AvailabilityChange.fanned_out_at.is_(None))
        .order_by(m.AvailabilityChange.id)
    ).all()
    if not pending:
        return 0
    season = teams.current_season(session, now)
    added = 0
    owners = _owners(session, season.id) if season else {}
    wanting = audience(session, season.id, "avail") if season else []
    for change in pending:
        holders = owners.get(change.player_id, set())
        for user_id, channel in wanting:
            if user_id not in holders:
                continue
            key = channel_key(f"avail:{change.id}:{user_id}", channel)
            context = {"change_id": change.id, "player_id": change.player_id}
            added += outbox.enqueue(session, key, "avail", user_id, now, now, context, channel)
        change.fanned_out_at = now
    return added


def _owners(session: Session, season_id: int) -> dict[int, set[int]]:
    """player -> users whose current roster (this season) holds him."""
    rows = session.execute(
        text(
            """
            SELECT DISTINCT ON (r.team_id) r.id, r.user_id
            FROM team_roster r JOIN team t ON t.id = r.team_id
            WHERE t.season_id = :season
            ORDER BY r.team_id, r.created_at DESC, r.id DESC
            """
        ),
        {"season": season_id},
    ).all()
    out: dict[int, set[int]] = {}
    for roster_id, user_id in rows:
        for pid in session.scalars(
            select(m.TeamRosterPlayer.player_id).where(m.TeamRosterPlayer.roster_id == roster_id)
        ):
            out.setdefault(pid, set()).add(user_id)
    return out


# --- the owner's ops alerts ----------------------------------------------------------------


def email_of(session: Session, user_id: int | None) -> str | None:
    """Where a user's email reminders go, while they are switched on."""
    pref = session.get(m.NotificationPref, user_id) if user_id else None
    user = session.get(m.AppUser, user_id) if user_id else None
    if pref is None or not pref.email or user is None or user.disabled_at is not None:
        return None
    return user.email


def telegram_chat(session: Session, user_id: int) -> int | None:
    link = session.get(m.TelegramLink, user_id)
    return link.chat_id if link and link.chat_id and link.blocked_at is None else None


def plan_ops(session: Session, now: datetime) -> int:
    """Every open owner alert the owner hasn't accepted, once per summary (a changed
    summary is news)."""
    owner = session.scalar(
        select(m.AppUser)
        .where(m.AppUser.is_owner.is_(True), m.AppUser.disabled_at.is_(None))
        .order_by(m.AppUser.id)
    )
    if owner is None or telegram_chat(session, owner.id) is None:
        return 0  # nothing is planned until the owner's Telegram is linked
    added = 0
    for a in alerts.open_alerts(session):
        # Acknowledged means "accepted for now", except for notices, which `notify_owner`
        # acknowledges as soon as healthchecks has seen them.
        if a.acknowledged_at is not None and a.severity != "info":
            continue
        digest = hashlib.sha256(a.summary.encode()).hexdigest()[:12]
        added += outbox.enqueue(session, f"ops:{a.id}:{digest}", "ops", owner.id, now, now,
                                {"alert_id": a.id})  # fmt: skip
    return added
