"""Real raw payloads (legacy Laravel `scraped_payloads`, exported by
scripts/export_payload_fixtures.py) as `Fetched` objects, and helpers to ingest them."""

from __future__ import annotations

import gzip
import json
from datetime import datetime
from functools import cache
from pathlib import Path

from sqlalchemy.orm import Session

from topscout.ingest import service
from topscout.ingest.sources.base import Fetched

DIR = Path(__file__).parent / "fixtures" / "payloads"
ROUND7_MATCHES = [64445, 64484, 64492, 64510, 64558, 64627, 64646, 64717, 64724]
# The order the agent fetches in: structure first, then the rows others refer to.
SCORITO_ROUND7 = [
    "market_structure", "game_phases", "round_enriched_7346", "round_enriched_7350",
    "teams", "team_players", "prices_0831", "prices_0903", "round_matches_7346",
    "matches_7346", *(f"match_overview_{m}" for m in ROUND7_MATCHES), "points_7346",
]  # fmt: skip


@cache
def manifest() -> dict[str, dict]:
    return json.loads((DIR / "manifest.json").read_text())


def body(name: str) -> bytes:
    return gzip.decompress((DIR / f"{name}.gz").read_bytes())


def load(name: str, *, fetched_at: datetime | None = None, content: bytes | None = None) -> Fetched:
    meta = manifest()[name]
    return Fetched(
        adapter=meta["adapter"],
        endpoint=meta["endpoint"],
        params=meta["params"],
        body=content if content is not None else body(name),
        content_type=meta["content_type"],
        fetched_at=fetched_at or datetime.fromisoformat(meta["fetched_at"]),
    )


def ingest(session: Session, *names: str, followups: bool = True, **kw) -> dict[str, object]:
    """Store and parse payloads in order, as the API + worker would."""
    reports = {}
    for name in names:
        stored = service.store(session, load(name, **kw), "test")
        reports[name] = (
            service.parse(session, stored.raw_payload_id, followups=followups)
            if stored.needs_parse
            else None
        )
    session.flush()
    return reports
