"""Owner-only admin page: users and leagues, sources and agent health, parse errors,
parity, availability, and the news layer (its own module, `admin_news`).

Two walls: public Caddy never proxies /admin (it redirects to the tailnet address), and
this router only answers on the hosts in TOPSCOUT_ADMIN_HOSTS (the box's Tailscale name
via `tailscale serve`, and localhost in development). Being on the tailnet is the
sign-in, so the page has no cookie; the forms that change something (users and leagues)
only accept a POST whose Origin is the page itself, so another site open in the owner's
browser can't post them.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from html import escape
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from topscout import mail
from topscout.api.auth import verify_url
from topscout.core import alerts, auth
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


def _alerts(session: Session, now: datetime) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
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

    return out


def _sources(session: Session, now: datetime) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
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

    return out


def _agent(session: Session, now: datetime) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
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

    return out


def _payloads(session: Session, now: datetime) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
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

    return out


def _parity(session: Session, now: datetime) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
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
    return out


def _availability(session: Session, now: datetime) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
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


# --- users ---------------------------------------------------------------------------------


def _form(action: str, label: str, *, kind: str = "", confirm: str | None = None) -> Markup:
    # A JSON string literal, HTML-escaped for the attribute: safe for any email address.
    ask = f' onsubmit="return confirm({escape(json.dumps(confirm))})"' if confirm else ""
    return Markup(
        f'<form method="post" action="{escape(action)}"{ask}>'
        f'<button class="{kind}">{escape(label)}</button></form>'
    )


def _status(u: m.AppUser) -> Markup:
    if u.disabled_at is not None:
        return Markup('<span class="pill bad">disabled</span>')
    if u.last_login_at is None:
        return Markup('<span class="pill warning">never signed in</span>')
    return Markup('<span class="pill ok">active</span>')


def _user_actions(u: m.AppUser) -> Markup:
    if u.is_owner:
        return Markup('<span class="pill info">owner</span>')
    toggle = (
        _form(f"/admin/users/{u.id}/enable", "Enable")
        if u.disabled_at is not None
        else _form(f"/admin/users/{u.id}/disable", "Disable")
    )
    delete = _form(
        f"/admin/users/{u.id}/delete",
        "Delete",
        kind="danger",
        confirm=f"Delete {u.email} and all their data? This cannot be undone.",
    )
    return Markup(f'<div class="actions">{toggle}{delete}</div>')


def _request_actions(r: m.AccessRequest, options: str) -> Markup:
    """Invite (into an open league, when there is one) and Dismiss."""
    invite = (
        '<form class="actions" method="post" action="/admin/users/invite">'
        f'<input type="hidden" name="email" value="{escape(r.email)}">'
        f'<select name="league" aria-label="League">{options}</select>'
        '<button class="primary">Invite</button></form>'
        if options
        else ""
    )
    dismiss = _form(f"/admin/requests/{r.id}/dismiss", "Dismiss")
    return Markup(f'<div class="actions">{invite}{dismiss}</div>')


def _users(session: Session, now: datetime, notice: str) -> tuple[str, str]:
    users = session.scalars(select(m.AppUser).order_by(m.AppUser.id)).all()
    leagues = session.scalars(select(m.League).order_by(m.League.id)).all()
    names = {lg.id: lg.name for lg in leagues}
    in_league: dict[int, list[str]] = {}
    for user_id, league_id in session.execute(
        select(m.LeagueMember.user_id, m.LeagueMember.league_id)
    ):
        in_league.setdefault(user_id, []).append(names.get(league_id, "?"))
    S = m.UserSession
    seen = {
        user_id: (last, live)
        for user_id, last, live in session.execute(
            select(
                S.user_id,
                func.max(S.last_seen_at),
                func.count().filter(S.revoked_at.is_(None), S.expires_at > now),
            ).group_by(S.user_id)
        )
    }
    users_table = _table(
        ["#", "Email", "Name", "League", "Joined", "Last sign-in", "Last seen", "Sessions",
         "Status", ""],
        [
            [
                u.id,
                u.email,
                u.display_name or "–",
                ", ".join(sorted(in_league.get(u.id, []))) or "–",
                _t(u.created_at),
                _t(u.last_login_at),
                _t(seen.get(u.id, (None, 0))[0]),
                seen.get(u.id, (None, 0))[1],
                _status(u),
                _user_actions(u),
            ]
            for u in users
        ],
        "No users yet: `topscout user create --email ... --owner`.",
    )  # fmt: skip

    open_ = [lg for lg in leagues if lg.invites_closed_at is None]
    options = "".join(f'<option value="{lg.id}">{escape(lg.name)}</option>' for lg in open_)
    if open_:
        invite_form = (
            '<form class="invite" method="post" action="/admin/users/invite">'
            '<input type="email" name="email" required maxlength="254" '
            'placeholder="name@example.nl" autocomplete="off">'
            f'<select name="league">{options}</select>'
            '<button class="primary">Send invite</button></form>'
        )
    else:
        invite_form = (
            '<p class="muted">No league takes invites: create or open one under '
            '<a href="/admin?tab=leagues">Leagues</a>.</p>'
        )
    days = max(1, settings().invite_link_ttl_s // 86400)

    invites = auth.open_invites(session, now=now)
    invites_table = _table(
        ["Email", "League", "From", "Sent", "Expires", ""],
        [
            [
                t.email,
                names.get(t.league_id, "?"),
                "admin invite" if t.requested_from == auth.ADMIN_INVITE else "join page",
                _t(t.created_at),
                _t(t.expires_at),
                _form(f"/admin/invites/{t.id}/revoke", "Revoke"),
            ]
            for t in invites
        ],
        "No open invites.",
    )

    requests = auth.access_requests(session)
    requests_table = _table(
        ["Email", "First attempt", "Last attempt", "Attempts", ""],
        [
            [
                r.email,
                _t(r.first_requested_at),
                _t(r.last_requested_at),
                r.attempts,
                _request_actions(r, options),
            ]
            for r in requests
        ],
        "No access requests.",
    )
    keep = auth.KEEP_ACCESS_REQUESTS.days

    body = (
        notice
        + f"<h3>Access requests ({len(requests)})</h3>{requests_table}"
        + '<p class="muted">Addresses without an account that asked for a sign-in link. They '
        f"are not told so. Deleted {keep} days after the last attempt.</p>"
        + f"<h3>Invite someone</h3>{invite_form}"
        + f'<p class="muted">Sends a personal link that works once, for {days} days. '
        "Using it creates the account and joins the league (while it has room).</p>"
        + users_table
        + f"<h3>Open invites ({len(invites)})</h3>{invites_table}"
    )
    return (f"Users ({len(users)})", body)


# --- leagues -------------------------------------------------------------------------------


def _number(name: str, value: int, *, lo: int = 1, hi: int = auth.MAX_LEAGUE_SIZE) -> str:
    return f'<input type="number" name="{name}" value="{value}" min="{lo}" max="{hi}" required>'


def _league_card(
    league: m.League, members: list[tuple[int, str, datetime]], others: list[tuple[int, str]]
) -> str:
    base = settings().public_url.rstrip("/")
    closed = league.invites_closed_at is not None
    full = len(members) >= league.max_members
    state = _pill(not closed, "open", "closed")
    path = f"/admin/leagues/{league.id}"
    edit = (
        f'<form class="row" method="post" action="{path}/edit">'
        f'<input name="name" value="{escape(league.name)}" maxlength="64" required '
        'aria-label="League name">'
        f"<label>Max members {_number('max_members', league.max_members)}</label>"
        "<button>Save</button></form>"
    )
    actions = (
        '<div class="actions">'
        + _form(f"{path}/{'open' if closed else 'close'}", "Open sign-ups" if closed else
                "Close sign-ups")
        + _form(f"{path}/new-code", "New join code",
                confirm="The current join link stops working. Personal invites keep working.")
        + _form(f"{path}/delete", "Delete league", kind="danger",
                confirm=f"Delete the league {league.name}? Its members keep their accounts; "
                "its open invites stop working.")
        + "</div>"
    )  # fmt: skip
    rows = [
        [
            email,
            _t(joined),
            Markup('<span class="pill info">league owner</span>')
            if user_id == league.owner_user_id
            else _form(
                f"{path}/members/{user_id}/remove",
                "Remove",
                confirm=f"Take {email} out of {league.name}? Their account stays.",
            ),
        ]
        for user_id, email, joined in members
    ]
    if others and not full:
        options = "".join(f'<option value="{i}">{escape(e)}</option>' for i, e in others)
        add = (
            f'<form class="row" method="post" action="{path}/members">'
            f'<select name="user" aria-label="User">{options}</select>'
            "<button>Add to league</button></form>"
        )
    elif full:
        add = '<p class="muted">Full: raise the member limit to add someone.</p>'
    else:
        add = ""
    return (
        f'<div class="league"><h3>{escape(league.name)} {state} '
        f'<span class="muted">{len(members)}/{league.max_members} members</span></h3>'
        f"<p>Join link{' (closed)' if closed else ''}: "
        f"<code>{escape(base)}/join/{escape(league.invite_code)}</code></p>"
        f"{edit}{actions}" + _table(["Member", "Joined", ""], rows, "No members.") + add + "</div>"
    )


def _leagues(session: Session, notice: str) -> tuple[str, str]:
    leagues = session.scalars(select(m.League).order_by(m.League.id)).all()
    users = session.execute(select(m.AppUser.id, m.AppUser.email).order_by(m.AppUser.email)).all()
    members: dict[int, list[tuple[int, str, datetime]]] = {}
    for league_id, user_id, email, joined in session.execute(
        select(m.LeagueMember.league_id, m.AppUser.id, m.AppUser.email, m.LeagueMember.joined_at)
        .join(m.AppUser, m.AppUser.id == m.LeagueMember.user_id)
        .order_by(m.LeagueMember.joined_at, m.AppUser.email)
    ):
        members.setdefault(league_id, []).append((user_id, email, joined))
    cards = "".join(
        _league_card(
            lg,
            members.get(lg.id, []),
            [(i, e) for i, e in users if i not in {u for u, _, _ in members.get(lg.id, [])}],
        )
        for lg in leagues
    )
    create = (
        '<form class="row" method="post" action="/admin/leagues">'
        '<input name="name" maxlength="64" required placeholder="League name" '
        'aria-label="League name">'
        f"<label>Max members {_number('max_members', 12)}</label>"
        '<button class="primary">Create league</button></form>'
    )
    body = (
        notice
        + f"<h3>New league</h3>{create}"
        + '<p class="muted">A league is an invite group: you own it, and anyone with its join '
        "link (or your personal invite) can join while it is open and has room. Members "
        "share nothing in v1.</p>" + (cards or '<p class="muted">No leagues yet.</p>')
    )
    return (f"Leagues ({len(leagues)})", body)


def _notice(text: str, *, ok: bool = True) -> str:
    return f'<div class="notice {"ok" if ok else "bad"}">{text}</div>'


# What a finished form says, and the tab it returns to.
DONE = {
    "disabled": ("users", "{} is disabled and signed out everywhere."),
    "enabled": ("users", "{} can sign in again."),
    "deleted": ("users", "{} and all their data are deleted."),
    "dismissed": ("users", "The access request from {} is dismissed."),
    "revoked": ("users", "The invite for {} is revoked."),
    "league-created": ("leagues", "League {} is created."),
    "league-saved": ("leagues", "League {} is saved."),
    "league-opened": ("leagues", "{} takes sign-ups again."),
    "league-closed": ("leagues", "{} takes no new sign-ups."),
    "league-renewed": ("leagues", "{} has a new join link; the old one stopped working."),
    "league-deleted": ("leagues", "League {} is deleted; its members keep their accounts."),
    "member-added": ("leagues", "Added {}."),
    "member-removed": ("leagues", "Took {} out; their account stays."),
}


def _same_origin(request: Request) -> bool:
    """The form was posted from this page: its Origin is this host. Browsers send Origin
    on every POST, so a missing one is refused too."""

    def bare(netloc: str) -> str:
        netloc = netloc.lower()
        for port in (":443", ":80"):
            netloc = netloc.removesuffix(port)
        return netloc

    origin = request.headers.get("origin") or ""
    host = request.headers.get("host") or ""
    fetch_site = request.headers.get("sec-fetch-site")
    if fetch_site is not None and fetch_site != "same-origin":
        return False
    return bool(origin and host) and bare(urlsplit(origin).netloc) == bare(host)


def _guard(request: Request) -> None:
    if not allowed_host(request):
        raise HTTPException(404)
    if not _same_origin(request):
        raise HTTPException(403, "cross-site request refused")


async def _form_body(request: Request) -> dict[str, str]:
    _guard(request)
    body = (await request.body())[:4096].decode("utf-8", "replace")
    return {k: v[0] for k, v in parse_qs(body).items()}


def _done(code: str, who: str) -> RedirectResponse:
    tab = DONE[code][0]
    return RedirectResponse(f"/admin?tab={tab}&done={code}&who={quote(who)}", status_code=303)


def _refused(text: str, tab: str = "users") -> HTMLResponse:
    return _page(tab, _notice(escape(text), ok=False), status=400)


def _int(value: str | None, what: str) -> int:
    if not (value or "").strip().isdigit():
        raise auth.Refused(f"{what} must be a whole number.")
    return int(value)


@router.post("/admin/users/invite", include_in_schema=False)
async def invite_user(request: Request) -> HTMLResponse:
    form = await _form_body(request)
    return await run_in_threadpool(_invite, form.get("email", ""), form.get("league", ""))


def _invite(email: str, league_id: str) -> HTMLResponse:
    try:
        with session_scope() as session:
            league = session.get(m.League, int(league_id)) if league_id.isdigit() else None
            if league is None or league.invites_closed_at is not None:
                raise auth.Refused("That league doesn't take invites.")
            link, name = auth.invite(session, email, league), league.name
    except auth.Refused as exc:
        return _refused(str(exc))
    url = verify_url(link.token)
    sent = mail.send(mail.invite_mail(link.email, url, name))
    head = (
        f"Invite mailed to <strong>{escape(link.email)}</strong>."
        if sent
        else f"The mail to <strong>{escape(link.email)}</strong> was not sent (see the api "
        "logs): pass the link on yourself."
    )
    link_html = f'<code class="link">{escape(url)}</code>'
    return _page("users", _notice(f"{head} The link, shown only now:{link_html}", ok=sent))


def _user_action(request: Request, user_id: int, action: str) -> Any:
    _guard(request)
    refused = None
    with session_scope() as session:
        user = session.get(m.AppUser, user_id)
        if user is None:
            refused = "No such user."
        else:
            email = user.email
            try:
                {"disable": auth.disable_user, "enable": auth.enable_user,
                 "delete": auth.delete_user}[action](session, user)  # fmt: skip
            except auth.Refused as exc:
                session.rollback()
                refused = str(exc)
    return _refused(refused) if refused else _done(f"{action}d", email)


@router.post("/admin/users/{user_id}/disable", include_in_schema=False)
def disable_user(user_id: int, request: Request) -> Any:
    return _user_action(request, user_id, "disable")


@router.post("/admin/users/{user_id}/enable", include_in_schema=False)
def enable_user(user_id: int, request: Request) -> Any:
    return _user_action(request, user_id, "enable")


@router.post("/admin/users/{user_id}/delete", include_in_schema=False)
def delete_user(user_id: int, request: Request) -> Any:
    return _user_action(request, user_id, "delete")


@router.post("/admin/invites/{token_id}/revoke", include_in_schema=False)
def revoke_invite(token_id: int, request: Request) -> Any:
    _guard(request)
    with session_scope() as session:
        row = session.get(m.LoginToken, token_id)
        email = row.email if row and auth.revoke_invite(session, token_id) else None
    return _done("revoked", email) if email else _refused("That invite is already used or gone.")


@router.post("/admin/requests/{request_id}/dismiss", include_in_schema=False)
def dismiss_request(request_id: int, request: Request) -> Any:
    _guard(request)
    with session_scope() as session:
        email = auth.dismiss_access_request(session, request_id)
    return _done("dismissed", email) if email else _refused("That request is already gone.")


def _league_action(
    league_id: int, code: str, act: Callable[[Session, m.League], str]
) -> RedirectResponse | HTMLResponse:
    """Run `act` on the league; it returns what the notice names."""
    refused = None
    with session_scope() as session:
        league = session.get(m.League, league_id)
        if league is None:
            refused = "No such league."
        else:
            try:
                who = act(session, league)
            except auth.Refused as exc:
                session.rollback()
                refused = str(exc)
    return _refused(refused, "leagues") if refused else _done(code, who)


@router.post("/admin/leagues", include_in_schema=False)
async def create_league(request: Request) -> Any:
    form = await _form_body(request)

    def create() -> Any:
        try:
            with session_scope() as session:
                limit = _int(form.get("max_members"), "The member limit")
                name = auth.create_league(session, form.get("name", ""), limit).name
        except auth.Refused as exc:
            return _refused(str(exc), "leagues")
        return _done("league-created", name)

    return await run_in_threadpool(create)


@router.post("/admin/leagues/{league_id}/edit", include_in_schema=False)
async def edit_league(league_id: int, request: Request) -> Any:
    form = await _form_body(request)

    def save(session: Session, league: m.League) -> str:
        limit = _int(form.get("max_members"), "The member limit")
        auth.update_league(session, league, form.get("name", ""), limit)
        return league.name

    return await run_in_threadpool(_league_action, league_id, "league-saved", save)


@router.post("/admin/leagues/{league_id}/open", include_in_schema=False)
def open_league(league_id: int, request: Request) -> Any:
    _guard(request)

    def act(session: Session, league: m.League) -> str:
        auth.set_league_open(session, league, True)
        return league.name

    return _league_action(league_id, "league-opened", act)


@router.post("/admin/leagues/{league_id}/close", include_in_schema=False)
def close_league(league_id: int, request: Request) -> Any:
    _guard(request)

    def act(session: Session, league: m.League) -> str:
        auth.set_league_open(session, league, False)
        return league.name

    return _league_action(league_id, "league-closed", act)


@router.post("/admin/leagues/{league_id}/new-code", include_in_schema=False)
def renew_league_code(league_id: int, request: Request) -> Any:
    _guard(request)

    def act(session: Session, league: m.League) -> str:
        auth.renew_league_code(session, league)
        return league.name

    return _league_action(league_id, "league-renewed", act)


@router.post("/admin/leagues/{league_id}/delete", include_in_schema=False)
def delete_league(league_id: int, request: Request) -> Any:
    _guard(request)

    def act(session: Session, league: m.League) -> str:
        name = league.name
        auth.delete_league(session, league)
        return name

    return _league_action(league_id, "league-deleted", act)


@router.post("/admin/leagues/{league_id}/members", include_in_schema=False)
async def add_member(league_id: int, request: Request) -> Any:
    form = await _form_body(request)

    def act(session: Session, league: m.League) -> str:
        user = session.get(m.AppUser, _int(form.get("user"), "The user"))
        if user is None:
            raise auth.Refused("No such user.")
        auth.add_member(session, league, user)
        return f"{user.email} to {league.name}"

    return await run_in_threadpool(_league_action, league_id, "member-added", act)


@router.post("/admin/leagues/{league_id}/members/{user_id}/remove", include_in_schema=False)
def remove_member(league_id: int, user_id: int, request: Request) -> Any:
    _guard(request)

    def act(session: Session, league: m.League) -> str:
        user = session.get(m.AppUser, user_id)
        if user is None:
            raise auth.Refused("No such user.")
        auth.remove_member(session, league, user)
        return f"{user.email} of {league.name}"

    return _league_action(league_id, "member-removed", act)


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
h3{font-size:13px;margin:16px 0 8px}h3:first-of-type{margin-top:4px}
form{margin:0}.actions{display:flex;gap:6px}
.invite{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:4px}
.invite input{flex:1 1 220px;min-width:0}
input,select,button{font:inherit;color:var(--fg);background:var(--bg);border:1px solid var(--line);
border-radius:6px;padding:5px 10px}
button{cursor:pointer;white-space:nowrap}button:hover{border-color:var(--muted)}
button.primary{background:var(--ok);border-color:var(--ok);color:var(--card)}
button.danger{color:var(--bad)}button.danger:hover{background:var(--badbg);border-color:var(--bad)}
.notice{border-radius:8px;padding:10px 12px;margin-bottom:12px;overflow-wrap:anywhere}
.notice.ok{color:var(--fg);background:var(--okbg)}.notice.bad{color:var(--fg);background:var(--badbg)}
code.link{display:block;margin-top:6px;user-select:all}
.tabs{display:flex;gap:4px;overflow-x:auto;margin:16px -16px 0;padding:0 16px;
border-bottom:1px solid var(--line);scrollbar-width:none}.tabs::-webkit-scrollbar{display:none}
.tabs a{flex:none;padding:8px 12px;color:var(--muted);text-decoration:none;font-weight:600;
border-bottom:2px solid transparent;margin-bottom:-1px;white-space:nowrap}
.tabs a:hover{color:var(--fg)}.tabs a[aria-current=page]{color:var(--fg);border-color:var(--ok)}
.count{display:inline-block;min-width:18px;padding:0 5px;border-radius:99px;font-size:11px;
line-height:18px;text-align:center;color:var(--bad);background:var(--badbg)}
.row{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin:8px 0}
.row input[name=name]{flex:1 1 200px;min-width:0}.row label{color:var(--muted);white-space:nowrap}
input[type=number]{width:5.5em;margin-left:4px}
.league{border-top:1px solid var(--line);padding-top:10px;margin-top:14px}
.league h3{display:flex;flex-wrap:wrap;align-items:center;gap:8px}.league p{margin:6px 0}
.actions{flex-wrap:wrap}.league .actions{margin:8px 0}
"""


