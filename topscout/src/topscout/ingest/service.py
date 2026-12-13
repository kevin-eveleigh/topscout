"""Raw first, then parse (D4).

- `store` keeps every distinct payload once, keyed on (source, endpoint, params,
  content). Seeing the same content again only moves `last_seen_at`, which is what
  "data as of" means.
- `parse` runs one adapter's parse + apply inside a savepoint. A failure rolls back
  every row it touched and records `parse_error` on the payload, plus an owner alert.
- `reparse` replays stored payloads through the current parsers. A parser fix is a
  version bump and a reparse, never one-off SQL. Projection runs that may have read the
  re-parsed data are marked stale.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import exists, func, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from topscout.core import alerts
from topscout.core.models import ProjectionRun, RawPayload
from topscout.ingest.parsers import PARSERS
from topscout.ingest.parsers.base import Context, Report
from topscout.ingest.sources.base import Fetched

log = logging.getLogger(__name__)

SEEN = func.coalesce(RawPayload.last_seen_at, RawPayload.fetched_at)


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class Stored:
    raw_payload_id: int
    created: bool
    # True when the payload must be (re-)parsed: it is new, never parsed, or its content
    # came back after different content for the same request (A, B, A).
    needs_parse: bool


def store(session: Session, fetched: Fetched, fetched_by: str) -> Stored:
    values = {
        "source": fetched.adapter,
        "endpoint": fetched.endpoint,
        "params_hash": fetched.params_hash,
        "content_hash": fetched.content_hash,
    }
    stmt = (
        insert(RawPayload)
        .values(
            **values,
            params=fetched.params,
            content_type=fetched.content_type,
            body=fetched.body,
            fetched_by=fetched_by,
            fetched_at=fetched.fetched_at,
            last_seen_at=fetched.fetched_at,
        )
        .on_conflict_do_nothing(index_elements=list(values))
        .returning(RawPayload.id)
    )
    new_id = session.scalar(stmt)
    if new_id is not None:
        return Stored(new_id, created=True, needs_parse=True)

    raw = session.scalars(
        select(RawPayload).where(*(getattr(RawPayload, k) == v for k, v in values.items()))
    ).one()
    seen = raw.last_seen_at or raw.fetched_at
    flipped_back = session.scalar(
        select(
            exists().where(
                RawPayload.source == raw.source,
                RawPayload.endpoint == raw.endpoint,
                RawPayload.params_hash == raw.params_hash,
                RawPayload.id != raw.id,
                seen < SEEN,
            )
        )
    )
    raw.last_seen_at = max(seen, fetched.fetched_at)
    if raw.pruned_at is not None:  # the same page again: we have its body back
        raw.body, raw.pruned_at = fetched.body, None
    return Stored(raw.id, created=False, needs_parse=bool(flipped_back) or raw.parsed_at is None)


def latest_payloads(session: Session, adapter: str, match: dict[str, Any]) -> list[int]:
    """The newest payload per request (endpoint + params) of an adapter whose params
    contain `match`: e.g. every match overview of one round."""
    stmt = select(RawPayload.id).where(RawPayload.source == adapter)
    if match:
        stmt = stmt.where(RawPayload.params.contains(match))
    stmt = stmt.distinct(RawPayload.endpoint, RawPayload.params_hash).order_by(
        RawPayload.endpoint, RawPayload.params_hash, SEEN.desc(), RawPayload.id.desc()
    )
    return sorted(session.scalars(stmt))


def parse(
    session: Session,
    raw_payload_id: int,
    *,
    followups: bool = True,
    _visited: set[str] | None = None,
) -> Report | None:
    """Parse one stored payload. Returns the apply report, or None when it failed (the
    error is on the payload). The caller owns the transaction."""
    raw = session.get(RawPayload, raw_payload_id)
    if raw is None:
        raise LookupError(f"raw payload {raw_payload_id} not found")
    if raw.pruned_at is not None:  # its body is gone; what it gave is kept
        return None
    parser = PARSERS.get(raw.source)
    at = _now()
    if parser is None:
        raw.parse_error, raw.parsed_at = f"no parser for source {raw.source!r}", at
        return None
    ctx = Context(raw, parser.parser_version, parser.provenance)
    try:
        with session.begin_nested():
            report = parser.apply(session, parser.parse(raw.body, ctx.params), ctx)
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"[:2000]
        raw.parse_error, raw.parsed_at, raw.parser_version = message, at, parser.parser_version
        log.warning("parse failed: %s #%s: %s", raw.source, raw.id, message)
        alerts.raise_alert(
            session,
            "parse_error",
            raw.source,
            f"{raw.source} payload #{raw.id} failed to parse ({parser.parser_version}): {message}",
            details={"raw_payload_id": raw.id, "parser_version": parser.parser_version},
            now=at,
        )
        return None

    raw.parse_error, raw.parsed_at, raw.parser_version = None, at, parser.parser_version
    newer_failure = session.scalar(
        select(
            exists().where(
                RawPayload.source == raw.source,
                RawPayload.parse_error.is_not(None),
                tuple_(SEEN, RawPayload.id) > tuple_(raw.last_seen_at or raw.fetched_at, raw.id),
            )
        )
    )
    if not newer_failure:
        alerts.resolve(session, "parse_error", raw.source, now=at)

    visited = (_visited or set()) | {raw.source}
    if followups:
        match = {k: ctx.params[k] for k in parser.followup_keys if k in ctx.params}
        todo = [(a, match) for a in parser.followups] + [(a, {}) for a in parser.followup_any]
        for adapter, where in todo:
            if adapter in visited:
                continue
            for nxt in latest_payloads(session, adapter, where):
                parse(session, nxt, _visited=visited | {adapter})
    return report


def adapters_for(source: str) -> list[str]:
    """`scorito` selects every scorito.* adapter; a full key selects just that one."""
    keys = [k for k in PARSERS if k == source or k.startswith(source + ".")]
    if not keys:
        raise ValueError(f"unknown source {source!r}; known: {sorted(PARSERS)}")
    return keys


def mark_projection_runs_stale(
    session: Session, since: datetime | None, reason: str, *, now: datetime | None = None
) -> int:
    """Flag v3 projection runs that may have read re-parsed data (their data cutoff is at
    or after the earliest re-parsed payload). Legacy runs are a fixed baseline."""
    stmt = update(ProjectionRun).where(
        ProjectionRun.provenance != "legacy_import", ProjectionRun.stale_since.is_(None)
    )
    if since is not None:
        cutoff = func.coalesce(ProjectionRun.as_of, ProjectionRun.completed_at)
        stmt = stmt.where(cutoff >= since)
    return session.execute(stmt.values(stale_since=now or _now(), stale_reason=reason)).rowcount


def reparse(session: Session, source: str, since: datetime | None = None) -> dict[str, Any]:
    """Replay every stored payload of `source` seen since `since`, oldest first, through
    the current parsers, in one transaction. Follow-ups are off: the replay itself
    brings every dependency in order. A pruned payload (an old news page) has no body
    to replay and is skipped; what it gave stays."""
    keys = adapters_for(source)
    for key in keys:
        PARSERS[key].reset(session, since)
    stmt = select(RawPayload.id, SEEN).where(
        RawPayload.source.in_(keys), RawPayload.pruned_at.is_(None)
    )
    if since is not None:
        stmt = stmt.where(since <= SEEN)
    rows = session.execute(stmt.order_by(SEEN, RawPayload.id)).all()
    ok = failed = 0
    for raw_id, _ in rows:
        if parse(session, raw_id, followups=False) is None:
            failed += 1
        else:
            ok += 1
    earliest = rows[0][1] if rows else None
    stale = 0
    if rows:
        reason = f"reparse {source} since {since.isoformat() if since else 'the start'}"
        stale = mark_projection_runs_stale(session, earliest, reason)
    return {
        "adapters": keys,
        "payloads": len(rows),
        "parsed": ok,
        "failed": failed,
        "projection_runs_marked_stale": stale,
    }
