"""The `topscout` command: one entrypoint per process role (design D2)."""

from __future__ import annotations

import argparse
import json
import logging
import os
from datetime import UTC, datetime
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


def _audit(args: argparse.Namespace) -> None:
    from topscout.core.db import session_scope
    from topscout.ingest import audit

    since = _since(args.since) or datetime(2000, 1, 1, tzinfo=UTC)
    with session_scope() as session:
        text = audit.render(audit.run(session, since, datetime.now(UTC)))
    if args.out:
        Path(args.out).write_text(text)
        print(f"wrote {args.out}")
    else:
        print(text, end="")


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


def _rematch_lineups(args: argparse.Namespace) -> None:
    """Stored lineup names nobody was matched to, matched again (2026-11-16)."""
    from topscout.core.db import session_scope
    from topscout.ingest.parsers.lineups import rematch

    with session_scope() as session:
        found = rematch(session, write=args.yes)
        for r in found:
            print(f"{r.club:<4} {r.name:<28} -> {r.player} (#{r.player_id}), {r.rows} rows")
        rows = sum(r.rows for r in found)
        if args.yes:
            print(f"filled {rows} rows for {len(found)} names")
        else:
            session.rollback()
            print(f"would fill {rows} rows for {len(found)} names; --yes to write")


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
    if args.source == "fotmob":
        return _fetch_fotmob(args.max)
    make, expect_json = requests[args.source]
    print(json.dumps(fetch_and_parse(make(), expect_json=expect_json), indent=1, default=str))


def _fetch_fotmob(limit: int) -> None:
    """What the worker would fetch from FotMob, run until nothing is due (or `limit`
    payloads): the season lists, then every finished match, about 1.5 s apart."""
    import time
    from datetime import UTC, datetime

    from topscout.core.db import session_scope
    from topscout.ingest.sources.base import FetchError
    from topscout.worker.tasks import fetch_and_parse, fotmob_due

    counts: dict[str, int] = {}
    failed: set[str] = set()  # still due after a failure: asked once per run
    done = 0
    while done < limit:
        with session_scope() as session:
            due = [r for r in fotmob_due(session, datetime.now(UTC)) if r.key not in failed]
        if not due:
            break
        for request in due[: limit - done]:
            try:
                report = (fetch_and_parse(request)["report"] or {}).get("counts", {})
            except FetchError as exc:
                print(f"{request.endpoint}: {exc}", flush=True)
                failed.add(request.key)
                report = {"failed": 1}
            for k, v in report.items():
                counts[k] = counts.get(k, 0) + v
            done += 1
            time.sleep(1.5)
        print(f"{done} fetched {counts}", flush=True)
    print(json.dumps({"fetched": done, **counts}))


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


def _legacy_run(session, legacy_id: int):
    from sqlalchemy import select

    from topscout.core.models import BacktestRun

    run = session.scalars(select(BacktestRun).where(BacktestRun.legacy_id == legacy_id)).first()
    if run is None:
        raise SystemExit(f"no imported legacy backtest run {legacy_id}")
    return run


def _params(pairs: list[str] | None) -> dict:
    """--param name=value overrides of the model's parameters (numbers where they parse)."""
    out = {}
    for pair in pairs or []:
        name, _, value = pair.partition("=")
        if value.lower() in ("true", "false"):
            out[name] = value.lower() == "true"
            continue
        try:
            out[name] = int(value) if value.lstrip("-").isdigit() else float(value)
        except ValueError:
            out[name] = value
    return out


