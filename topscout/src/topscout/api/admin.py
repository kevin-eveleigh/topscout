"""Owner-only admin page: sources and agent health, parse errors, parity, availability.

Two walls: public Caddy answers 404 for /admin, and this router only answers on the
hosts in TOPSCOUT_ADMIN_HOSTS (the box's Tailscale name via `tailscale serve`, and
localhost in development). Read-only: it changes nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from html import escape
from typing import Any
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from topscout.core import alerts
from topscout.core import models as m
from topscout.core.db import session_scope
from topscout.ingest import freshness, parity
from topscout.projections import live
from topscout.settings import settings

router = APIRouter()
AMS = ZoneInfo("Europe/Amsterdam")
SEEN = func.coalesce(m.RawPayload.last_seen_at, m.RawPayload.fetched_at)


def allowed_host(request: Request) -> bool:
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].lower()
    for entry in (e.strip().lower() for e in settings().admin_hosts.split(",")):
        if entry and (host == entry or (entry.startswith(".") and host.endswith(entry))):
            return True
    return False


def _t(at: datetime | None) -> str:
    return "–" if at is None else at.astimezone(AMS).strftime("%a %d %b %H:%M")


def _age(delta: timedelta | None) -> str:
    if delta is None:
        return "never"
    s = int(delta.total_seconds())
    if s < 3600:
        return f"{s // 60} min"
    if s < 172_800:
        return f"{s // 3600} h"
    return f"{s // 86_400} d"


def _table(headers: list[str], rows: list[list[Any]], empty: str = "Nothing here.") -> str:
    if not rows:
        return f'<p class="muted">{escape(empty)}</p>'
    head = "".join(f"<th>{escape(h)}</th>" for h in headers)
    body = "".join(
        "<tr>" + "".join(f"<td>{c if isinstance(c, Markup) else escape(str(c))}</td>" for c in r)
        + "</tr>"
        for r in rows
    )  # fmt: skip
    table = f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"
    return f'<div class="scroll">{table}</div>'


class Markup(str):
    """Trusted HTML (built here from escaped parts)."""


def _pill(ok: bool, yes: str = "ok", no: str = "stale") -> Markup:
    return Markup(f'<span class="pill {"ok" if ok else "bad"}">{escape(yes if ok else no)}</span>')


def _sev(severity: str) -> Markup:
    return Markup(f'<span class="pill {escape(severity)}">{escape(severity)}</span>')


def _sections(session: Session, now: datetime) -> list[tuple[str, str]]:
    out = []
    open_ = alerts.open_alerts(session)
    out.append(
        (
            f"Owner alerts ({len(open_)} open)",
            _table(
                ["#", "Severity", "Kind", "Summary", "Since", "Acknowledged"],
                [
                    [
                        a.id,
                        _sev(a.severity),
                        a.kind,
                        a.summary,
                        _t(a.first_seen_at),
                        _t(a.acknowledged_at) if a.acknowledged_at else "no",
                    ]
                    for a in open_
                ],
                "No open alerts.",
            )
            + '<p class="muted">Acknowledge one with <code>topscout alerts ack &lt;#&gt;</code>: '
            "it stays listed but stops failing the owner-alerts check.</p>",
        )
    )

    fresh = freshness.freshness(session, now)
    as_of = freshness.as_of(session)
    out.append(
        (
            "Sources",
            f"<p>Scorito data as of <strong>{escape(_t(as_of))}</strong>.</p>"
            + _table(
                ["Source", "Last seen", "Age", ""],
                [[f.label, _t(f.last_seen), _age(f.age), _pill(not f.stale)] for f in fresh],
            ),
        )
    )

    tokens = session.scalars(select(m.IngestToken).order_by(m.IngestToken.created_at)).all()
    uploads = session.execute(
        select(m.RawPayload.fetched_by, func.max(SEEN), func.count())
        .where(m.RawPayload.fetched_by.like("agent:%"))
        .group_by(m.RawPayload.fetched_by)
    ).all()
    out.append(
        (
            "Agent",
            _table(
                ["Token", "Sources", "Created", "Last used", "State"],
                [
                    [
                        t.name,
                        ", ".join(t.sources),
                        _t(t.created_at),
                        _t(t.last_used_at),
                        "revoked " + _t(t.revoked_at) if t.revoked_at else "active",
                    ]
                    for t in tokens
                ],
                "No ingest tokens yet: `topscout token create --name laptop`.",
            )
            + _table(
                ["Uploader", "Last upload", "Distinct payloads"],
                [[who, _t(last), n] for who, last, n in uploads],
                "No agent uploads yet.",
            ),
        )
    )

    stats = session.execute(
        select(
            m.RawPayload.source,
            func.count(),
            func.max(SEEN),
            func.count().filter(m.RawPayload.parse_error.is_not(None)),
            func.max(m.RawPayload.parser_version),
        )
        .group_by(m.RawPayload.source)
        .order_by(m.RawPayload.source)
    ).all()
    out.append(
        (
            "Payloads by adapter",
            _table(
                ["Adapter", "Payloads", "Last seen", "Parse errors", "Parser"],
                [[s, n, _t(last), errs, v or "–"] for s, n, last, errs, v in stats],
            ),
        )
    )

    errors = session.execute(
        select(m.RawPayload.id, m.RawPayload.source, SEEN, m.RawPayload.parse_error)
        .where(m.RawPayload.parse_error.is_not(None))
        .order_by(SEEN.desc())
        .limit(15)
    ).all()
    out.append(
        (
            "Recent parse errors",
            _table(
                ["#", "Adapter", "Seen", "Error"],
                [[i, s, _t(at), e] for i, s, at, e in errors],
                "No parse errors.",
            ),
        )
    )

    season = session.scalars(select(m.Season).order_by(m.Season.year_start.desc())).first()
    if season is not None:
        try:
            checks = parity.checks(session, season, parity.load_ruleset(season.slug))
            body = _table(
                ["Check", "", "Detail"],
                [[c.key, _pill(c.ok, "match", "mismatch"), c.summary] for c in checks],
            )
        except FileNotFoundError:
            body = '<p class="muted">No ruleset for this season.</p>'
        out.append((f"Ruleset parity, {season.slug}", body))
    out.append(("Projections", _projections(session)))

    s = m.AvailabilitySignal
    latest = (
        select(s)
        .distinct(s.source, s.subject)
        .order_by(s.source, s.subject, s.observed_at.desc(), s.id.desc())
        .subquery()
    )
    unmatched = session.execute(
        select(latest.c.source, latest.c.source_player_name, m.Club.short_name, latest.c.status,
               latest.c.last_seen_at)
        .join(m.Club, m.Club.id == latest.c.club_id, isouter=True)
        .where(latest.c.player_id.is_(None), latest.c.status != "available",
               latest.c.last_seen_at > now - timedelta(days=14))
        .order_by(latest.c.source, m.Club.short_name, latest.c.source_player_name)
    ).all()  # fmt: skip
    out.append(
        (
            f"Unmatched availability names ({len(unmatched)})",
            _table(
                ["Source", "Name", "Club", "Status", "Last seen"],
                [[src, n, c or "?", st, _t(at)] for src, n, c, st, at in unmatched],
                "Every listed name matched a market player.",
            ),
        )
    )
    changes = session.execute(
        select(s.source, m.Player.name, s.status, s.play_probability, s.detail, s.observed_at)
        .join(m.Player, m.Player.id == s.player_id)
        .order_by(s.observed_at.desc(), s.id.desc())
        .limit(25)
    ).all()
    out.append(
        (
            "Latest availability changes",
            _table(
                ["Source", "Player", "Status", "P(play)", "Detail", "Observed"],
                [
                    [src, n, st, "–" if p is None else f"{p:.0%}", d or "", _t(at)]
                    for src, n, st, p, d, at in changes
                ],
            ),
        )
    )
    return out


def _params(p: dict) -> str:
    keys = (("usage_decay", "decay"), ("rate_prior_apps", "k"), ("rating_ridge", "ridge"))
    return " ".join(f"{label} {p[key]:g}" for key, label in keys if key in p)


def _projections(session: Session) -> str:
    """The current live run and the gate results (slice 4)."""
    run = live.latest(session)
    if run is None:
        head = '<p class="muted">No live projection run yet.</p>'
    else:
        rows = session.scalar(
            select(func.count()).where(m.PlayerRoundProjection.projection_run_id == run.id)
        )
        rounds = run.params.get("target_rounds") or []
        stale = f" · stale since {escape(_t(run.stale_since))}" if run.stale_since else ""
        span = f"{rounds[0]}–{rounds[-1]}" if rounds else "?"
        head = (
            f"<p>Latest run <strong>#{run.id}</strong> ({escape(run.model)}, variant "
            f"{escape(str(run.params.get('variant')))}), as of "
            f"<strong>{escape(_t(run.as_of))}</strong>, rounds {span}, {rows} rows"
            f"{stale}.</p>"
        )
    B = m.BacktestRun
    gates = session.scalars(
        select(B)
        .where(B.provenance == "topscout", B.params["kind"].astext == "gate")
        .order_by(B.id.desc())
        .limit(8)
    ).all()
    table = _table(
        ["Run", "Model", "Variant", "Params", "v3", "Laravel", "Difference", "Won/lost", "Gate"],
        [
            [
                b.id,
                b.params.get("model"),
                b.params.get("variant"),
                _params(b.params.get("model_params") or {}),
                f"{b.metrics['gate']['v3']:.0f}",
                f"{b.metrics['gate']['baseline']:.0f} (run {b.params.get('legacy_backtest_run')})",
                f"{b.metrics['gate']['difference']:+.0f} "
                f"({b.metrics['gate']['difference_pct']:+.2f}%)",
                f"{b.metrics['gate']['folds_won']}/{b.metrics['gate']['folds_lost']}",
                _pill(bool(b.passed), "passed", "missed"),
            ]
            for b in gates
        ],
        "No gate run yet (topscout backtest gate).",
    )
    return (
        head
        + table
        + '<p class="muted">Gate: realized points of the round-draft picks, summed over the '
        "identical legacy folds; v3 passes at &ge; Laravel.</p>"
    )


CSS = """
:root{--bg:#f7f7f5;--fg:#1d1d1b;--muted:#6b6b66;--card:#fff;--line:#e4e4df;--ok:#1f7a4d;
--okbg:#e3f3ea;--bad:#a4262c;--badbg:#fbe6e7;--warn:#8a5a00;--warnbg:#fdf1d8}
@media (prefers-color-scheme:dark){:root{--bg:#141413;--fg:#ecebe6;--muted:#9a9993;--card:#1d1d1b;
--line:#2f2f2c;--ok:#6fd19c;--okbg:#153324;--bad:#f28b90;--badbg:#3a1618;--warn:#f2c46b;
--warnbg:#3a2c10}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,sans-serif}
main{max-width:1100px;margin:0 auto;padding:24px 16px 48px}
h1{font-size:20px;margin:0 0 4px}h2{font-size:15px;margin:0 0 10px}
.muted{color:var(--muted)}section{background:var(--card);border:1px solid var(--line);
border-radius:10px;padding:14px 16px;margin:14px 0}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}
th,td{text-align:left;padding:6px 8px;border-top:1px solid var(--line);vertical-align:top}
th{font-weight:600;color:var(--muted);border-top:none;font-size:12px}
.pill{display:inline-block;padding:1px 8px;border-radius:99px;font-size:12px;font-weight:600}
.ok{color:var(--ok);background:var(--okbg)}.bad,.critical{color:var(--bad);background:var(--badbg)}
.warning{color:var(--warn);background:var(--warnbg)}.info{color:var(--muted);background:var(--line)}
"""


@router.get("/admin", response_class=HTMLResponse, include_in_schema=False)
def admin(request: Request) -> HTMLResponse:
    if not allowed_host(request):
        raise HTTPException(404)
    now = datetime.now(UTC)
    with session_scope() as session:
        sections = _sections(session, now)
    body = "".join(f"<section><h2>{escape(t)}</h2>{html}</section>" for t, html in sections)
    page = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>TopScout admin</title><style>{CSS}</style></head><body><main>"
        f'<h1>TopScout admin</h1><p class="muted">{escape(_t(now))} (Amsterdam)</p>'
        f"{body}</main></body></html>"
    )
    return HTMLResponse(page, headers={"Cache-Control": "no-store"})
