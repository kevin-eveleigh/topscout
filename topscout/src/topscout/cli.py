"""The `topscout` command: one entrypoint per process role (design D2)."""

from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path


def _migrate(args: argparse.Namespace) -> None:
    from topscout.core.migrate import upgrade

    upgrade(revision=args.revision)


def _legacy_import(args: argparse.Namespace) -> None:
    from topscout.core.db import session_scope
    from topscout.legacy import importer

    with session_scope() as session:
        report = importer.run(Path(args.sqlite), session, replace=args.replace)
    print(json.dumps(report.as_dict(), indent=1))


def _leakage_audit(args: argparse.Namespace) -> None:
    from topscout.core.db import session_scope
    from topscout.legacy import audit

    with session_scope() as session:
        result = audit.run(session)
    text = "\n".join(result.lines) + "\n"
    if args.out:
        Path(args.out).write_text(text)
        print(f"wrote {args.out}")
    else:
        print(text)


def _token(args: argparse.Namespace) -> None:
    from sqlalchemy import select

    from topscout.core import tokens
    from topscout.core.db import session_scope
    from topscout.core.models import IngestToken

    with session_scope() as session:
        if args.action == "create":
            value = tokens.create(session, args.name, args.sources)
            print(f"created ingest token {args.name!r} for {', '.join(args.sources)}.")
            print("It is shown once; put it straight into the agent's keychain entry:\n")
            print(value)
        elif args.action == "revoke":
            if not tokens.revoke(session, args.name):
                raise SystemExit(f"no active token named {args.name!r}")
            print(f"revoked {args.name!r}")
        else:
            for t in session.scalars(select(IngestToken).order_by(IngestToken.created_at)):
                state = f"revoked {t.revoked_at:%Y-%m-%d}" if t.revoked_at else "active"
                used = f"{t.last_used_at:%Y-%m-%d %H:%M}" if t.last_used_at else "never"
                print(f"{t.name:<16} {','.join(t.sources):<24} last used {used:<16} {state}")


def _since(value: str | None):
    """An ISO date/time, or rN: since round N's window opened (round N-1's deadline)."""
    from datetime import UTC, datetime

    from sqlalchemy import select

    from topscout.core.db import session_scope
    from topscout.core.models import Round, Season

    if not value:
        return None
    if value.lower().startswith("r") and value[1:].isdigit():
        number = int(value[1:])
        if number <= 1:
            return None
        with session_scope() as session:
            season = session.scalars(select(Season).order_by(Season.year_start.desc())).first()
            deadline = session.scalar(
                select(Round.deadline_at).where(
                    Round.season_id == season.id, Round.number == number - 1
                )
            )
        if deadline is None:
            raise SystemExit(f"no deadline for round {number - 1}")
        return deadline
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _reparse(args: argparse.Namespace) -> None:
    from topscout.core.db import session_scope
    from topscout.ingest import service

    since = _since(args.since)
    with session_scope() as session:
        try:
            report = service.reparse(session, args.source, since)
        except ValueError as exc:
            raise SystemExit(str(exc)) from exc
    print(json.dumps(report, indent=1))


def _parity(args: argparse.Namespace) -> None:
    from topscout.core.db import session_scope
    from topscout.ingest import parity

    with session_scope() as session:
        for c in parity.run(session, args.season):
            print(f"{'ok  ' if c.ok else 'DIFF'} {c.summary}")


def _fetch(args: argparse.Namespace) -> None:
    from topscout.ingest.sources import web
    from topscout.settings import settings
    from topscout.worker.tasks import fetch_and_parse

    key = settings().odds_api_key
    requests = {
        "blessuresenschorsingen": (web.blessures, False),
        "fcupdate": (web.fcupdate, False),
        "odds.events": (lambda: web.odds_events(key), True),
        "sportsgambler.list": (web.sportsgambler_list, False),
    }
    if args.source == "odds.events" and not key:
        raise SystemExit("set TOPSCOUT_ODDS_API_KEY first")
    make, expect_json = requests[args.source]
    print(json.dumps(fetch_and_parse(make(), expect_json=expect_json), indent=1, default=str))


def _freshness(args: argparse.Namespace) -> None:
    from topscout.core.db import session_scope
    from topscout.ingest import freshness

    with session_scope() as session:
        rows = freshness.check(session) if args.alert else freshness.freshness(session)
        for f in rows:
            seen = f"{f.last_seen:%Y-%m-%d %H:%M} UTC" if f.last_seen else "never"
            print(f"{'STALE' if f.stale else 'ok   '} {f.label:<28} {seen}")


def _alerts(args: argparse.Namespace) -> None:
    from topscout.core import alerts
    from topscout.core.db import session_scope

    with session_scope() as session:
        if args.action == "ack":
            if args.id is None or not alerts.acknowledge(session, args.id):
                raise SystemExit(f"no open alert #{args.id}")
            print(f"acknowledged #{args.id}")
            return
        for a in alerts.open_alerts(session):
            ack = f"ack {a.acknowledged_at:%Y-%m-%d}" if a.acknowledged_at else "NEW"
            print(f"#{a.id:<4} {ack:<14} [{a.severity}] {a.kind}: {a.summary}")


