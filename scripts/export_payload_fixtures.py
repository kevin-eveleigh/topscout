"""Export real raw payloads from the legacy Laravel SQLite as parser test fixtures.

Read-only on the source. Writes gzipped bodies plus `manifest.json` (adapter, endpoint,
params, fetch time, legacy id) to topscout/tests/fixtures/payloads/. The odds API key
is stripped from endpoints. Re-run only to refresh the fixtures:

    uv run python scripts/export_payload_fixtures.py [--sqlite PATH]
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "topscout/tests/fixtures/payloads"
DEFAULT = Path.home() / "KeyUp/pday-demo/database/topcoach.sqlite"
SEASON = {"market_id": 312, "event_id": 806}
ROUND7 = 7346
ROUND7_MATCHES = [64445, 64484, 64492, 64510, 64558, 64627, 64646, 64717, 64724]

# name -> (adapter, legacy payload id or endpoint LIKE pattern, extra params)
PICKS: list[tuple[str, str, int | str, dict]] = [
    ("market_structure", "scorito.market_structure", 2634, {}),
    ("game_phases", "scorito.game_phases", 2520, {}),
    ("round_enriched_7346", "scorito.round_enriched", 2638, {"market_round_id": ROUND7}),
    ("round_enriched_7350", "scorito.round_enriched", 1436, {"market_round_id": 7350}),
    ("round_matches_7346", "scorito.round_matches", 2639, {"market_round_id": ROUND7}),
    ("teams", "scorito.teams", 1382, {}),
    ("team_players", "scorito.team_players", 1383, {}),
    ("prices_0831", "scorito.prices", 2512, {}),
    ("prices_0903", "scorito.prices", 2589, {}),
    ("matches_7346", "scorito.matches", 2640,
     {"market_round_id": ROUND7, "match_ids": ROUND7_MATCHES}),
    ("points_7346", "scorito.points", 2693, {"market_round_id": ROUND7}),
    ("availability_7343", "scorito.availability", 2441, {"market_round_id": 7343}),
    ("blessures", "blessuresenschorsingen", 2728, {}),
    ("odds_events", "odds.events", 2695,
     {"sport": "soccer_netherlands_eredivisie", "dateFormat": "iso"}),
]  # fmt: skip


def row(conn: sqlite3.Connection, key: int | str) -> sqlite3.Row:
    if isinstance(key, int):
        return conn.execute("select * from scraped_payloads where id = ?", (key,)).fetchone()
    return conn.execute(
        "select * from scraped_payloads where endpoint like ? and body is not null "
        "order by fetched_at desc limit 1",
        (key,),
    ).fetchone()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sqlite", type=Path, default=DEFAULT)
    args = parser.parse_args()
    conn = sqlite3.connect(f"file:{args.sqlite}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    picks = list(PICKS) + [
        (f"match_overview_{mid}", "scorito.match_overview", f"%matchoverview/{mid}",
         {"market_round_id": ROUND7, "match_id": mid})
        for mid in ROUND7_MATCHES
    ]  # fmt: skip
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for name, adapter, key, extra in picks:
        r = row(conn, key)
        if r is None or r["body"] is None:
            raise SystemExit(f"{name}: no payload for {key}")
        endpoint = re.sub(r"[?&]apiKey=[^&]*", "", r["endpoint"])
        if adapter.startswith("odds."):
            endpoint = "https://api.the-odds-api.com/v4" + endpoint + "?dateFormat=iso"
        body = r["body"].encode() if isinstance(r["body"], str) else r["body"]
        (OUT / f"{name}.gz").write_bytes(gzip.compress(body, mtime=0))
        manifest[name] = {
            "adapter": adapter,
            "endpoint": endpoint,
            "params": {**({} if adapter.startswith(("odds.", "blessures")) else SEASON), **extra},
            "fetched_at": r["fetched_at"].replace(" ", "T") + "+00:00",
            "content_type": (
                "text/html" if adapter == "blessuresenschorsingen" else "application/json"
            ),
            "legacy_payload_id": r["id"],
        }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1) + "\n")
    print(f"wrote {len(manifest)} payloads to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
