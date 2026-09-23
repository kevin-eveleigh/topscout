"""The parse side of an adapter: `parse` turns raw bytes into typed rows (pure, no
database), `apply` upserts them. Every normalized row gets `provenance`,
`raw_payload_id` and `parser_version` (D4).

Rows are keyed on the source's own ids (Scorito's market round, team, player, match and
contract ids), so a parse is idempotent and a re-parse overwrites with corrected values.
A row the legacy import created is *claimed* by the first parse that covers it: it takes
the new provenance and payload, and keeps its `legacy_id`.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from topscout.core import models as m

CHUNK = 2000


class ParseError(ValueError):
    """The payload doesn't have the shape this parser version expects."""


@dataclass
class Context:
    raw: m.RawPayload
    parser_version: str
    provenance: str

    @property
    def params(self) -> dict[str, Any]:
        return self.raw.params or {}

    @property
    def observed_at(self) -> datetime:
        """When the source last said this: the time a change stream records."""
        return self.raw.last_seen_at or self.raw.fetched_at

    def stamp(self) -> dict[str, Any]:
        return {
            "provenance": self.provenance,
            "raw_payload_id": self.raw.id,
            "parser_version": self.parser_version,
        }


@dataclass
class Report:
    counts: Counter = field(default_factory=Counter)
    # References the database can't resolve yet (a player the team list hasn't brought in).
    pending: Counter = field(default_factory=Counter)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"counts": dict(self.counts)}
        if self.pending:
            out["pending"] = dict(self.pending)
        if self.notes:
            out["notes"] = self.notes
        return out


class Parser:
    adapter: ClassVar[str]
    version: ClassVar[int]
    provenance: ClassVar[str] = "scorito"
    # Adapters whose latest payload is re-applied after this one succeeds, matched on
    # these params, because they reference rows this one creates (teams -> players ->
    # prices). This keeps the result independent of which payload arrived first.
    followups: ClassVar[tuple[str, ...]] = ()
    followup_keys: ClassVar[tuple[str, ...]] = ("market_id",)
    # Adapters whose latest payload is re-applied whatever its params: the injury sites,
    # whose names match better once the market pool is fresh.
    followup_any: ClassVar[tuple[str, ...]] = ()

    @property
    def parser_version(self) -> str:
        return f"{self.adapter}@{self.version}"

    def parse(self, body: bytes, params: dict[str, Any]) -> Any:
        raise NotImplementedError

    def apply(self, session: Session, parsed: Any, ctx: Context) -> Report:
        raise NotImplementedError

    def reset(self, session: Session, since: datetime | None) -> None:
        """Called before a reparse replays payloads fetched since `since`. Only change
        streams (availability) need it; keyed upserts simply overwrite."""


# --- helpers -----------------------------------------------------------------------------


def need(mapping: Any, *keys: str) -> Any:
    """Walk into a payload, raising ParseError (not KeyError) on a missing key."""
    value = mapping
    for key in keys:
        if not isinstance(value, dict) or key not in value:
            raise ParseError(f"missing {'.'.join(keys)}")
        value = value[key]
    return value


def ints(rows: Iterable[dict], key: str) -> list[int]:
    return [int(r[key]) for r in rows]


def upsert(
    session: Session,
    model: type[m.Base],
    rows: Sequence[dict[str, Any]],
    key: Sequence[str],
    *,
    keep: Sequence[str] = (),
) -> dict[tuple, int]:
    """INSERT .. ON CONFLICT (key) DO UPDATE every other column except `keep`.
    Returns natural key -> id."""
    ids: dict[tuple, int] = {}
    if not rows:
        return ids
    table = model.__table__
    cols = [c for c in rows[0] if c not in key and c not in keep]
    for i in range(0, len(rows), CHUNK):
        stmt = insert(table).values(list(rows[i : i + CHUNK]))
        stmt = stmt.on_conflict_do_update(
            index_elements=list(key), set_={c: stmt.excluded[c] for c in cols}
        ).returning(table.c.id, *(table.c[k] for k in key))
        for row in session.execute(stmt):
            ids[tuple(row[1:])] = row[0]
    return ids


def season_for(session: Session, params: dict[str, Any]) -> m.Season:
    market_id = params.get("market_id")
    season = session.scalar(select(m.Season).where(m.Season.scorito_market_id == market_id))
    if season is None:
        raise ParseError(f"no season for Scorito market {market_id}: ingest its structure first")
    return season


def id_map(session: Session, column, *where) -> dict[int, int]:
    """Source id -> our id, for one model column (e.g. Player.scorito_player_id)."""
    model = column.class_
    stmt = select(column, model.id).where(column.is_not(None), *where)
    return {int(src): our for src, our in session.execute(stmt)}