def _agent(args: argparse.Namespace) -> None:
    from datetime import UTC, datetime

    import httpx

    from topscout.agent import keychain, launchd
    from topscout.agent.runner import Config, run_once
    from topscout.agent.schedule import plan
    from topscout.ingest.sources.scorito import Season

    config = Config(
        server=args.server,
        season=Season(args.market_id, args.event_id),
        max_requests=getattr(args, "max", None) or 40,
    )
    if args.action == "run":
        summary = run_once(config)
        print(json.dumps(summary.__dict__, default=str))
        if summary.stopped:
            raise SystemExit(1)
    elif args.action == "plan":
        state = config.state()
        for due in plan(state, config.season, datetime.now(UTC)):
            print(f"{due.why:<24} {due.request.endpoint}")
    elif args.action == "status":
        print(json.dumps({**config.state().to_json(), "fetched": len(config.state().fetched)},
                         indent=1, default=str))  # fmt: skip
    elif args.action == "set-token":
        print(f"Paste the ingest token for {config.account} (twice). It goes to the keychain.")
        if not keychain.set_interactive(config.account):
            raise SystemExit("keychain update failed")
    elif args.action == "check":
        token = keychain.get(config.account)
        if not token:
            raise SystemExit(f"no token in the keychain for {config.account}")
        res = httpx.get(f"{config.server.rstrip('/')}/ingest/whoami",
                        headers={"Authorization": f"Bearer {token}"}, timeout=15)  # fmt: skip
        print(res.status_code, res.text)
    elif args.action == "install":
        path = launchd.install(config.server, args.interval)
        print(f"installed {path}; logs: {launchd.log_path()}")
    elif args.action == "uninstall":
        launchd.uninstall()
        print("uninstalled")


def _api(args: argparse.Namespace) -> None:
    import uvicorn

    uvicorn.run("topscout.api.app:app", host=args.host, port=args.port, proxy_headers=True)


def _worker(args: argparse.Namespace) -> None:
    from topscout.worker.app import run_worker

    run_worker(queues=args.queue or None)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="topscout")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("migrate", help="apply database migrations")
    p.add_argument("--revision", default="head")
    p.set_defaults(func=_migrate)

    p = sub.add_parser("legacy-import", help="one-time import of the legacy Laravel SQLite")
    p.add_argument(
        "--sqlite", default=str(Path.home() / "KeyUp/pday-demo/database/topcoach.sqlite")
    )
    p.add_argument("--replace", action="store_true", help="delete a previous legacy import first")
    p.set_defaults(func=_legacy_import)

    p = sub.add_parser("leakage-audit", help="point-in-time audit of the imported history")
    p.add_argument("--out", help="write the Markdown report here")
    p.set_defaults(func=_leakage_audit)

    p = sub.add_parser("token", help="create, list or revoke ingest tokens (D7)")
    tsub = p.add_subparsers(dest="action", required=True)
    t = tsub.add_parser("create", help="create a token; it is printed once")
    t.add_argument("--name", required=True)
    t.add_argument("--sources", nargs="+", default=["scorito."], help="adapter keys or prefixes")
    t = tsub.add_parser("revoke")
    t.add_argument("name")
    tsub.add_parser("list")
    p.set_defaults(func=_token)

    p = sub.add_parser("reparse", help="re-parse stored payloads with the current parsers (D4)")
    p.add_argument("--source", required=True, help="an adapter key, or a prefix like scorito")
    p.add_argument("--since", help="ISO date/time, or rN (since round N's window opened)")
    p.set_defaults(func=_reparse)

    p = sub.add_parser("parity", help="check the ruleset against Scorito's game data (D8)")
    p.add_argument("--season", help="season slug; default the latest")
    p.set_defaults(func=_parity)

    p = sub.add_parser("fetch", help="fetch a server-reachable source now, store and parse it")
    p.add_argument(
        "source",
        choices=["blessuresenschorsingen", "fcupdate", "odds.events", "sportsgambler.list"],
    )
    p.set_defaults(func=_fetch)

    p = sub.add_parser("freshness", help="when each source last reported")
    p.add_argument("--alert", action="store_true", help="also open/resolve stale alerts")
    p.set_defaults(func=_freshness)

    p = sub.add_parser("alerts", help="list open owner alerts, or acknowledge one")
    p.add_argument("action", choices=["list", "ack"])
    p.add_argument("id", type=int, nargs="?")
    p.set_defaults(func=_alerts)

    p = sub.add_parser("agent", help="the residential fetch agent (Scorito -> /ingest)")
    p.add_argument(
        "action", choices=["run", "plan", "status", "set-token", "check", "install", "uninstall"]
    )
    p.add_argument(
        "--server", default=os.environ.get("TOPSCOUT_AGENT_SERVER", "https://topscout.keyup.nl")
    )
    p.add_argument(
        "--market-id", type=int, default=int(os.environ.get("TOPSCOUT_AGENT_MARKET_ID", 312))
    )
    p.add_argument(
        "--event-id", type=int, default=int(os.environ.get("TOPSCOUT_AGENT_EVENT_ID", 806))
    )
    p.add_argument("--max", type=int, help="request cap for this run (default 40)")
    p.add_argument("--interval", type=int, default=300, help="launchd interval in seconds")
    p.set_defaults(func=_agent)

    p = sub.add_parser("api", help="run the HTTP API")
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(func=_api)

    p = sub.add_parser("worker", help="run a queue worker")
    p.add_argument("--queue", action="append", help="queue to serve (repeatable); default all")
    p.set_defaults(func=_worker)

    args = parser.parse_args(argv)
    logging.basicConfig(
        level=os.environ.get("TOPSCOUT_LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # httpx logs every request URL at INFO; the healthchecks.io ping URL is a secret.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    args.func(args)


if __name__ == "__main__":
    main()
