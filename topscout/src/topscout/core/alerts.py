"""Owner alerts (`ops_alert`): one open row per (kind, key), refreshed while the cause
lasts, resolved when it goes away. Parity mismatches, stale agent data and parse errors
all land here; the admin view lists them and the worker forwards open ones to the
owner's channel (healthchecks.io until Telegram arrives in slice 5).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import case, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from topscout.core.models import OpsAlert

OPEN = OpsAlert.resolved_at.is_(None)


def _now() -> datetime:
    return datetime.now(UTC)


def raise_alert(
    session: Session,
    kind: str,
    key: str,
    summary: str,
    *,
    severity: str = "warning",
    details: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> None:
    at = now or _now()
    stmt = insert(OpsAlert).values(
        kind=kind,
        key=key,
        severity=severity,
        summary=summary,
        details=details or {},
        first_seen_at=at,
        last_seen_at=at,
    )
    table = OpsAlert.__table__
    session.execute(
        stmt.on_conflict_do_update(
            index_elements=["kind", "key"],
            index_where=text("resolved_at IS NULL"),
            set_={
                "severity": stmt.excluded.severity,
                "summary": stmt.excluded.summary,
                "details": stmt.excluded.details,
                "last_seen_at": stmt.excluded.last_seen_at,
                # Something new about an acknowledged alert makes it alert again.
                "acknowledged_at": case(
                    (table.c.summary != stmt.excluded.summary, None),
                    else_=table.c.acknowledged_at,
                ),
            },
        )
    )


def resolve(
    session: Session,
    kind: str,
    key: str | None = None,
    *,
    keep: set[str] | None = None,
    now: datetime | None = None,
) -> int:
    """Resolve the open alert (kind, key); with `keep`, every open alert of this kind
    whose key is not in `keep` (the checks that still fail)."""
    stmt = update(OpsAlert).where(OPEN, OpsAlert.kind == kind)
    if key is not None:
        stmt = stmt.where(OpsAlert.key == key)
    if keep:
        stmt = stmt.where(OpsAlert.key.not_in(keep))
    return session.execute(stmt.values(resolved_at=now or _now())).rowcount


def open_alerts(
    session: Session, kind: str | None = None, *, unacknowledged: bool = False
) -> list[OpsAlert]:
    stmt = select(OpsAlert).where(OPEN).order_by(OpsAlert.first_seen_at)
    if kind:
        stmt = stmt.where(OpsAlert.kind == kind)
    if unacknowledged:
        stmt = stmt.where(OpsAlert.acknowledged_at.is_(None))
    return list(session.scalars(stmt))


def acknowledge(session: Session, alert_id: int, *, now: datetime | None = None) -> bool:
    done = session.execute(
        update(OpsAlert).where(OPEN, OpsAlert.id == alert_id).values(acknowledged_at=now or _now())
    ).rowcount
    return bool(done)
