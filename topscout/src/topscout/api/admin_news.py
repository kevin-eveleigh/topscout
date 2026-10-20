"""The admin's News tab (slice 7, docs/designs/news-layer.md DR7, DR12, DR14-DR17, R20,
R21, R28), in English like the rest of the admin.

- **Status strip** (DR7): the switch, the feed's audience, the API key, the eval for the
  current prompt, model and golden labels, the month's spend against the cap, and the
  last news payload; a pill that isn't ok says where to look.
- **Sources** (DR14): one row per source; its page edits it (new sources are saved
  disabled) and holds its two controls, kept apart (DR16): collection (Pause, Resume)
  and trust (watch, trusted, dropped). "Test discovery" and Resume never fetch here:
  they queue a job on the news worker carrying the source's revision, and a result for
  an older revision is never applied (R20, R28).
- **Leaderboard** (DR15): per window, sorted by the gain over the baseline; rows below
  the minimum sample are greyed. The evidence is on each source's page.
- **Claim review** (DR17): read-only, by reason; nothing bypasses validation.

Both walls hold on every route: `allowed_host` (404 off the admin hosts) and, on every
POST, the same-origin check (`_guard`).
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from html import escape
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from topscout.api.admin import (
    Markup,
    _age,
    _form,
    _form_body,
    _guard,
    _nav,
    _notice,
    _shell,
    _t,
    _table,
    allowed_host,
)
from topscout.coach import teams
from topscout.core import jobs
from topscout.core import models as m
from topscout.core.db import session_scope
from topscout.ingest import audit, freshness, news
from topscout.ingest.sources import news as fetch
from topscout.settings import settings

router = APIRouter()

KIND_LABEL = {
    "club_blog": "club blog",
    "roundup": "round-up",
    "official": "official",
    "local_paper": "local paper",
}
REASONS = [
    ("unmatched_player", "unmatched player"),
    ("no_fixture", "no fixture"),
    ("quote_not_found", "quote not found"),
    ("unsupported_value", "unsupported value"),
    ("past_match", "past match"),
    ("held", "held"),
    ("withdrawn", "withdrawn"),
    ("extract_failed", "extraction failed"),
]
DONE = {
    "created": "Saved, collection off: run Test discovery, then Resume to start collecting.",
    "saved": "Saved.",
    "test-queued": "Test discovery is queued on the news worker: reload in a few seconds.",
    "paused": "Collection is paused.",
    "resume-queued": "Resume is queued: the worker checks robots.txt first. Reload shortly.",
    "trust-set": "Trust set by you; the rule proposes nothing for this source until cleared.",
    "trust-cleared": "Your trust setting is cleared; the rule may propose again.",
    "accepted": "Proposal accepted.",
    "kept": "Kept as it is; the rule proposes nothing for this source until cleared.",
}


def _chip(text: str, state: str, href: str | None = None, hint: str | None = None) -> str:
    pill = f'<span class="pill {state}">{escape(text)}</span>'
    if href:
        pill = f'<a href="{escape(href)}">{pill}</a>'
    return pill + (f' <span class="muted">{escape(hint)}</span>' if hint else "")


def _strip(session: Session, now: datetime, status: freshness.NewsStatus) -> str:
    s = settings()
    chips = [
        _chip("news on", "ok")
        if s.news_enabled
        else _chip("news off", "bad", hint="TOPSCOUT_NEWS_ENABLED=true in the box's .env"),
        _chip(f"feed: {s.news_feed}", "info"),
        _chip("API key set", "ok")
        if s.anthropic_api_key
        else _chip("API key missing", "bad", hint="TOPSCOUT_ANTHROPIC_API_KEY in the box's .env"),
    ]
    run = news.latest_eval(session)
    if run is not None and run.passed:
        chips.append(_chip(f"eval passed {run.run_at.astimezone(UTC):%d %b}", "ok"))
    else:
        what = "eval failed" if run is not None else "waiting for eval"
        chips.append(_chip(what, "bad", hint="run `topscout news eval` on the box"))
    cap = s.news_monthly_cap_usd
    used = float(news.spend(session, now))
    share = used / cap if cap else 1.0
    state = "ok" if share < 0.8 else "warning" if share < 1 else "bad"
    chips.append(
        _chip(
            f"{share:.0%} of ${cap:.2f} cap (${used:.2f})",
            state,
            None if state == "ok" else "/admin?tab=overview",
        )
    )
    last = status.last_payload_at
    fresh = last is not None and now - last < freshness.NEWS_STALE
    chips.append(
        _chip(
            f"last news payload {_age(now - last) if last else 'never'}" + (" ago" if last else ""),
            "ok" if fresh else "bad",
            None if fresh else "/admin?tab=overview",
        )
    )
    return f'<div class="row">{" ".join(chips)}</div>'


def _collection(src: m.NewsSource) -> Markup:
    if src.enabled:
        return Markup('<span class="pill ok">collecting</span>')
    if src.paused_reason == "robots":
        since = f", since {_t(src.paused_at)}" if src.paused_at else ""
        return Markup(f'<span class="pill bad">paused: robots{escape(since)}</span>')
    if src.paused_reason == "owner":
        return Markup('<span class="pill warning">paused by owner</span>')
    return Markup('<span class="pill info">off (new)</span>')


def _clubs_of(session: Session) -> dict[int, list[str]]:
    out: dict[int, list[str]] = {}
    for sid, name in session.execute(
        select(m.NewsSourceClub.source_id, m.Club.name)
        .join(m.Club, m.Club.id == m.NewsSourceClub.club_id)
        .order_by(m.Club.name)
    ):
        out.setdefault(sid, []).append(name)
    return out


def _season(session: Session, now: datetime) -> m.Season | None:
    return teams.current_season(session, now)


def boards(session: Session, now: datetime) -> dict[str, list[dict]]:
    season = _season(session, now)
    if season is None:
        return {w: [] for w in audit.WINDOWS}
    return {w: audit.leaderboard(session, season.id, now, w) for w in audit.WINDOWS}


def proposals(src_rows: dict[str, list[dict]], sources) -> dict[int, tuple[str, str]]:
    """source id -> (proposed trust, fingerprint) by the rule, for sources the owner
    hasn't set by hand. The fingerprint lets an Accept refuse a proposal that changed."""
    s = settings()
    out = {}
    trusted = {x.id: x for x in sources}
    for window in audit.WINDOWS:
        for row in src_rows.get(window, []):
            src = trusted.get(row["source_id"])
            if src is None or src.trust_set_by_owner_at is not None:
                continue
            proposed = audit.proposal(row, s.news_trust_min_claims, s.news_trust_min_gain)
            if proposed is None:
                continue
            current = out.get(src.id)
            if current is None or proposed == "trusted":
                out[src.id] = (
                    proposed,
                    f"{proposed}:{window}:{row['informative']}:{row['gain']}:{src.revision}",
                )
    return out


