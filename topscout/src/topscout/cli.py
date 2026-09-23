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
