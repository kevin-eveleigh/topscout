"""The agent's local state: a small JSON file, written atomically, mode 600.

It holds what the agent needs to plan (the round calendar, each round's matches and
their kickoffs, as read from payloads it fetched itself) and when it last fetched each
request. It never holds the ingest token: that lives in the macOS keychain.
"""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from topscout.ingest.sources import scorito
from topscout.ingest.sources.base import Fetched
from topscout.ingest.sources.scorito import RoundInfo, utc


def default_dir() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library/Application Support/TopScout"
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "topscout"


def _iso(at: datetime | None) -> str | None:
    return at.isoformat() if at else None


@dataclass
class State:
    path: Path
    fetched: dict[str, str] = field(default_factory=dict)  # request key -> ISO time
    rounds: list[RoundInfo] = field(default_factory=list)
    round_matches: dict[int, list[int]] = field(default_factory=dict)
    kickoffs: dict[int, tuple[datetime | None, bool]] = field(default_factory=dict)
    # Matches whose overview showed both lineups: their pre-kickoff polling stops.
    lineups: set[int] = field(default_factory=set)
    # Host -> until when we leave it alone: a block on one Scorito host (2026-10-13:
    # football.scorito.com) must not stop the others (prices, points, deadlines).
    blocked: dict[str, datetime] = field(default_factory=dict)
    last_run: datetime | None = None
    last_upload: datetime | None = None
    last_error: str | None = None

    # --- reading -------------------------------------------------------------------

    def last_fetch(self, key: str) -> datetime | None:
        return utc(self.fetched.get(key))

    def blocked_hosts(self, now: datetime) -> dict[str, datetime]:
        return {h: until for h, until in self.blocked.items() if now < until}

    def kickoff(self, match_id: int) -> tuple[datetime | None, bool]:
        return self.kickoffs.get(match_id, (None, False))

    # --- learning from what was fetched ----------------------------------------------

    def learn(self, fetched: Fetched) -> None:
        """Keep the parts of a payload the planner needs."""
        if fetched.adapter == scorito.MARKET_STRUCTURE:
            self.rounds = scorito.rounds(fetched.body)
        elif fetched.adapter == scorito.ROUND_MATCHES:
            self.round_matches[int(fetched.params["market_round_id"])] = scorito.match_ids(
                fetched.body
            )
        elif fetched.adapter == scorito.MATCHES:
            self.kickoffs.update(scorito.kickoffs(fetched.body))
        elif fetched.adapter == scorito.MATCH_OVERVIEW and scorito.has_lineups(fetched.body):
            self.lineups.add(int(fetched.params["match_id"]))

    # --- persistence -----------------------------------------------------------------

    def to_json(self) -> dict[str, Any]:
        return {
            "version": 1,
            "fetched": self.fetched,
            "rounds": [
                {
                    "id": r.id,
                    "number": r.number,
                    "deadline": _iso(r.deadline),
                    "starts_at": _iso(r.starts_at),
                    "definitive_at": _iso(r.definitive_at),
                }
                for r in self.rounds
            ],
            "round_matches": {str(k): v for k, v in self.round_matches.items()},
            "kickoffs": {str(k): [_iso(t), done] for k, (t, done) in self.kickoffs.items()},
            "lineups": sorted(self.lineups),
            "blocked": {h: _iso(until) for h, until in self.blocked.items()},
            "last_run": _iso(self.last_run),
            "last_upload": _iso(self.last_upload),
            "last_error": self.last_error,
        }

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(self.to_json(), f, indent=1)
        os.replace(tmp, self.path)

    @classmethod
    def load(cls, path: Path) -> State:
        if not path.exists():
            return cls(path)
        data = json.loads(path.read_text())
        return cls(
            path=path,
            fetched=data.get("fetched", {}),
            rounds=[
                RoundInfo(
                    r["id"],
                    r["number"],
                    utc(r["deadline"]),
                    utc(r["starts_at"]),
                    utc(r["definitive_at"]),
                )
                for r in data.get("rounds", [])
            ],
            round_matches={int(k): v for k, v in data.get("round_matches", {}).items()},
            kickoffs={
                int(k): (utc(t), bool(done)) for k, (t, done) in data.get("kickoffs", {}).items()
            },
            lineups={int(x) for x in data.get("lineups", [])},
            blocked=_blocked(data),
            last_run=utc(data.get("last_run")),
            last_upload=utc(data.get("last_upload")),
            last_error=data.get("last_error"),
        )


def _blocked(data: dict[str, Any]) -> dict[str, datetime]:
    out = {h: utc(t) for h, t in (data.get("blocked") or {}).items() if t}
    # Before 2026-10-16 one `blocked_until` stopped everything; it belongs to the host
    # the last error names ("... challenge from football.scorito.com").
    legacy = utc(data.get("blocked_until"))
    host = re.search(r"from (\S+)$", data.get("last_error") or "")
    if legacy and host and host.group(1) not in out:
        out[host.group(1)] = legacy
    return out