def tab(session: Session, now: datetime, notice: str, query: dict[str, str]) -> list:
    status = freshness.news_status(session, now)
    sources = session.scalars(select(m.NewsSource).order_by(m.NewsSource.name)).all()
    rows_by_window = boards(session, now)
    proposed = proposals(rows_by_window, sources)
    return [
        ("News", notice + _strip(session, now, status)),
        (f"Sources ({len(sources)})", _sources(session, sources, proposed)),
        ("Leaderboard", _leaderboard(rows_by_window, query.get("window", "lineup"))),
        ("Claim review", _review(session, query.get("reason"))),
    ]


def _sources(session: Session, sources, proposed) -> str:
    clubs = _clubs_of(session)
    A = m.NewsArticle
    last = dict(
        session.execute(select(A.source_id, func.max(A.discovered_at)).group_by(A.source_id)).all()
    )
    no_body = dict(
        session.execute(
            select(A.source_id, func.count()).where(A.no_body.is_(True)).group_by(A.source_id)
        ).all()
    )
    rows = []
    for src in sources:
        trust = escape(src.trust)
        if src.trust_set_by_owner_at:
            trust += ' <span class="muted">(set by owner)</span>'
        if src.id in proposed:
            href = f"/admin/news/source/{src.id}#trust"
            trust += f' <a href="{href}"><span class="pill warning">proposed: '
            trust += f"{escape(proposed[src.id][0])}</span></a>"
        rows.append(
            [
                Markup(f'<a href="/admin/news/source/{src.id}">{escape(src.name)}</a>'),
                ", ".join(clubs.get(src.id, [])) or "general",
                KIND_LABEL.get(src.kind, src.kind),
                _collection(src),
                Markup(trust),
                _t(last.get(src.id)),
                Markup(f'<span class="pill warning">no_body {no_body[src.id]}</span>')
                if no_body.get(src.id)
                else "",
                (src.discovery_error or "")[:120],
            ]
        )
    return (
        '<p><a href="/admin/news/source/new"><button class="primary">Add source</button></a></p>'
        + _table(
            ["Source", "Clubs", "Kind", "Collection", "Trust", "Last article", "Body", "Error"],
            rows,
            "No sources yet.",
        )
    )


