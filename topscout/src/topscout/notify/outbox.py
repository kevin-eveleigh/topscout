"""The notification outbox: one row per message that should exist, keyed so it can exist
only once, rendered and sent when due on the `alerts` queue (D6).

- Keys carry what makes a message unique: a reminder's (round, deadline), an
  availability change's id, an owner alert's summary, and the channel (an email's key
  ends in `:email`). Enqueueing the same key again is a no-op, which is how "exactly one
  alert per change" holds under retries and restarts.
- A reminder whose deadline moved is cancelled, never sent: the sender re-checks the
  round's deadline against the one in the row's context.
- What holds for every row of a kind (`notify.kinds`) is checked here before rendering:
  a row unsent too long is cancelled `stale`, and one whose user has since switched its
  kind off is cancelled `switched_off`.
- Text is rendered at send time, so the T-30 alert reads the freshest lineups.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.notify.kinds import KINDS, switched_on

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 5


def enqueue(
    session: Session,
    key: str,
    kind: str,
    user_id: int | None,
    due_at: datetime,
    now: datetime,
    context: dict[str, Any] | None = None,
    channel: str = "telegram",
) -> bool:
    """Add a message unless its key exists. True when it was added."""
    stmt = (
        insert(m.Notification)
        .values(
            key=key,
            kind=kind,
            user_id=user_id,
            due_at=due_at,
            created_at=now,
            context=context or {},
            channel=channel,
            attempts=0,
        )
        .on_conflict_do_nothing(index_elements=["key"])
        .returning(m.Notification.id)
    )
    return session.execute(stmt).scalar() is not None


def cancel(session: Session, row: m.Notification, reason: str, now: datetime) -> None:
    row.cancelled_at = now
    row.cancel_reason = reason


def pending(session: Session, now: datetime, limit: int = 50) -> list[m.Notification]:
    N = m.Notification
    return list(
        session.scalars(
            select(N)
            .where(N.sent_at.is_(None), N.cancelled_at.is_(None), N.due_at <= now)
            .order_by(N.due_at, N.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
    )


def _void(session: Session, row: m.Notification, now: datetime) -> str | None:
    """Why this row's kind says not to send it any more, if it does."""
    kind = KINDS.get(row.kind)
    if kind is None:
        return None  # the renderer cancels an unknown kind
    if kind.stale and now - row.due_at > kind.stale:
        return "stale"
    if row.user_id is not None and not switched_on(
        session.get(m.NotificationPref, row.user_id), row.kind
    ):
        return "switched_off"
    return None


# A renderer returns the text and optional buttons, or a reason to cancel.
Rendered = tuple[str, list | None] | str
Sender = Callable[[m.Notification, str, list | None], str | None]


def send_due(
    session: Session,
    now: datetime,
    render: Callable[[Session, m.Notification, datetime], Rendered],
    send: Sender,
) -> dict[str, int]:
    """Render and send what is due. `send` returns None on success, else an error text
    (or "cancel:<reason>" when retrying is pointless)."""
    counts = {"sent": 0, "cancelled": 0, "failed": 0}
    for row in pending(session, now):
        reason = _void(session, row, now)
        if reason is not None:
            cancel(session, row, reason, now)
            counts["cancelled"] += 1
            continue
        try:
            rendered = render(session, row, now)
        except Exception as exc:  # a render bug must not block the rest of the outbox
            log.exception("rendering notification %s failed", row.key)
            row.attempts += 1
            row.last_error = f"render: {exc!r}"[:500]
            if row.attempts >= MAX_ATTEMPTS:
                cancel(session, row, "render_failed", now)
            counts["failed"] += 1
            continue
        if isinstance(rendered, str):
            cancel(session, row, rendered, now)
            counts["cancelled"] += 1
            continue
        text, buttons = rendered
        row.body = text
        error = send(row, text, buttons)
        if error is None:
            row.sent_at = now
            counts["sent"] += 1
        elif error.startswith("cancel:"):
            cancel(session, row, error[7:], now)
            counts["cancelled"] += 1
        else:
            row.attempts += 1
            row.last_error = error[:500]
            row.due_at = now + timedelta(minutes=min(2**row.attempts, 15))
            if row.attempts >= MAX_ATTEMPTS:
                cancel(session, row, "send_failed", now)
            counts["failed"] += 1
        session.flush()
    return counts