def _backtest(args: argparse.Namespace) -> None:
    from sqlalchemy import select

    from topscout.core.db import session_scope
    from topscout.core.models import Season
    from topscout.projections import backtest, model

    with session_scope() as session:
        if args.action == "reproduce":
            ids = args.legacy_run or list(range(1, 13))
            for legacy_id in ids:
                r = backtest.reproduce(session, _legacy_run(session, legacy_id))
                mine, rec, d = r["recomputed"], r["recorded"], r["delta"]
                print(
                    f"legacy run {legacy_id:>2}: {r['folds']} folds  n {mine['sample_size']}/"
                    f"{rec['sample_size']}  MAE {mine['mae']:.6f} vs {rec['mae']:.6f} "
                    f"(d {d['mae']:+.6f})  Spearman {mine['spearman']:.6f} vs "
                    f"{rec['spearman']:.6f} (d {d['spearman']:+.6f})"
                )
            return
        legacy = _legacy_run(session, args.legacy_run[0] if args.legacy_run else 12)
        if args.action == "rescore":
            run = backtest.rescore_legacy(session, legacy)
            print(json.dumps({"backtest_run": run.id, **run.metrics}, indent=1, default=str))
            return
        overrides = _params(args.param)
        if args.action.startswith("xg-"):
            from topscout.projections import xg

            if args.action == "xg-coverage":
                for row in xg.coverage(session):
                    print(json.dumps(row))
                return
            season = session.scalars(select(Season).where(Season.slug == args.season)).one()
            numbers = None if args.all_rounds else range(args.rounds[0], args.rounds[1] + 1)
            base = model.Params(**overrides)
            check = xg.ratings_check if args.action == "xg-ratings" else xg.attack_check
            for value, row in check(session, season, numbers, base=base).items():
                print(json.dumps({"season": season.slug, "weight": value, **row}))
            session.rollback()
            return
        if args.action == "calibrate":
            from importlib import resources

            from topscout.projections import situations

            season = session.scalars(select(Season).where(Season.slug == args.season)).one()
            fit = situations.fit(session, season, range(args.rounds[0], args.rounds[1] + 1))
            name = f"situations-{args.season}.json"
            path = Path(str(resources.files("topscout.projections") / "calibration" / name))
            path.write_text(json.dumps(fit, indent=1, sort_keys=True) + "\n")
            print(f"wrote {path}")
            print(json.dumps({"start": {k: fit["start"][k] for k in ("intercept", "logit", "n")},
                              "odds_factors": situations.odds_factors(fit)}, indent=1))  # fmt: skip
            session.rollback()
            return
        if args.action == "live":
            from topscout.projections import devmetrics

            season = session.scalars(select(Season).order_by(Season.year_start.desc())).first()
            keys = ("start_log_loss", "top60_mean", "role_log_loss", "player_rounds", "left_out")
            for r in devmetrics.score_live(session, season.id):
                live_m, shadow_m = r["live"], r["shadow"]
                print(json.dumps({"round": r["round"], "runs": [r["live_run"], r["shadow_run"]],
                                  "live": {k: live_m[k] for k in keys},
                                  "shadow": {k: shadow_m[k] for k in keys}}))  # fmt: skip
            session.rollback()
            return
        if args.action == "dev":
            from topscout.projections import devmetrics

            season = session.get(Season, legacy.season_id)
            folds = backtest.folds_of(session, legacy)
            for variant in args.variant or ["fixture"]:
                v1 = devmetrics.score(session, season, folds, model.Params(variant=variant))
                out = {"variant": variant, "v1": v1}
                if overrides:
                    params = model.Params(variant=variant, **overrides)
                    out |= {
                        "candidate": overrides,
                        "result": devmetrics.score(session, season, folds, params),
                    }
                print(json.dumps(out, indent=1))
            session.rollback()
            return
        # Re-scored on today's data every time: a stored score may predate a data change.
        baseline = backtest.rescore_legacy(session, legacy)
        for variant in args.variant or ["fixture"]:
            params = model.Params(variant=variant, **overrides)
            run = backtest.gate(session, legacy, params, baseline=baseline)
            baseline = session.get(type(run), run.params["baseline_backtest_run_id"])
            g = run.metrics["gate"]
            verdict = "PASSED" if run.passed else "MISSED"
            print(
                f"{variant:<8} {verdict}: v3 {g['v3']:.0f} vs Laravel run {legacy.legacy_id} "
                f"{g['baseline']:.0f} ({g['difference']:+.0f}, {g['difference_pct']:+.2f}%), "
                f"folds won {g['folds_won']}/lost {g['folds_lost']}, bootstrap 90% "
                f"[{g['bootstrap']['p05']:+.0f}, {g['bootstrap']['p95']:+.0f}]  "
                f"D46 {run.metrics['d46']}  backtest_run {run.id}"
            )