def _leaderboard(rows_by_window: dict[str, list[dict]], window: str) -> str:
    window = window if window in audit.WINDOWS else "lineup"
    s = settings()
    toggle = " ".join(
        f'<a href="/admin?tab=news&amp;window={w}">'
        + (f"<b>{w.capitalize()}</b>" if w == window else w.capitalize())
        + "</a>"
        for w in audit.WINDOWS
    )
    minimum = s.news_trust_min_claims
    rows = []
    for r in rows_by_window.get(window, []):
        low = minimum is not None and r["informative"] < minimum
        name = escape(r["name"])
        rows.append(
            [
                Markup(f'<span class="muted">{name}</span>' if low else name),
                r["trust"],
                f"n={r['informative']} of {r['scored']}",
                f"{r['gain']:+d}",
                r["first"],
                _t(r["last_useful"]) if r["last_useful"] else "–",
            ]
        )
    criteria = (
        f"Trust is proposed at n ≥ {minimum} informative claims and a gain ≥ "
        f"{s.news_trust_min_gain:+g}."
        if minimum is not None and s.news_trust_min_gain is not None
        else "No criteria set: the rule proposes nothing."
    )
    return (
        f'<p class="row">Window: {toggle}</p>'
        + _table(
            ["Source", "Trust", "Informative", "Gain", "First", "Last useful call"],
            rows,
            "Nothing scored yet: claims are scored once their matches are played.",
        )
        + f'<p class="muted">Earliness clock: {escape(audit.EARLINESS_CLOCK)}. {escape(criteria)} '
        "Grey: below the minimum sample. The evidence is on each source's page.</p>"
    )


def _review(session: Session, reason: str | None) -> str:
    R, C, A, S = m.NewsClaimRejected, m.NewsClaim, m.NewsArticle, m.NewsSource
    counts = dict(session.execute(select(R.reason, func.count()).group_by(R.reason)).all())
    counts["held"] = session.scalar(select(func.count()).select_from(C).where(C.status == "held"))
    counts["withdrawn"] = session.scalar(
        select(func.count()).select_from(C).where(C.status == "withdrawn")
    )
    counts["extract_failed"] = session.scalar(
        select(func.count()).select_from(A).where(A.status == "extract_failed")
    )
    links = " ".join(
        f'<a href="/admin?tab=news&amp;reason={k}">'
        + (f"<b>{escape(label)}</b>" if k == reason else escape(label))
        + f" ({counts.get(k, 0)})</a>"
        for k, label in REASONS
    )
    names = dict(session.execute(select(m.Player.id, m.Player.name)).all())
    rows: list[list[Any]] = []
    if reason in {k for k, _ in REASONS[:5]} or reason is None:
        q = (
            select(R, S.name, A.url)
            .join(S, S.id == R.source_id)
            .join(A, A.id == R.article_id)
            .order_by(R.created_at.desc(), R.id.desc())
            .limit(50)
        )
        if reason:
            q = q.where(R.reason == reason)
        for r, src, url in session.execute(q):
            rows.append(
                [
                    src,
                    _link(url, r.raw_payload_id),
                    r.quote or "",
                    f"{r.player_name or '?'} · {r.fixture_text or '–'}",
                    r.reason.replace("_", " "),
                    r.detail or "",
                ]
            )
    if reason in ("held", "withdrawn"):
        q = (
            select(C, S.name, A.url)
            .join(S, S.id == C.source_id)
            .join(A, A.id == C.article_id)
            .where(C.status == reason)
            .order_by(C.created_at.desc(), C.id.desc())
            .limit(50)
        )
        for c, src, url in session.execute(q):
            why = c.hold_reason if reason == "held" else f"withdrawn {_t(c.withdrawn_at)}"
            rows.append(
                [
                    src,
                    _link(url, c.raw_payload_id),
                    c.quote,
                    f"{names.get(c.player_id, '?')} · fixture {c.fixture_id}",
                    reason,
                    why or "",
                ]
            )
    if reason == "extract_failed":
        q = (
            select(A, S.name)
            .join(S, S.id == A.source_id)
            .where(A.status == "extract_failed")
            .order_by(A.extracted_at.desc(), A.id.desc())
            .limit(50)
        )
        for a, src in session.execute(q):
            rows.append(
                [
                    src,
                    _link(a.url, a.raw_payload_id),
                    "",
                    "",
                    "extraction failed",
                    a.extract_error or "",
                ]
            )
    return (
        f'<p class="row">{links}</p>'
        + _table(
            ["Source", "Article", "Quote", "Proposed player · match", "Reason", "Detail"],
            rows,
            "Nothing to review.",
        )
        + '<p class="muted">Read-only: fixes go into the matching rules '
        "(ingest/parsers/availability.py) or <code>topscout news reextract</code>. Unmatched "
        'names sit next to the <a href="/admin?tab=availability">Availability</a> tab\'s '
        "unmatched list.</p>"
    )


