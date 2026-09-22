"""Throwaway slice-1 export: legacy Laravel SQLite -> CSV fixtures for the engine spike.

Reads `topcoach.sqlite` read-only and writes point-in-time snapshots of the run-365
market. Market membership and prices come from `player_price_history` rows active
at the snapshot moment, never from today's `players.price`, because players leave
the market (Ueda, 2026-09-01) and prices move.

    uv run python scripts/export_run365.py [--db PATH] [--out DIR]
"""

from __future__ import annotations

import argparse
import csv
import json
import sqlite3
from pathlib import Path

DEFAULT_DB = Path.home() / "KeyUp/pday-demo/database/topcoach.sqlite"
DEFAULT_OUT = Path(__file__).resolve().parents[1] / "engine/tests/fixtures/run365"

RUN_ID = 365
MARKET_ID = 2  # Scorito market 312, season 2026-27
SNAPSHOTS = {
    # The old optimizer's Base sample run (draft_sample_runs.id = 1) started here.
    "0831": "2026-08-31 12:21:58",
    # The first-half lock deadline (round 5).
    "0904": "2026-09-04 18:00:00",
}
OLD_SAMPLE_RUNS = (1, 2, 3)


def connect(db: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def write_csv(path: Path, header: list[str], rows: list[tuple]) -> None:
    with path.open("w", newline="") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)


def horizon(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    params = json.loads(
        conn.execute("select params from projection_runs where id = ?", (RUN_ID,)).fetchone()[0]
    )
    ids = params["market_round_ids"]
    marks = ",".join("?" * len(ids))
    return conn.execute(
        f"""select id, "order" as round, captain_factor, is_super_captain, deadline_at
            from market_rounds where id in ({marks}) order by "order" """,
        ids,
    ).fetchall()


def snapshot_players(conn: sqlite3.Connection, at: str) -> list[tuple]:
    """Players in run 365 whose market row is active at `at`, with that row's price."""
    return [
        tuple(r)
        for r in conn.execute(
            """
            select p.id, p.name, p.position, p.club_id, c.short_name, h.price
            from players p
            join clubs c on c.id = p.club_id
            join player_price_history h on h.player_id = p.id and h.market_id = ?
            where p.id in (
                select distinct player_id from player_projections where projection_run_id = ?
            )
              and h.start_at <= ? and (h.end_at is null or h.end_at > ?)
            order by p.id
            """,
            (MARKET_ID, RUN_ID, at, at),
        )
    ]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    conn = connect(args.db)

    rounds = horizon(conn)
    round_of = {r["id"]: r["round"] for r in rounds}
    write_csv(
        args.out / "rounds.csv",
        ["round", "market_round_id", "captain_factor", "deadline_at"],
        [(r["round"], r["id"], r["captain_factor"], r["deadline_at"]) for r in rounds],
    )

    counts: dict[str, int] = {}
    for tag, at in SNAPSHOTS.items():
        rows = snapshot_players(conn, at)
        dupes = len(rows) - len({r[0] for r in rows})
        if dupes:
            raise SystemExit(f"snapshot {tag}: {dupes} players have two active price rows")
        write_csv(
            args.out / f"players_{tag}.csv",
            ["player_id", "name", "position", "club_id", "club", "price"],
            rows,
        )
        counts[f"players_{tag}"] = len(rows)

    # Raw projected points, exactly as stored (quantization happens at the engine boundary).
    xp_rows = [
        (r["player_id"], round_of[r["market_round_id"]], r["round_xp"])
        for r in conn.execute(
            """select player_id, market_round_id, cast(round_xp as text) as round_xp
               from player_projections where projection_run_id = ?
               order by player_id, market_round_id""",
            (RUN_ID,),
        )
    ]
    write_csv(args.out / "xp.csv", ["player_id", "round", "xp"], xp_rows)
    counts["xp_rows"] = len(xp_rows)

    runs = conn.execute(
        f"""select id, mode, locked_player_ids, forbidden_player_ids, restarts_total,
                   best_score, created_at
            from draft_sample_runs where id in ({",".join("?" * len(OLD_SAMPLE_RUNS))})
            order by id""",
        OLD_SAMPLE_RUNS,
    ).fetchall()
    write_csv(
        args.out / "old_sample_runs.csv",
        ["sample_run_id", "mode", "locked", "excluded", "restarts", "best_score", "created_at"],
        [
            (
                r["id"],
                r["mode"],
                " ".join(map(str, json.loads(r["locked_player_ids"]))),
                " ".join(map(str, json.loads(r["forbidden_player_ids"]))),
                r["restarts_total"],
                r["best_score"],
                r["created_at"],
            )
            for r in runs
        ],
    )
    run_marks = ",".join("?" * len(OLD_SAMPLE_RUNS))
    squads = conn.execute(
        f"""select draft_sample_run_id, id, score, budget_used, players
            from draft_sample_squads where draft_sample_run_id in ({run_marks})
            order by draft_sample_run_id, score desc, id""",
        OLD_SAMPLE_RUNS,
    ).fetchall()
    write_csv(
        args.out / "old_squads.csv",
        ["sample_run_id", "squad_id", "old_score", "budget_used", "player_ids"],
        [
            (
                s["draft_sample_run_id"],
                s["id"],
                s["score"],
                s["budget_used"],
                " ".join(map(str, sorted(json.loads(s["players"])))),
            )
            for s in squads
        ],
    )
    counts["old_squads"] = len(squads)

    # Official Scorito points per player per played round (sum covers double fixtures).
    # A running check: every horizon round with official points so far is included.
    played = {
        row[0]
        for row in conn.execute(
            f"""select distinct mrf.market_round_id from market_round_fixtures mrf
                join player_appearances pa on pa.fixture_id = mrf.fixture_id
                where pa.scorito_points_total is not null
                  and mrf.market_round_id in ({",".join("?" * len(rounds))})""",
            [r["id"] for r in rounds],
        )
    }
    actual_ids = [r["id"] for r in rounds if r["id"] in played]
    actual_rounds = [round_of[i] for i in actual_ids]
    actual = conn.execute(
        f"""select pa.player_id, mrf.market_round_id, sum(pa.scorito_points_total) as points
            from player_appearances pa
            join market_round_fixtures mrf on mrf.fixture_id = pa.fixture_id
            where mrf.market_round_id in ({",".join("?" * len(actual_ids))})
              and pa.scorito_points_total is not null
            group by pa.player_id, mrf.market_round_id
            order by pa.player_id, mrf.market_round_id""",
        actual_ids,
    ).fetchall()
    write_csv(
        args.out / "actual_points.csv",
        ["player_id", "round", "points"],
        [(a["player_id"], round_of[a["market_round_id"]], a["points"]) for a in actual],
    )
    counts["actual_rows"] = len(actual)

    meta = {
        "source": str(args.db),
        "projection_run_id": RUN_ID,
        "market_id": MARKET_ID,
        "horizon_rounds": [r["round"] for r in rounds],
        "snapshots": SNAPSHOTS,
        "actual_rounds": actual_rounds,
        "counts": counts,
        "notes": [
            "Prices and market membership: player_price_history row active at the snapshot.",
            "club_id is the player's current club; no club history exists in the source.",
            "xp is projection run 365's raw round_xp (pre availability scaling).",
            "actual points: player_appearances.scorito_points_total (official Scorito points).",
        ],
    }
    (args.out / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(json.dumps(counts))


if __name__ == "__main__":
    main()