def _projections(args: argparse.Namespace) -> None:
    from datetime import UTC, datetime

    from topscout.core.db import session_scope
    from topscout.projections import live

    at = datetime.fromisoformat(args.as_of) if args.as_of else datetime.now(UTC)
    at = at if at.tzinfo else at.replace(tzinfo=UTC)
    with session_scope() as session:
        run = live.refresh(session, at, force=args.force)
        if run is None:
            print("inputs unchanged since the latest run: nothing built (use --force)")
        else:
            print(json.dumps({"projection_run": run.id, **run.params["inputs"],
                              "rounds": run.params["target_rounds"]}, indent=1))  # fmt: skip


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


def _squad_ids(session, args) -> list[int]:
    """TopScout player ids from a legacy Laravel squad or a file of 18 names."""
    import sqlite3

    from sqlalchemy import func, select

    from topscout.core.models import Player

    if args.legacy_squad:
        src = sqlite3.connect(f"file:{args.legacy_sqlite}?mode=ro", uri=True)
        legacy = [r[0] for r in src.execute(
            "SELECT player_id FROM squad_players WHERE squad_id = ?", (args.legacy_squad,)
        )]  # fmt: skip
        ids = list(session.scalars(select(Player.id).where(Player.legacy_id.in_(legacy))))
        if len(ids) != len(legacy):
            raise SystemExit(f"only {len(ids)} of {len(legacy)} legacy players are known here")
        return ids
    import sys

    text = sys.stdin.read() if args.squad == "-" else Path(args.squad).read_text()
    names = [n.strip() for n in text.splitlines() if n.strip()]
    ids, missing = [], []
    for name in names:
        found = session.scalars(
            select(Player.id).where(func.lower(Player.name) == name.lower())
        ).all()
        (ids.append(found[0]) if len(found) == 1 else missing.append(name))
    if missing:
        raise SystemExit(f"no unique player named: {', '.join(missing)}")
    return ids


def _lineup(args: argparse.Namespace) -> None:
    """The engine's lineup for a squad from the latest projection run (owner's dry run;
    nothing is stored)."""
    from engine.lineup import lineup
    from engine.ruleset import load_ruleset
    from topscout.core.db import session_scope
    from topscout.core.models import Player, PlayerRoundProjection, Round, Season
    from topscout.projections import live
    from topscout.projections.explanation import Explanation
    from topscout.projections.pool import engine_pool

    with session_scope() as session:
        run = live.latest(session)
        if run is None:
            raise SystemExit("no projection run yet: topscout projections")
        rnd = args.round or run.params["target_rounds"][0]
        squad = _squad_ids(session, args)
        pool = engine_pool(session, run, [rnd])
        rules = load_ruleset(session.get(Season, run.season_id).slug)
        missing = [p for p in squad if p not in pool]
        if missing:
            names = [session.get(Player, p).name for p in missing]
            print(f"not on the market at the run's cutoff (count 0): {', '.join(names)}")
        picked, info = lineup(pool, rules, [p for p in squad if p in pool], rnd)
        if picked is None:
            raise SystemExit(f"no legal lineup ({info.status})")
        round_id = session.query(Round.id).filter_by(season_id=run.season_id, number=rnd).scalar()
        rows = {
            r.player_id: r
            for r in session.query(PlayerRoundProjection).filter_by(
                projection_run_id=run.id, round_id=round_id
            )
        }

        def line(pid: int, role: str) -> str:
            r = rows.get(pid)
            p = session.get(Player, pid)
            pos = pool.player(pid).position if pid in pool else "?"
            if r is None:
                return f"  {role:<8} {pos:<3} {p.name:<26} (no projection)"
            explanation = Explanation.of(r.components)
            notes = [n.text for n in explanation.notes]
            extra = ", ".join(x for x in [explanation.availability, *notes] if x)
            return (f"  {role:<8} {pos:<3} {p.name:<26} xp {float(r.xp):6.1f}  "
                    f"p_start {float(r.p_start or 0):.2f}  {extra}")  # fmt: skip

        variant, factor = run.params.get("variant"), rules.captain_factor_for(rnd)
        print(f"round {rnd} from projection run #{run.id} (as of {run.as_of:%Y-%m-%d %H:%M} UTC, "
              f"{variant}); captain x{factor}")  # fmt: skip
        for pid in sorted(picked.starters, key=lambda x: -float(rows[x].xp) if x in rows else 0):
            print(line(pid, "CAPTAIN" if pid == picked.captain else "start"))
        for pid in picked.bench:
            print(line(pid, "bench"))
        for pid in picked.tribune:
            print(line(pid, "tribune"))
        print(f"expected {picked.units / (100 * rules.scale):.1f} points")