def _link(url: str, payload_id: int | None) -> Markup:
    host = urlsplit(url).hostname or url
    path = urlsplit(url).path[-40:]
    version = f" · payload #{payload_id}" if payload_id else ""
    return Markup(
        f'<a href="{escape(url)}" rel="noopener noreferrer">{escape(host)}{escape(path)}</a>'
        f'<span class="muted">{escape(version)}</span>'
    )


# --- a source's page --------------------------------------------------------------------------

FIELDS = (
    "name",
    "base_url",
    "kind",
    "coverage",
    "discovery",
    "discovery_url",
    "interval_min",
    "hosts",
    "link_pattern",
    "notes",
)


def _league_clubs(session: Session, now: datetime) -> list[m.Club]:
    season = _season(session, now)
    stmt = select(m.Club).order_by(m.Club.name)
    if season is not None:
        ids = select(m.Fixture.home_club_id).where(m.Fixture.season_id == season.id)
        stmt = stmt.where(m.Club.id.in_(ids))
    return list(session.scalars(stmt))


def _values(session: Session, src: m.NewsSource | None) -> dict[str, Any]:
    if src is None:
        return {"kind": "club_blog", "discovery": "rss", "interval_min": "45", "clubs": set()}
    clubs = set(
        session.scalars(
            select(m.NewsSourceClub.club_id).where(m.NewsSourceClub.source_id == src.id)
        )
    )
    return {
        "name": src.name,
        "base_url": src.base_url,
        "kind": src.kind,
        "coverage": "clubs" if clubs else "general",
        "discovery": src.discovery,
        "discovery_url": src.discovery_url,
        "interval_min": str(src.interval_min),
        "hosts": ", ".join(src.hosts or []),
        "link_pattern": src.link_pattern or "",
        "notes": src.notes or "",
        "clubs": clubs,
    }


def _on(checked: bool) -> str:
    return " checked" if checked else ""


def _err(errors: dict[str, str], field: str) -> str:
    return f' <span class="pill bad">{escape(errors[field])}</span>' if field in errors else ""


