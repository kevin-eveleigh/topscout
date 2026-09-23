"""Narrow, revocable ingest tokens (D7). Only a SHA-256 of the token is stored: the
tokens carry 256 random bits, so a fast hash is enough and a lookup by hash is exact."""

from __future__ import annotations

import hashlib
import secrets
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from topscout.core.models import IngestToken

PREFIX = "tsi_"


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create(session: Session, name: str, sources: list[str]) -> str:
    """Create a token and return it. It is never shown again."""
    token = PREFIX + secrets.token_urlsafe(32)
    session.add(IngestToken(name=name, token_hash=digest(token), sources=sources))
    session.flush()
    return token


def verify(session: Session, token: str | None, *, touch: bool = True) -> IngestToken | None:
    if not token or not token.startswith(PREFIX) or len(token) > 128:
        return None
    row = session.scalar(
        select(IngestToken).where(
            IngestToken.token_hash == digest(token), IngestToken.revoked_at.is_(None)
        )
    )
    if row is not None and touch:
        row.last_used_at = datetime.now(UTC)
    return row


def revoke(session: Session, name: str) -> bool:
    done = session.execute(
        update(IngestToken)
        .where(IngestToken.name == name, IngestToken.revoked_at.is_(None))
        .values(revoked_at=datetime.now(UTC))
    ).rowcount
    return bool(done)


def allows(sources: list[str], adapter: str) -> bool:
    """Sources are adapter keys or prefixes ending in a dot ("scorito.")."""
    return any(adapter == s or (s.endswith(".") and adapter.startswith(s)) for s in sources)