# A tab: (session, now, notice, the page's query) -> its sections.
Builder = Callable[[Session, datetime, str, dict[str, str]], list[tuple[str, str]]]


def _news(s: Session, now: datetime, notice: str, query: dict[str, str]) -> list[tuple[str, str]]:
    from topscout.api import admin_news  # its own module (slice 7, R21); no import cycle

    return admin_news.tab(s, now, notice, query)


# The tabs, in order: key, label, and what it shows (`notice` goes on top of the tab).
TABS: list[tuple[str, str, Builder]] = [
    ("overview", "Overview", lambda s, now, notice, q: _alerts(s, now) + _sources(s, now)),
    ("users", "Users", lambda s, now, notice, q: [_users(s, now, notice)]),
    ("leagues", "Leagues", lambda s, now, notice, q: [_leagues(s, notice)]),
    (
        "data",
        "Data",
        lambda s, now, notice, q: _agent(s, now) + _payloads(s, now) + _parity(s, now),
    ),
    ("projections", "Projections", lambda s, now, notice, q: [("Projections", _projections(s))]),
    ("availability", "Availability", lambda s, now, notice, q: _availability(s, now)),
    ("news", "News", _news),
]
TAB_KEYS = [key for key, _, _ in TABS]


@router.get("/admin", response_class=HTMLResponse, include_in_schema=False)
def admin(
    request: Request, tab: str = "overview", done: str | None = None, who: str = ""
) -> HTMLResponse:
    if not allowed_host(request):
        raise HTTPException(404)
    if done in DONE:
        tab, text = DONE[done]
        return _page(tab, _notice(escape(text.format(who))))
    tab = tab if tab in TAB_KEYS else "overview"
    return _page(tab, query=dict(request.query_params))