def _user(args: argparse.Namespace) -> None:
    """Users are invited through a league or from the admin page; the owner is created
    here, once."""
    from sqlalchemy import select

    from topscout.core import auth
    from topscout.core.db import session_scope
    from topscout.core.models import AppUser

    with session_scope() as session:
        if args.action == "create":
            user = auth.create_user(session, args.email, owner=args.owner, name=args.name)
            print(f"user #{user.id} {user.email}{' (owner)' if user.is_owner else ''}")
        elif args.action == "list":
            for u in session.scalars(select(AppUser).order_by(AppUser.id)):
                flags = [f for f, on in (("owner", u.is_owner), ("disabled", u.disabled_at)) if on]
                last = u.last_login_at or "-"
                print(f"#{u.id:<4} {u.email:<36} last login {last} {' '.join(flags)}")
        elif args.action in ("disable", "enable"):
            user = session.scalar(select(AppUser).where(AppUser.email == args.email.lower()))
            if user is None:
                raise SystemExit(f"no user {args.email}")
            try:
                (auth.disable_user if args.action == "disable" else auth.enable_user)(session, user)
            except auth.Refused as exc:
                raise SystemExit(str(exc)) from exc
            print(f"{args.action}d {user.email}")


def _league(args: argparse.Namespace) -> None:
    """The invite groups; the admin page does the same and more (rename, members)."""
    from sqlalchemy import select

    from topscout.core import auth
    from topscout.core.db import session_scope
    from topscout.core.models import League, LeagueMember
    from topscout.settings import settings

    base = settings().public_url.rstrip("/")
    with session_scope() as session:
        try:
            if args.action == "create":
                league = auth.create_league(session, args.name, args.max)
                print(
                    f"league #{league.id} {league.name}: invite link "
                    f"{base}/join/{league.invite_code}"
                )
            elif args.action == "list":
                for lg in session.scalars(select(League).order_by(League.id)):
                    n = session.query(LeagueMember).filter_by(league_id=lg.id).count()
                    state = "closed" if lg.invites_closed_at else f"{n}/{lg.max_members}"
                    print(f"#{lg.id} {lg.name}: {base}/join/{lg.invite_code} ({state})")
            elif args.action in ("close", "open", "new-code"):
                lg = session.get(League, args.id)
                if lg is None:
                    raise SystemExit(f"no league #{args.id}")
                if args.action == "new-code":
                    auth.renew_league_code(session, lg)
                else:
                    auth.set_league_open(session, lg, args.action == "open")
                print(f"#{lg.id} {lg.name}: {base}/join/{lg.invite_code}"
                      f"{' (closed)' if lg.invites_closed_at else ''}")  # fmt: skip
        except auth.Refused as exc:
            raise SystemExit(str(exc)) from exc


def _telegram(args: argparse.Namespace) -> None:
    from topscout.notify import telegram
    from topscout.settings import settings

    if args.action == "set-webhook":
        url = settings().public_url.rstrip("/") + "/telegram/webhook"
        print(json.dumps(telegram.set_webhook(url)))