def _source_form(
    session: Session, now: datetime, sid: str, v: dict[str, Any], errors: dict[str, str]
) -> str:
    def text(field: str, label: str, *, required=True, hint="") -> str:
        req = " required" if required else ""
        hint = f' <span class="muted">{escape(hint)}</span>' if hint else ""
        return (
            f'<p class="row"><label for="f-{field}">{escape(label)}</label>'
            f'<input id="f-{field}" name="{field}" value="{escape(str(v.get(field, "")))}"{req}>'
            f"{_err(errors, field)}{hint}</p>"
        )

    def choose(field: str, label: str, options: dict[str, str]) -> str:
        opts = "".join(
            f'<option value="{k}"{" selected" if v.get(field) == k else ""}>{escape(t)}</option>'
            for k, t in options.items()
        )
        return (
            f'<p class="row"><label for="f-{field}">{escape(label)}</label>'
            f'<select id="f-{field}" name="{field}">{opts}</select>{_err(errors, field)}</p>'
        )

    clubs = "".join(
        f'<label><input type="checkbox" name="club" value="{c.id}"'
        f"{' checked' if c.id in v.get('clubs', set()) else ''}> {escape(c.name)}</label>"
        for c in _league_clubs(session, now)
    )
    cover = v.get("coverage")
    coverage = (
        "<fieldset><legend>Coverage</legend>"
        f'<label><input type="radio" name="coverage" value="general"{_on(cover == "general")}'
        "> General (all clubs)</label> "
        f'<label><input type="radio" name="coverage" value="clubs"{_on(cover == "clubs")}'
        f"> Selected clubs</label>{_err(errors, 'coverage')}"
        f'<div class="row">{clubs}</div>{_err(errors, "clubs")}</fieldset>'
    )
    return (
        f'<form method="post" action="/admin/news/source/{escape(sid)}">'
        "<h3>Identity</h3>"
        + text("name", "Name")
        + text("base_url", "Base URL", hint="https://www.1908.nl")
        + choose("kind", "Kind", KIND_LABEL)
        + coverage
        + "<h3>Discovery</h3>"
        + choose(
            "discovery",
            "Method",
            {"rss": "RSS or Atom", "sitemap": "Sitemap", "listing": "Listing page"},
        )
        + text("discovery_url", "Discovery URL")
        + text("interval_min", "Interval (minutes)", hint="30-60 is polite; 15 at least")
        + text(
            "hosts", "Other hosts", required=False, hint="where its articles live, comma-separated"
        )
        + text(
            "link_pattern",
            "Article links match",
            required=False,
            hint="a regular expression, for listing pages",
        )
        + "<h3>Notes</h3>"
        + '<p class="row"><textarea name="notes" rows="3" style="flex:1" aria-label="Notes">'
        + f"{escape(str(v.get('notes', '')))}</textarea></p>"
        + '<p><button class="primary">Save</button></p></form>'
    )