def _nav(session: Session, current: str) -> str:
    """The tab bar; Overview carries the count of alerts nobody acknowledged yet, Users
    the open access requests."""
    unacked = sum(1 for a in alerts.open_alerts(session) if a.acknowledged_at is None)
    counts = {"overview": unacked, "users": len(auth.access_requests(session))}
    links = []
    for key, label, _ in TABS:
        n = counts.get(key, 0)
        badge = f' <span class="count">{n}</span>' if n else ""
        here = ' aria-current="page"' if key == current else ""
        links.append(f'<a href="/admin?tab={key}"{here}>{escape(label)}{badge}</a>')
    return f'<nav class="tabs" aria-label="Admin">{"".join(links)}</nav>'


def _page(
    tab: str = "overview", notice: str = "", status: int = 200, query: dict | None = None
) -> HTMLResponse:
    now = datetime.now(UTC)
    build = next(b for key, _, b in TABS if key == tab)
    label = next(label for key, label, _ in TABS if key == tab)
    with session_scope() as session:
        nav = _nav(session, tab)
        sections = build(session, now, notice, query or {})
    return _shell(label, nav, sections, now, status)


def _shell(
    label: str, nav: str, sections: list[tuple[str, str]], now: datetime, status: int = 200
) -> HTMLResponse:
    """The admin page around its sections (the tabs, and pages like a news source's)."""
    body = "".join(f"<section><h2>{escape(t)}</h2>{html}</section>" for t, html in sections)
    page = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{escape(label)} · TopScout admin</title><style>{CSS}</style></head><body><main>"
        f'<h1>TopScout admin</h1><p class="muted">{escape(_t(now))} (Amsterdam)</p>'
        f"{nav}{body}</main></body></html>"
    )
    return HTMLResponse(page, status_code=status, headers={"Cache-Control": "no-store"})