def _team(args: argparse.Namespace) -> None:
    """Seed a user's roster (source `import`), e.g. the owner's Laravel squad 27, so the
    weekly loop runs before the bookmarklet is used."""
    from sqlalchemy import select

    from topscout.coach import selection
    from topscout.core.db import session_scope
    from topscout.core.models import AppUser

    with session_scope() as session:
        user = session.scalar(select(AppUser).where(AppUser.email == args.email.lower()))
        if user is None:
            raise SystemExit(f"no user {args.email}")
        ids = _squad_ids(session, args)
        roster, created = selection.set_squad(
            session, user.id, ids, datetime.now(UTC), source="import"
        )
        print(f"roster #{roster.id} for {user.email} ({'new' if created else 'unchanged'})")


class _LocalSink:
    """Stores and parses each payload straight into this machine's database: what the
    server does with an upload, without the HTTP hop (dev backfills)."""

    def __init__(self) -> None:
        self.parsed: dict[str, int] = {}

    def flush_spool(self) -> tuple[int, int]:
        return 0, 0

    def upload(self, fetched) -> str:
        from topscout.core.db import session_scope
        from topscout.ingest import service

        with session_scope() as session:
            stored = service.store(session, fetched, "backfill")
            if stored.needs_parse:
                service.parse(session, stored.raw_payload_id)
        return "stored" if stored.created else "duplicate"


def _replay(args: argparse.Namespace) -> None:
    """Upload what a local backfill already fetched, oldest first: the server gets the
    same payloads without Scorito being asked twice (D17)."""
    from urllib.parse import urlsplit

    from sqlalchemy import select

    from topscout.agent import keychain
    from topscout.agent.state import default_dir
    from topscout.agent.upload import Uploader
    from topscout.core.db import session_scope
    from topscout.core.models import RawPayload
    from topscout.ingest.sources.base import Fetched

    account = urlsplit(args.server).netloc
    token = keychain.get(account)
    if not token:
        raise SystemExit(f"no ingest token in the keychain for {account}")
    uploader = Uploader(args.server, token, default_dir() / f"replay-{account}" / "spool")
    counts: dict[str, int] = {}
    with session_scope() as session:
        ids = session.scalars(
            select(RawPayload.id)
            .where(
                RawPayload.fetched_by == "backfill",
                RawPayload.params["market_id"].as_integer() == args.market_id,
            )
            .order_by(RawPayload.id)
        ).all()
    for i, rid in enumerate(ids, 1):
        with session_scope() as session:
            r = session.get(RawPayload, rid)
            fetched = Fetched(r.source, r.endpoint, r.params or {}, r.body, r.content_type,
                              r.fetched_at)  # fmt: skip
        status = uploader.upload(fetched)
        counts[status] = counts.get(status, 0) + 1
        if i % 100 == 0:
            print(f"{i}/{len(ids)} {counts}", flush=True)
    print(json.dumps({"payloads": len(ids), **counts}))


def _backfill(args: argparse.Namespace) -> None:
    """A finished season, fetched once from this (residential) machine."""
    from topscout.agent.runner import Config, run_once
    from topscout.agent.schedule import backfill_plan
    from topscout.agent.state import default_dir
    from topscout.ingest.sources.scorito import Season

    local = args.to == "local"
    if args.replay:
        if local:
            raise SystemExit("--replay uploads to a server: add --to server")
        return _replay(args)
    target = "local" if local else args.server.split("//")[-1]
    config = Config(
        server=args.server,
        season=Season(args.market_id, args.event_id),
        max_requests=args.max,
        state_dir=default_dir() / f"backfill-{target}-{args.market_id}",
    )
    summary = run_once(
        config,
        planner=backfill_plan,
        **({"token": "local", "uploader": _LocalSink()} if local else {}),
    )
    print(json.dumps(summary.__dict__, default=str))
    if summary.stopped:
        raise SystemExit(1)


def _openapi(args: argparse.Namespace) -> None:
    """The API's OpenAPI spec, which the web app's typed client is generated from."""
    from topscout.api.app import app

    text = json.dumps(app.openapi(), indent=1, sort_keys=True) + "\n"
    if args.out:
        Path(args.out).write_text(text)
    else:
        print(text, end="")