def _validate(session: Session, form: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    v = {f: (form.get(f) or "").strip() for f in FIELDS}
    v["clubs"] = {int(c) for c in form.get("club", []) if str(c).isdigit()}
    errors: dict[str, str] = {}
    if not v["name"] or len(v["name"]) > 128:
        errors["name"] = "required, at most 128 characters"
    base = urlsplit(v["base_url"])
    if base.scheme != "https" or not base.hostname:
        errors["base_url"] = "an https:// address"
    if v["kind"] not in KIND_LABEL:
        errors["kind"] = "choose a kind"
    if v["coverage"] not in ("general", "clubs"):
        errors["coverage"] = "choose General or Selected clubs"
    elif v["coverage"] == "clubs" and not v["clubs"]:
        errors["clubs"] = "tick at least one club"
    if v["discovery"] not in m.NEWS_DISCOVERY:
        errors["discovery"] = "choose a method"
    hosts = [h.strip().lower() for h in v["hosts"].split(",") if h.strip()]
    if "base_url" not in errors:
        try:
            fetch.check_url(v["discovery_url"], fetch.allowed_hosts(v["base_url"], hosts))
        except fetch.Refused as exc:
            errors["discovery_url"] = str(exc)
    if not v["interval_min"].isdigit() or not 15 <= int(v["interval_min"]) <= 1440:
        errors["interval_min"] = "a whole number of minutes, 15 to 1440"
    if v["link_pattern"]:
        try:
            re.compile(v["link_pattern"])
        except re.error as exc:
            errors["link_pattern"] = f"not a regular expression: {exc}"
    v["hosts_list"] = hosts
    return v, errors


def _save(session: Session, src: m.NewsSource | None, v: dict[str, Any], now: datetime):
    if src is None:
        src = m.NewsSource(created_at=now, updated_at=now, enabled=False, revision=1)
        session.add(src)
    else:
        news.bump(src, now)
    src.name, src.base_url, src.kind = v["name"], v["base_url"].rstrip("/"), v["kind"]
    src.discovery, src.discovery_url = v["discovery"], v["discovery_url"]
    src.interval_min, src.hosts = int(v["interval_min"]), v["hosts_list"]
    src.link_pattern, src.notes = v["link_pattern"] or None, v["notes"] or None
    session.flush()
    session.execute(m.NewsSourceClub.__table__.delete().where(m.NewsSourceClub.source_id == src.id))
    if v["coverage"] == "clubs":
        session.add_all(m.NewsSourceClub(source_id=src.id, club_id=c) for c in sorted(v["clubs"]))
    session.flush()
    return src


def _job_line(result: dict | None, revision: int, what: str) -> str:
    if not result:
        return ""
    if result.get("done_at") is None:
        queued = datetime.fromisoformat(result["queued_at"])
        return f'<p class="muted">{escape(what)} queued since {escape(_t(queued))}.</p>'
    done = datetime.fromisoformat(result["done_at"])
    old = (
        ' <span class="pill warning">for an older version of this source</span>'
        if result.get("revision") != revision
        else ""
    )
    if what == "Test discovery":
        body = (
            f"error: {escape(result['error'])}"
            if result.get("error")
            else f"{result.get('links') or 0} links"
        )
    else:
        body = escape(result.get("outcome", "?"))
        if result.get("reason"):
            body += f": {escape(result['reason'])}"
    return f"<p>{escape(what)}: {body} · {escape(_t(done))}{old}</p>"


def _evidence(rows_by_window: dict[str, list[dict]], source_id: int) -> str:
    out = []
    for window in audit.WINDOWS:
        r = next((x for x in rows_by_window.get(window, []) if x["source_id"] == source_id), None)
        if r is None:
            continue
        brier = f"{r['brier']:.3f} (n={r['doubtful']})" if r["brier"] is not None else "–"
        out.append(
            [
                window,
                r["scored"],
                r["right"],
                r["wrong"],
                f"{r['gain']:+d}",
                r["informative"],
                r["first"],
                r["agreeing"],
                r["copies"],
                r["unknown_baseline"],
                r["no_injury_baseline"],
                brier,
                f"{r['warnings_right']}/{r['warnings_sent']}",
                r["clock_disagree"],
                r["pending"],
            ]
        )
    return _table(
        [
            "Window",
            "Scored",
            "Right",
            "Wrong",
            "Gain",
            "Informative",
            "First",
            "Agreeing",
            "Copies",
            "Unknown baseline",
            "No injury baseline",
            "Doubtful Brier",
            "Warnings right/sent",
            "Clocks disagree",
            "Waiting",
        ],
        out,
        "Nothing scored yet.",
    )


def _source_page(
    sid: str, *, values=None, errors=None, notice: str = "", status: int = 200
) -> HTMLResponse:
    now = datetime.now(UTC)
    with session_scope() as session:
        src = session.get(m.NewsSource, int(sid)) if sid.isdigit() else None
        if sid != "new" and src is None:
            raise HTTPException(404)
        v = values if values is not None else _values(session, src)
        sections = [
            (
                "New source" if src is None else src.name,
                notice + _source_form(session, now, sid, v, errors or {}),
            ),
        ]
        if src is not None:
            path = f"/admin/news/source/{src.id}"
            rows = boards(session, now)
            proposed = proposals(rows, [src]).get(src.id)
            collect = (
                f"<p>Collection: {_collection(src)}</p>"
                + '<div class="actions">'
                + (
                    _form(f"{path}/pause", "Pause")
                    if src.enabled
                    else _form(f"{path}/resume", "Resume")
                )
                + "</div>"
                + _job_line(src.resume_result, src.revision, "Resume")
                + "<p>"
                + _form(f"{path}/test", "Test discovery")
                + "</p>"
                + _job_line(src.test_result, src.revision, "Test discovery")
                + (
                    f'<p class="muted">Last discovery {escape(_t(src.last_discovery_at))}: '
                    f"{src.last_discovery_links or 0} links.</p>"
                    if src.last_discovery_at
                    else ""
                )
                + (
                    f'<p class="pill bad">{escape(src.discovery_error[:300])}</p>'
                    if src.discovery_error
                    else ""
                )
            )
            owner = (
                f"<p>Set by owner {escape(_t(src.trust_set_by_owner_at))} · "
                + _form(f"{path}/trust/clear", "Clear")
                + "</p>"
                if src.trust_set_by_owner_at
                else ""
            )
            proposal = ""
            if proposed is not None:
                value, fingerprint = proposed
                fields = (
                    f'<input type="hidden" name="proposed" value="{escape(value)}">'
                    f'<input type="hidden" name="fingerprint" value="{escape(fingerprint)}">'
                )
                proposal = (
                    f'<p><span class="pill warning">proposed: {escape(value)}</span> '
                    f'<span class="muted">{escape(fingerprint.split(":", 1)[1])}</span></p>'
                    f'<div class="actions"><form method="post" action="{path}/proposal">{fields}'
                    '<input type="hidden" name="action" value="accept"><button class="primary">'
                    f'Accept</button></form><form method="post" action="{path}/proposal">{fields}'
                    '<input type="hidden" name="action" value="keep"><button>Keep</button></form>'
                    "</div>"
                )
            elif settings().news_trust_min_claims is None:
                proposal = '<p class="muted">No criteria set: the rule proposes nothing.</p>'
            drop = (
                "Its reports leave the feed and it is no longer fetched; its history stays "
                "on the leaderboard."
            )
            trust = (
                f'<p id="trust">Trust: <b>{escape(src.trust)}</b></p>{owner}{proposal}'
                '<div class="actions">'
                + "".join(
                    _trust_button(path, t, src.trust, drop if t == "dropped" else None)
                    for t in m.NEWS_TRUST
                )
                + "</div>"
            )
            sections += [
                ("Collection", collect),
                ("Trust", trust),
                (
                    "Evidence",
                    _evidence(rows, src.id)
                    + f'<p class="muted">Earliness clock: {escape(audit.EARLINESS_CLOCK)}.</p>',
                ),
            ]
        nav = _nav(session, "news")
    return _shell("News source", nav, sections, now, status)


def _trust_button(path: str, value: str, current: str, confirm: str | None) -> str:
    if value == current:
        return ""
    kind = "danger" if value == "dropped" else ""
    label = {"watch": "Watch", "trusted": "Trust", "dropped": "Drop"}[value]
    ask = f' onsubmit="return confirm({escape(json.dumps(confirm))})"' if confirm else ""
    return (
        f'<form method="post" action="{path}/trust"{ask}>'
        f'<input type="hidden" name="trust" value="{value}">'
        f'<button class="{kind}">{label}</button></form>'
    )


def _back(source_id: int, code: str) -> RedirectResponse:
    return RedirectResponse(f"/admin/news/source/{source_id}?done={quote(code)}", status_code=303)


@router.get("/admin/news/source/{sid}", response_class=HTMLResponse, include_in_schema=False)
def source_page(sid: str, request: Request, done: str | None = None) -> HTMLResponse:
    if not allowed_host(request):
        raise HTTPException(404)
    if sid != "new" and not sid.isdigit():
        raise HTTPException(404)
    notice = _notice(escape(DONE[done])) if done in DONE else ""
    return _source_page(sid, notice=notice)


async def _form_lists(request: Request) -> dict[str, Any]:
    """Like `_form_body`, keeping repeated fields (the club checkboxes) as lists."""
    _guard(request)
    body = (await request.body())[:16384].decode("utf-8", "replace")
    parsed = parse_qs(body)
    return {k: (v if k == "club" else v[0]) for k, v in parsed.items()}


@router.post("/admin/news/source/{sid}", include_in_schema=False)
async def save_source(sid: str, request: Request) -> Any:
    form = await _form_lists(request)
    if sid != "new" and not sid.isdigit():
        raise HTTPException(404)

    def save() -> Any:
        now = datetime.now(UTC)
        with session_scope() as session:
            src = session.get(m.NewsSource, int(sid)) if sid.isdigit() else None
            if sid.isdigit() and src is None:
                raise HTTPException(404)
            values, errors = _validate(session, form)
            if errors:
                session.rollback()
                bad = _notice("Not saved: fix the fields marked below.", ok=False)
                return values, errors, bad
            src = _save(session, src, values, now)
            return src.id, None, "created" if sid == "new" else "saved"

    a, errors, code = await run_in_threadpool(save)
    if errors:
        return await run_in_threadpool(
            lambda: _source_page(sid, values=a, errors=errors, notice=code, status=400)
        )
    return _back(a, code)


def _act(request: Request, sid: int, act) -> Any:
    _guard(request)
    now = datetime.now(UTC)
    with session_scope() as session:
        src = session.get(m.NewsSource, sid)
        if src is None:
            raise HTTPException(404)
        code = act(session, src, now)
    return _back(sid, code)


@router.post("/admin/news/source/{sid}/test", include_in_schema=False)
def test_source(sid: int, request: Request) -> Any:
    def act(session: Session, src: m.NewsSource, now: datetime) -> str:
        args = {"source_id": src.id, "revision": src.revision}
        if not jobs.queued(session, "news_test_discovery", args):
            jobs.defer(session, "news", "news_test_discovery", args, lock="news")
        src.test_result = {"revision": src.revision, "queued_at": now.isoformat()}
        return "test-queued"

    return _act(request, sid, act)


@router.post("/admin/news/source/{sid}/pause", include_in_schema=False)
def pause_source(sid: int, request: Request) -> Any:
    def act(session: Session, src: m.NewsSource, now: datetime) -> str:
        src.enabled, src.paused_reason, src.paused_at = False, "owner", now
        src.resume_requested_at = None
        news.bump(src, now)
        return "paused"

    return _act(request, sid, act)


@router.post("/admin/news/source/{sid}/resume", include_in_schema=False)
def resume_source(sid: int, request: Request) -> Any:
    def act(session: Session, src: m.NewsSource, now: datetime) -> str:
        news.bump(src, now)
        src.resume_requested_at = now
        args = {"source_id": src.id, "revision": src.revision}
        jobs.defer(session, "news", "news_resume", args, lock="news")
        src.resume_result = {"revision": src.revision, "queued_at": now.isoformat()}
        return "resume-queued"

    return _act(request, sid, act)


@router.post("/admin/news/source/{sid}/trust", include_in_schema=False)
async def set_trust(sid: int, request: Request) -> Any:
    form = await _form_body(request)
    value = form.get("trust", "")
    if value not in m.NEWS_TRUST:
        raise HTTPException(400, "unknown trust state")

    def act(session: Session, src: m.NewsSource, now: datetime) -> str:
        src.trust, src.trust_set_by_owner_at = value, now
        news.bump(src, now)
        return "trust-set"

    return await run_in_threadpool(_act, request, sid, act)


@router.post("/admin/news/source/{sid}/trust/clear", include_in_schema=False)
def clear_trust(sid: int, request: Request) -> Any:
    def act(session: Session, src: m.NewsSource, now: datetime) -> str:
        src.trust_set_by_owner_at = None
        news.bump(src, now)
        return "trust-cleared"

    return _act(request, sid, act)


@router.post("/admin/news/source/{sid}/proposal", include_in_schema=False)
async def answer_proposal(sid: int, request: Request) -> Any:
    form = await _form_body(request)

    def answer() -> Any:
        now = datetime.now(UTC)
        with session_scope() as session:
            src = session.get(m.NewsSource, sid)
            if src is None:
                raise HTTPException(404)
            current = proposals(boards(session, now), [src]).get(src.id)
            if current is None or current[1] != form.get("fingerprint"):
                return None  # changed by the rule, or already answered (a double click)
            if form.get("action") == "accept":
                src.trust = current[0]
                code = "accepted"
            else:
                src.trust_set_by_owner_at = now
                code = "kept"
            news.bump(src, now)
            return code

    code = await run_in_threadpool(answer)
    if code is None:
        refused = _notice(
            "That proposal changed or was already answered since the page loaded: nothing "
            "was applied. Here is the current state.",
            ok=False,
        )
        return await run_in_threadpool(lambda: _source_page(str(sid), notice=refused, status=409))
    return _back(sid, code)