def _news(args: argparse.Namespace) -> None:
    """The news layer (slice 7): the golden-set eval, re-extraction and a status line."""
    from topscout.core.db import session_scope
    from topscout.ingest import news, news_llm
    from topscout.settings import settings

    s = settings()
    now = datetime.now(UTC)
    if args.action == "status":
        with session_scope() as session:
            run = news.latest_eval(session)
            print(
                f"news {'on' if s.news_enabled else 'off'} (feed: {s.news_feed}), "
                f"key {'set' if s.anthropic_api_key else 'missing'}, model {s.news_model}"
            )
            print(
                f"prompt {news_llm.PROMPT_VERSION}, labels {news.labels()[1][:12]}; eval: "
                + (
                    "none"
                    if run is None
                    else f"{'passed' if run.passed else 'failed'} {run.run_at:%Y-%m-%d %H:%M}"
                )
            )
            print(
                f"spend this month ${news.spend(session, now):.4f} of "
                f"${s.news_monthly_cap_usd:.2f}; blocked: {news.blocked(session, now) or 'no'}"
            )
        return
    if not s.anthropic_api_key:
        raise SystemExit("TOPSCOUT_ANTHROPIC_API_KEY is not set (it lives in the box's .env)")
    api = news_llm.client(s.anthropic_api_key)
    with session_scope() as session:
        if args.action == "eval":
            run = news.run_eval(session, api, now)
            print(run.report, end="")
            if args.out:
                Path(args.out).write_text(run.report)
                print(f"wrote {args.out}")
            return
        todo = news.reextract_candidates(session)
        cost = news.estimate(session, todo)
        print(
            f"{len(todo)} article(s) read by another prompt or model; "
            f"estimated cost ${cost:.4f} with {news.extractor_version()}"
        )
        if not todo or not args.yes:
            if todo:
                print("run again with --yes to re-extract them")
            return
        reason = news.blocked(session, now)
        if reason:
            raise SystemExit(f"extraction is blocked: {reason}")
        counts = {}
        for art in todo:
            if not news.check_budget(session, now):
                print("the monthly cap is reached: stopping")
                break
            outcome = news.extract_article(session, art, api, now)
            counts[outcome] = counts.get(outcome, 0) + 1
        print(json.dumps(counts))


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

    p = sub.add_parser(
        "rematch-lineups", help="match sportsgambler lineup names nobody was matched to again"
    )
    p.add_argument("--yes", action="store_true", help="write (without: only what it would do)")
    p.set_defaults(func=_rematch_lineups)

    p = sub.add_parser("audit", help="audit the injury and lineup sources (slice 6)")
    asub = p.add_subparsers(dest="what", required=True)
    a = asub.add_parser("signals", help="coverage, accuracy, lineups and contradictions")
    a.add_argument("--since", help="ISO date/time, or rN (since round N's window opened)")
    a.add_argument("--out", help="write the Markdown report here")
    p.set_defaults(func=_audit)

    p = sub.add_parser("parity", help="check the ruleset against Scorito's game data (D8)")
    p.add_argument("--season", help="season slug; default the latest")
    p.set_defaults(func=_parity)

    p = sub.add_parser("fetch", help="fetch a server-reachable source now, store and parse it")
    p.add_argument(
        "source",
        choices=[
            "blessuresenschorsingen",
            "fcupdate",
            "odds.events",
            "sportsgambler.list",
            "fotmob",
        ],
    )
    p.add_argument("--max", type=int, default=2000, help="fotmob: stop after this many")
    p.set_defaults(func=_fetch)

    p = sub.add_parser("freshness", help="when each source last reported")
    p.add_argument("--alert", action="store_true", help="also open/resolve stale alerts")
    p.set_defaults(func=_freshness)

    p = sub.add_parser("alerts", help="list open owner alerts, or acknowledge one")
    p.add_argument("action", choices=["list", "ack"])
    p.add_argument("id", type=int, nargs="?")
    p.set_defaults(func=_alerts)

    p = sub.add_parser("backtest", help="identical-fold backtests against the Laravel runs (T5)")
    p.add_argument(
        "action",
        choices=["reproduce", "rescore", "gate", "dev", "live", "calibrate",
                 "xg-coverage", "xg-ratings", "xg-attack"],
    )  # fmt: skip
    p.add_argument("--legacy-run", type=int, action="append", help="imported run (default 12)")
    p.add_argument("--variant", action="append", choices=["base", "fixture", "odds"])
    p.add_argument("--param", action="append", help="a model parameter override, name=value")
    p.add_argument("--season", default="2024-25", help="calibrate, xg-*: the season")
    p.add_argument("--rounds", type=int, nargs=2, default=[6, 34], help="calibrate: first last")
    p.add_argument("--all-rounds", action="store_true", help="xg-*: every round of --season")
    p.set_defaults(func=_backtest)

    p = sub.add_parser("projections", help="build a projection run now (if inputs changed)")
    p.add_argument("--as-of", help="ISO moment; default now")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=_projections)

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

    p = sub.add_parser("backfill", help="fetch a finished Scorito season once (residential IP)")
    p.add_argument("--market-id", type=int, required=True, help="e.g. 271 for 2024-25")
    p.add_argument("--event-id", type=int, required=True, help="e.g. 711 for 2024-25")
    p.add_argument("--to", choices=["local", "server"], default="local")
    p.add_argument(
        "--server", default=os.environ.get("TOPSCOUT_AGENT_SERVER", "https://topscout.keyup.nl")
    )
    p.add_argument("--max", type=int, default=600, help="request cap for this run")
    p.add_argument("--replay", action="store_true", help="upload a local backfill's payloads")
    p.set_defaults(func=_backfill)

    p = sub.add_parser("lineup", help="dry run: the engine's lineup for a squad (stores nothing)")
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--squad", help="a file with the 18 player names, one per line (- = stdin)")
    g.add_argument("--legacy-squad", type=int, help="a Laravel squad id (e.g. 27)")
    p.add_argument(
        "--legacy-sqlite", default=str(Path.home() / "KeyUp/pday-demo/database/topcoach.sqlite")
    )
    p.add_argument("--round", type=int, help="default: the run's first round")
    p.set_defaults(func=_lineup)

    p = sub.add_parser("user", help="create the owner, list, disable or enable users")
    p.add_argument("action", choices=["create", "list", "disable", "enable"])
    p.add_argument("--email")
    p.add_argument("--name")
    p.add_argument("--owner", action="store_true")
    p.set_defaults(func=_user)

    p = sub.add_parser("league", help="the invite group: create, list, close/open, new code")
    p.add_argument("action", choices=["create", "list", "close", "open", "new-code"])
    p.add_argument("--name", default="TopScout")
    p.add_argument("--max", type=int, default=12, help="member limit (create)")
    p.add_argument("--id", type=int)
    p.set_defaults(func=_league)

    p = sub.add_parser("telegram", help="register the bot's webhook (after setting its token)")
    p.add_argument("action", choices=["set-webhook"])
    p.set_defaults(func=_telegram)

    p = sub.add_parser("team", help="seed a user's roster from 18 names or a Laravel squad")
    p.add_argument("action", choices=["seed"])
    p.add_argument("--email", required=True)
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--squad", help="a file with the 18 player names, one per line (- = stdin)")
    g.add_argument("--legacy-squad", type=int, help="a Laravel squad id (e.g. 27)")
    p.add_argument(
        "--legacy-sqlite", default=str(Path.home() / "KeyUp/pday-demo/database/topcoach.sqlite")
    )
    p.set_defaults(func=_team)

    p = sub.add_parser("openapi", help="print (or --out) the API's OpenAPI spec")
    p.add_argument("--out")
    p.set_defaults(func=_openapi)

    p = sub.add_parser("news", help="the news layer: eval, reextract, status (slice 7)")
    nsub = p.add_subparsers(dest="action", required=True)
    n = nsub.add_parser("eval", help="run the golden set against the real API (on the box)")
    n.add_argument("--out", help="also write the report here (docs/news-eval/ as history)")
    n = nsub.add_parser("reextract", help="re-read articles a previous prompt or model read")
    n.add_argument("--yes", action="store_true", help="do it (without: only the estimate)")
    nsub.add_parser("status", help="switch, key, eval and spend")
    p.set_defaults(func=_news)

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
