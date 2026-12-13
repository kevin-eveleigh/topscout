"""The news layer's pipeline (slice 7, docs/designs/news-layer.md).

Sources the owner curates are discovered on a schedule (RSS, sitemap or a listing
page), their articles fetched through the URL guard (`ingest.sources.news`) at
discovery and once more six hours later, stored raw and parsed deterministically
(`ingest.parsers.news`). Reading an article into claims is a separate step with its own
cache, so a reparse never calls the LLM (R2); the claim rules live in `news_claims`.

Everything here is off while `TOPSCOUT_NEWS_ENABLED` is (R6).
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from topscout.core import alerts
from topscout.core import models as m
from topscout.ingest import news_claims, news_llm, service
from topscout.ingest.resolve import normalize
from topscout.ingest.sources import article as reader
from topscout.ingest.sources import news as fetch
from topscout.ingest.sources.base import FetchError, NotFound
from topscout.settings import settings

log = logging.getLogger(__name__)

# A robots.txt that answered nothing (5xx, down) is asked again after this, not 24 h.
ROBOTS_RETRY = timedelta(hours=1)


def enabled() -> bool:
    return settings().news_enabled


def hosts_of(source: m.NewsSource) -> frozenset[str]:
    return fetch.allowed_hosts(source.base_url, source.hosts or [])


def bump(source: m.NewsSource, now: datetime) -> None:
    """Every edit, pause, resume and trust change: queued jobs for the old revision are
    no longer applied (R28)."""
    source.revision += 1
    source.updated_at = now


# --- robots.txt, cached 24 hours per host --------------------------------------------------------


def robots(
    session: Session,
    url: str,
    hosts: frozenset[str],
    http: httpx.Client,
    now: datetime,
    *,
    resolver: fetch.Resolver = fetch.resolve,
) -> str:
    """May we fetch `url`? `allow`, `disallow` or `unavailable` (don't fetch now)."""
    host = (urlsplit(url).hostname or "").lower()
    row = session.get(m.NewsRobots, host)
    fresh = row is not None and now - row.fetched_at < (
        fetch.ROBOTS_TTL if row.status is not None and row.status < 500 else ROBOTS_RETRY
    )
    if not fresh:
        status, body, error = fetch.fetch_robots(host, hosts, http, resolver=resolver)
        if row is None:
            row = m.NewsRobots(host=host, fetched_at=now)
            session.add(row)
        if status is None or status >= 500:
            # No answer: keep a body we had (RFC 9309 allows a cached copy), ask again soon.
            row.error = error
            if row.status is None or row.status >= 500 or now - row.fetched_at > timedelta(days=7):
                row.status, row.body, row.fetched_at = status, None, now
        else:
            row.status, row.body, row.error, row.fetched_at = status, body, None, now
        session.flush()
    return fetch.robots_verdict(row.status, row.body, url)


def pause_for_robots(session: Session, source: m.NewsSource, url: str, now: datetime) -> None:
    """A disallow pauses the source (no verdict on its quality) and tells the owner."""
    if source.enabled or source.paused_reason != "robots":
        source.enabled, source.paused_reason, source.paused_at = False, "robots", now
        source.resume_requested_at = None
        bump(source, now)
    alerts.raise_alert(
        session,
        "news_robots",
        f"source:{source.id}",
        f"{source.name}: robots.txt disallows {url[:200]}; collection is paused",
        severity="info",
        details={"source_id": source.id, "url": url},
        now=now,
    )


# --- discovery ---------------------------------------------------------------------------------

BUSY_WINDOW = timedelta(hours=48)
BUSY_MIN_INTERVAL = timedelta(minutes=20)
PACE_S = 3.0  # between two requests to one host


class Pacer:
    """At most one request per host every few seconds, across a worker's run."""

    def __init__(self, sleep=time.sleep, clock=time.monotonic):
        self.sleep, self.clock, self.last = sleep, clock, {}

    def wait(self, url: str) -> None:
        host = urlsplit(url).hostname or ""
        if host in self.last:
            gap = PACE_S - (self.clock() - self.last[host])
            if gap > 0:
                self.sleep(gap)
        self.last[host] = self.clock()


def busy(session: Session, now: datetime) -> bool:
    """The last 48 hours before a deadline, or a match day: sources are asked a bit more
    often then (premise 7)."""
    soon = session.scalar(
        select(func.count())
        .select_from(m.Round)
        .where(m.Round.deadline_at > now, m.Round.deadline_at <= now + BUSY_WINDOW)
    )
    day = now.astimezone(reader.AMS).date()
    start = datetime.combine(day, datetime.min.time(), tzinfo=reader.AMS)
    today = session.scalar(
        select(func.count())
        .select_from(m.Fixture)
        .where(m.Fixture.kickoff_at >= start, m.Fixture.kickoff_at < start + timedelta(days=1))
    )
    return bool(soon or today)


def interval(source: m.NewsSource, is_busy: bool) -> timedelta:
    base = timedelta(minutes=source.interval_min)
    return max(BUSY_MIN_INTERVAL, base * 2 / 3) if is_busy else base


def collecting():
    """Sources whose news is collected: enabled and not dropped."""
    return (m.NewsSource.enabled.is_(True)) & (m.NewsSource.trust != "dropped")


def due_sources(session: Session, now: datetime) -> list[m.NewsSource]:
    is_busy = busy(session, now)
    sources = session.scalars(select(m.NewsSource).where(collecting()).order_by(m.NewsSource.id))
    return [
        s
        for s in sources
        if s.last_discovery_attempt_at is None
        or now - s.last_discovery_attempt_at >= interval(s, is_busy)
    ]


def _discovery_failed(source: m.NewsSource, error: str, now: datetime) -> dict:
    source.discovery_error = error[:2000]
    source.discovery_failing_since = source.discovery_failing_since or now
    return {"source": source.id, "error": error}


def discover(
    session: Session,
    source: m.NewsSource,
    http: httpx.Client,
    now: datetime,
    *,
    pacer: Pacer | None = None,
    resolver: fetch.Resolver = fetch.resolve,
) -> dict:
    """Fetch a source's feed, sitemap or listing through the guard, store it raw and parse
    it into due articles. The scheduled run and "Test discovery" (R20) both come here."""
    url = source.discovery_url
    hosts = hosts_of(source)
    source.last_discovery_attempt_at = now
    try:
        fetch.check_url(url, hosts)
    except fetch.Refused as exc:
        return _discovery_failed(source, str(exc), now)
    verdict = robots(session, url, hosts, http, now, resolver=resolver)
    if verdict == "disallow":
        pause_for_robots(session, source, url, now)
        return _discovery_failed(source, "robots.txt disallows the discovery URL", now)
    if verdict == "unavailable":
        return _discovery_failed(source, "robots.txt did not answer; trying again later", now)
    (pacer or Pacer()).wait(url)
    try:
        fetched = fetch.fetch(fetch.listing(source.id, url), hosts, http, resolver=resolver)
    except FetchError as exc:
        return _discovery_failed(source, str(exc), now)
    stored = service.store(session, fetched, "worker")
    report = service.parse(session, stored.raw_payload_id) if stored.needs_parse else None
    raw = session.get(m.RawPayload, stored.raw_payload_id)
    if raw.parse_error:
        return _discovery_failed(source, raw.parse_error, now)
    if report is not None:
        source.last_discovery_links = report.counts.get("links", 0)
    source.last_discovery_at = now
    source.discovery_error = source.discovery_failing_since = None
    return {
        "source": source.id,
        "links": source.last_discovery_links,
        "new_articles": report.counts.get("new_articles", 0) if report else 0,
        "raw_payload_id": stored.raw_payload_id,
    }


def test_discovery(
    session: Session, source_id: int, revision: int, http: httpx.Client, now: datetime, **kw
) -> dict | None:
    """The admin's "Test discovery" job (R20): the scheduled discovery, once, for one
    source, its result kept with the revision it tested (R28)."""
    source = session.get(m.NewsSource, source_id)
    if source is None:
        return None
    result = discover(session, source, http, now, **kw)
    source.test_result = {
        **(source.test_result or {}),
        "revision": revision,
        "done_at": now.isoformat(),
        "links": result.get("links"),
        "error": result.get("error"),
    }
    return result


def resume(
    session: Session, source_id: int, revision: int, http: httpx.Client, now: datetime, **kw
) -> str:
    """The admin's Resume job (R20, R28): robots.txt is checked again first; the result
    applies only if nothing changed since the owner pressed Resume."""
    source = session.get(m.NewsSource, source_id)
    if source is None:
        return "gone"
    record = {**(source.resume_result or {}), "revision": revision, "done_at": now.isoformat()}
    if source.revision != revision or source.resume_requested_at is None:
        source.resume_result = {**record, "outcome": "superseded"}
        return "superseded"
    verdict = robots(session, source.discovery_url, hosts_of(source), http, now, **kw)
    if verdict != "allow":
        reason = (
            "robots.txt still disallows the discovery URL"
            if verdict == "disallow"
            else "robots.txt did not answer"
        )
        source.resume_requested_at = None
        bump(source, now)
        # The result belongs to the revision it produced, so it isn't shown as stale.
        source.resume_result = {**record, "revision": source.revision, "outcome": "refused",
                                "reason": reason}  # fmt: skip
        return "refused"
    source.enabled, source.paused_reason, source.paused_at = True, None, None
    source.resume_requested_at = None
    bump(source, now)
    source.resume_result = {**record, "revision": source.revision, "outcome": "resumed"}
    alerts.resolve(session, "news_robots", f"source:{source.id}", now=now)
    return "resumed"


# --- article fetching: at discovery and once more six hours later (R4) -------------------------

REFETCH_AFTER = timedelta(hours=6)
RETRY_AFTER = timedelta(minutes=30)
GIVE_UP_AFTER = timedelta(hours=24)
FETCH_PER_RUN = 30


def due_articles(session: Session, now: datetime, limit: int = FETCH_PER_RUN):
    return session.scalars(
        select(m.NewsArticle)
        .join(m.NewsSource, m.NewsSource.id == m.NewsArticle.source_id)
        .where(collecting(), m.NewsArticle.next_fetch_at <= now)
        .order_by(m.NewsArticle.next_fetch_at, m.NewsArticle.id)
        .limit(limit)
    ).all()


def _fetch_later(art: m.NewsArticle, error: str, now: datetime, *, gone: bool = False) -> str:
    """Try again in half an hour, for a day; a 404 (or a day of failures) ends it."""
    art.fetch_error = error[:2000]
    if gone or now - art.discovered_at >= GIVE_UP_AFTER:
        art.next_fetch_at = None
        if not art.fetches:
            art.status = "fetch_failed"
        return "failed"
    art.next_fetch_at = now + RETRY_AFTER
    return "later"


def fetch_article(
    session: Session,
    art: m.NewsArticle,
    http: httpx.Client,
    now: datetime,
    *,
    pacer: Pacer | None = None,
    resolver: fetch.Resolver = fetch.resolve,
) -> str:
    source = session.get(m.NewsSource, art.source_id)
    hosts = hosts_of(source)
    try:
        parts = fetch.check_url(art.url, hosts)
        fetch.checked_address(parts.hostname or "", resolver)
    except fetch.Refused as exc:
        art.status, art.fetch_error, art.next_fetch_at = "fetch_failed", str(exc)[:2000], None
        return "refused"
    except FetchError as exc:  # no DNS answer
        return _fetch_later(art, str(exc), now)
    verdict = robots(session, art.url, hosts, http, now, resolver=resolver)
    if verdict == "disallow":
        pause_for_robots(session, source, art.url, now)
        return "robots"
    if verdict == "unavailable":
        return _fetch_later(art, "robots.txt did not answer", now)
    (pacer or Pacer()).wait(art.url)
    try:
        fetched = fetch.fetch(
            fetch.article(source.id, art.id, art.url), hosts, http, resolver=resolver
        )
    except fetch.Refused as exc:
        art.status, art.fetch_error, art.next_fetch_at = "fetch_failed", str(exc)[:2000], None
        return "refused"
    except FetchError as exc:
        return _fetch_later(art, str(exc), now, gone=isinstance(exc, NotFound))
    stored = service.store(session, fetched, "worker")
    if stored.needs_parse:
        service.parse(session, stored.raw_payload_id)
    session.refresh(art)
    art.fetches += 1
    art.last_fetched_at, art.fetch_error = fetched.fetched_at, None
    first = art.first_seen_at or fetched.fetched_at
    art.next_fetch_at = first + REFETCH_AFTER if art.fetches == 1 else None
    return "new" if stored.created else "same"


# --- reading articles into claims ----------------------------------------------------------------

EXTRACT_PER_RUN = 20
CATCH_UP = timedelta(days=5)  # older waiting articles stay unread (the cost rule)
WAITING = ("waiting_key", "waiting_eval", "waiting_budget")
KEYWORDS = {
    "blessure", "geblesseerd", "blessures", "training", "traint", "trainen", "apart",
    "onzeker", "twijfel", "twijfelgeval", "opstelling", "basis", "basisplaats", "basisplek",
    "bank", "wissel", "wisselspeler", "selectie", "wedstrijdselectie", "ontbreekt",
    "ontbreken", "ziek", "geschorst", "schorsing", "fit", "rentree", "terug",
    "persconferentie", "rust", "afwezig", "inzetbaar", "uitgevallen", "hamstring", "knie",
    "enkel", "kuit", "lies", "liesblessure", "kaart", "kaarten",
}  # fmt: skip
GOLDEN = Path(__file__).with_name("news_golden") / "labels.json"


def extractor_version(model: str | None = None) -> str:
    return f"{news_llm.PROMPT_VERSION}/{model or settings().news_model}"


def labels() -> tuple[dict[str, Any], str]:
    body = GOLDEN.read_bytes()
    return json.loads(body), hashlib.sha256(body).hexdigest()


def latest_eval(session: Session, model: str | None = None) -> m.NewsEvalRun | None:
    """The latest eval for the current prompt version, model and golden labels (R17, R26)."""
    _, labels_hash = labels()
    return session.scalar(
        select(m.NewsEvalRun)
        .where(
            m.NewsEvalRun.prompt_version == news_llm.PROMPT_VERSION,
            m.NewsEvalRun.model == (model or settings().news_model),
            m.NewsEvalRun.labels_hash == labels_hash,
        )
        .order_by(m.NewsEvalRun.run_at.desc(), m.NewsEvalRun.id.desc())
        .limit(1)
    )


def month_start(now: datetime) -> datetime:
    return now.astimezone(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def spend(session: Session, now: datetime) -> Decimal:
    """LLM spend this calendar month (UTC), live and eval calls alike."""
    total = session.scalar(
        select(func.coalesce(func.sum(m.NewsExtraction.cost_usd), 0)).where(
            m.NewsExtraction.created_at >= month_start(now)
        )
    )
    return Decimal(total)


def check_budget(session: Session, now: datetime, *, alert: bool = True) -> bool:
    """True while there is budget left. Raises the owner alert at 80% and at 100%."""
    cap = Decimal(str(settings().news_monthly_cap_usd))
    used = spend(session, now)
    share = used / cap if cap > 0 else Decimal(1)
    if not alert:
        return share < 1
    if share >= 1:
        alerts.raise_alert(
            session, "news_budget", "month",
            f"News LLM spend ${used:.2f} reached the ${cap:.2f} monthly cap: extraction "
            "stopped until next month or a higher TOPSCOUT_NEWS_MONTHLY_CAP_USD",
            severity="warning", details={"spend": str(used), "cap": str(cap)}, now=now,
        )  # fmt: skip
        return False
    if share >= Decimal("0.8"):
        alerts.raise_alert(
            session, "news_budget", "month",
            f"News LLM spend ${used:.2f} is {share:.0%} of the ${cap:.2f} monthly cap",
            severity="info", details={"spend": str(used), "cap": str(cap)}, now=now,
        )  # fmt: skip
    else:
        alerts.resolve(session, "news_budget", "month", now=now)
    return True


def blocked(session: Session, now: datetime, *, alert: bool = True) -> str | None:
    """Why live extraction can't run now: waiting_key, waiting_eval or waiting_budget.
    `alert=False` only reads (the screens), the worker also raises the budget alerts."""
    if not settings().anthropic_api_key:
        return "waiting_key"
    run = latest_eval(session)
    if run is None or not run.passed:
        return "waiting_eval"
    if not check_budget(session, now, alert=alert):
        return "waiting_budget"
    return None


def source_clubs(session: Session, source_id: int) -> list[int]:
    return list(
        session.scalars(
            select(m.NewsSourceClub.club_id)
            .where(m.NewsSourceClub.source_id == source_id)
            .order_by(m.NewsSourceClub.club_id)
        )
    )


def version_of(session: Session, art: m.NewsArticle, raw: m.RawPayload) -> news_claims.Version:
    parsed = reader.extract(raw.body)
    return news_claims.Version(
        article=art,
        source=session.get(m.NewsSource, art.source_id),
        source_clubs=source_clubs(session, art.source_id),
        raw=raw,
        text=parsed.text,
        links=parsed.links,
        first_seen=raw.fetched_at,
    )


def relevant(session: Session, v: news_claims.Version) -> bool:
    """The cheap filter before any LLM call: a lineup or injury word, or the surname of a
    market player of the source's clubs (any club for a general source)."""
    words = set(normalize(v.text).split())
    if words & KEYWORDS:
        return True
    L = m.MarketListing
    stmt = (
        select(m.Player.name)
        .join(L, L.player_id == m.Player.id)
        .where(L.valid_from <= v.first_seen, L.valid_to.is_(None) | (L.valid_to > v.first_seen))
    )
    if v.source_clubs:
        stmt = stmt.where(L.club_id.in_(v.source_clubs))
    surnames = {t[-1] for t in (normalize(n).split() for n in session.scalars(stmt)) if t}
    return bool(words & {s for s in surnames if len(s) >= 4})


def _extract_failed(session: Session, art: m.NewsArticle, error: str, now: datetime) -> None:
    """R5's alert: 3+ articles failed within an hour, or one source 3 times in a row."""
    art.status, art.extract_error, art.extracted_at = "extract_failed", error[:2000], now
    session.flush()
    recent = session.scalar(
        select(func.count())
        .select_from(m.NewsArticle)
        .where(
            m.NewsArticle.status == "extract_failed",
            m.NewsArticle.extracted_at >= now - timedelta(hours=1),
        )
    )
    if recent >= 3:
        alerts.raise_alert(
            session, "news_extract", "recent",
            f"{recent} news articles failed extraction in the last hour (latest: {error[:200]})",
            now=now,
        )  # fmt: skip
    last = session.scalars(
        select(m.NewsArticle.status)
        .where(
            m.NewsArticle.source_id == art.source_id,
            m.NewsArticle.status.in_(("extracted", "extract_failed", "irrelevant")),
            m.NewsArticle.extracted_at.is_not(None),
        )
        .order_by(m.NewsArticle.extracted_at.desc(), m.NewsArticle.id.desc())
        .limit(3)
    ).all()
    if len(last) == 3 and all(s == "extract_failed" for s in last):
        name = session.get(m.NewsSource, art.source_id).name
        alerts.raise_alert(
            session, "news_extract", f"source:{art.source_id}",
            f"{name}: the last 3 articles failed extraction (latest: {error[:200]})", now=now,
        )  # fmt: skip


def cached(session: Session, text_hash: str, model: str) -> m.NewsExtraction | None:
    return session.scalar(
        select(m.NewsExtraction).where(
            m.NewsExtraction.text_hash == text_hash,
            m.NewsExtraction.prompt_version == news_llm.PROMPT_VERSION,
            m.NewsExtraction.model == model,
            m.NewsExtraction.status == "ok",
        )
    )


def call(
    session: Session,
    api: news_llm.Client | None,
    v: news_claims.Version,
    model: str,
    now: datetime,
    *,
    purpose: str = "live",
    sleep=time.sleep,
) -> tuple[m.NewsExtraction, bool]:
    """The LLM's reading of one version's text: from the cache when this prompt and model
    read the same text before (no call, no cost), else one call recorded with its cost.
    Returns the row and whether it came from the cache."""
    text_hash = reader_hash(v.text)
    hit = cached(session, text_hash, model)
    if hit is not None:
        return hit, True
    if api is None:
        raise RuntimeError("no LLM client")
    clubs = [
        n for (n,) in session.execute(select(m.Club.name).where(m.Club.id.in_(v.source_clubs)))
    ]
    published_at = v.article.published_at
    message = news_llm.user_message(
        v.text,
        v.source.name,
        clubs,
        published_at.astimezone(reader.AMS).strftime("%A %d-%m-%Y %H:%M") if published_at else None,
    )
    out = news_llm.extract(api, model, message, sleep=sleep)
    row = m.NewsExtraction(
        text_hash=text_hash,
        prompt_version=news_llm.PROMPT_VERSION,
        model=model,
        purpose=purpose,
        status=out.status,
        result=out.result,
        stop_reason=out.stop_reason,
        error=out.error,
        input_tokens=out.input_tokens,
        output_tokens=out.output_tokens,
        cost_usd=out.cost(model),
        created_at=now,
    )
    session.add(row)
    session.flush()
    return row, False


def reader_hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def extract_article(
    session: Session,
    art: m.NewsArticle,
    api: news_llm.Client | None,
    now: datetime,
    *,
    model: str | None = None,
    sleep=time.sleep,
) -> str:
    """Read the article's latest version into claims (or mark it irrelevant or failed)."""
    model = model or settings().news_model
    raw = session.get(m.RawPayload, art.raw_payload_id)
    v = version_of(session, art, raw)
    art.extract_attempts += 1
    if not relevant(session, v):
        art.status, art.extracted_payload_id, art.extracted_at = "irrelevant", raw.id, now
        art.extractor_version = extractor_version(model)
        return "irrelevant"
    row, _ = call(session, api, v, model, now, sleep=sleep)
    if row.status != "ok":
        _extract_failed(session, art, row.error or "failed", now)
        return "failed"
    art.extractor_version = extractor_version(model)
    news_claims.apply(session, v, row, row.result or {"claims": []}, now)
    art.status, art.extracted_payload_id, art.extracted_at = "extracted", raw.id, now
    art.extract_error = None
    alerts.resolve(session, "news_extract", "recent", now=now)
    alerts.resolve(session, "news_extract", f"source:{art.source_id}", now=now)
    return "extracted"


def pending(session: Session, now: datetime, limit: int = EXTRACT_PER_RUN):
    """Articles whose latest version still has to be read, newest first; waiting ones
    only within the catch-up window."""
    A = m.NewsArticle
    return session.scalars(
        select(A)
        .join(m.NewsSource, m.NewsSource.id == A.source_id)
        .where(
            m.NewsSource.trust != "dropped",
            A.raw_payload_id.is_not(None),
            A.status.in_(("fetched", *WAITING)),
            A.first_seen_at >= now - CATCH_UP,
        )
        .order_by(A.first_seen_at.desc(), A.id.desc())
        .limit(limit)
    ).all()


def extract_pending(
    session: Session, now: datetime, *, api: news_llm.Client | None = None, sleep=time.sleep
) -> Counter:
    """The news worker's extraction step: the switch, the key, the eval gate and the
    budget first (R6, R17, the cost rule), then up to 20 articles."""
    counts: Counter = Counter()
    if not enabled():
        return counts
    todo = pending(session, now)
    reason = blocked(session, now)
    if reason == "waiting_key":
        alerts.raise_alert(
            session, "news_key", "anthropic",
            "News is on but TOPSCOUT_ANTHROPIC_API_KEY is not set: articles are collected, "
            "nothing is read", severity="info", now=now,
        )  # fmt: skip
    else:
        alerts.resolve(session, "news_key", "anthropic", now=now)
    if reason is not None:
        for art in todo:
            art.status = reason
        counts[reason] = len(todo)
        return counts
    api = api or news_llm.client(settings().anthropic_api_key)
    for art in todo:
        if not check_budget(session, now):
            art.status = "waiting_budget"
            counts["waiting_budget"] += 1
            continue
        counts[extract_article(session, art, api, now, sleep=sleep)] += 1
    return counts


# --- retention of the stored pages (2026-12-09) ------------------------------------------------

# News pages are stored whole (400-800 kB each, a few kB of it the article), about 300 MB
# a week: 80% of the database's growth. After this many days unseen a page's body is
# emptied; the row, its hashes, the article and its claims stay (owner, 2026-12-09).
KEEP_PAGES_DAYS = 30
# An article still to be read keeps its page, whatever its age.
UNREAD = ("pending", "fetched", *WAITING)


def prune_pages(
    session: Session, now: datetime, *, keep_days: int = KEEP_PAGES_DAYS, limit: int = 200
) -> tuple[int, int]:
    """Empty the bodies of up to `limit` news listing and article pages not seen for
    `keep_days`, except the golden set's articles (the eval reads them) and the current
    page of an article not read yet. Returns (pages pruned, bytes they held as stored)."""
    golden = [a["content_hash"] for a in labels()[0]["articles"]]
    unread = select(m.NewsArticle.raw_payload_id).where(
        m.NewsArticle.status.in_(UNREAD), m.NewsArticle.raw_payload_id.is_not(None)
    )
    R = m.RawPayload
    rows = session.execute(
        select(R.id, func.pg_column_size(R.body))
        .where(
            R.source.in_((fetch.LISTING, fetch.ARTICLE)),
            R.pruned_at.is_(None),
            func.coalesce(R.last_seen_at, R.fetched_at) < now - timedelta(days=keep_days),
            R.content_hash.not_in(golden),
            R.id.not_in(unread),
        )
        .order_by(R.id)
        .limit(limit)
    ).all()
    if rows:
        session.execute(
            update(R).where(R.id.in_([r[0] for r in rows])).values(body=b"", pruned_at=now)
        )
    return len(rows), sum(r[1] or 0 for r in rows)


# --- the golden-set eval (R7, R17, R26) and re-extraction (R2) -----------------------------------


def _version_for_hash(session: Session, content_hash: str):
    raw = session.scalar(
        select(m.RawPayload)
        .where(
            m.RawPayload.source == fetch.ARTICLE,
            m.RawPayload.content_hash == content_hash,
            m.RawPayload.pruned_at.is_(None),
        )
        .order_by(m.RawPayload.fetched_at)
        .limit(1)
    )
    if raw is None:
        return None
    art = session.get(m.NewsArticle, (raw.params or {}).get("article_id"))
    return version_of(session, art, raw) if art is not None else None


def score_article(accepted: list[news_claims.Accepted], expected: list[dict]) -> Counter:
    """One article's verdicts: each accepted claim is right (player and value labelled),
    a wrong value (the player is labelled with another value), a wrong player (the value
    is labelled for someone else) or spurious; labelled claims nobody found are missed."""
    c: Counter = Counter()
    want = {(int(e["player_id"]), e["value"]) for e in expected}
    players = {p for p, _ in want}
    values = {v for _, v in want}
    found = set()
    for a in accepted:
        key = (a.player_id, a.value)
        if key in want:
            c["right"] += 1
            found.add(key)
        elif a.player_id in players:
            c["wrong_value"] += 1
        elif a.value in values:
            c["wrong_player"] += 1
        else:
            c["spurious"] += 1
    c["missed"] += len(want - found)
    c["accepted"] += len(accepted)
    c["expected"] += len(want)
    return c


def run_eval(
    session: Session,
    api: news_llm.Client | None,
    now: datetime,
    *,
    model: str | None = None,
    sleep=time.sleep,
) -> m.NewsEvalRun:
    """`topscout news eval`: the golden set against the real API, on the box where the
    articles are stored. Passes at the owner's precision bar with no wrong-player claim,
    no failed call and every labelled article found."""
    model = model or settings().news_model
    data, labels_hash = labels()
    bar = Decimal(str(settings().news_eval_bar))
    total: Counter = Counter()
    lines = []
    cost = Decimal(0)
    for item in data.get("articles", []):
        v = _version_for_hash(session, item["content_hash"])
        if v is None:
            total["missing"] += 1
            lines.append(f"- MISSING {item.get('url', item['content_hash'][:12])}")
            continue
        row, hit = call(session, api, v, model, now, purpose="eval", sleep=sleep)
        if not hit:
            cost += row.cost_usd
        if row.status != "ok":
            total["failed"] += 1
            lines.append(f"- FAILED {v.article.url}: {row.error}")
            continue
        validator = news_claims.Validator(session, v)
        verdicts = [validator.check(p) for p in (row.result or {}).get("claims", [])]
        accepted = [a for a in verdicts if isinstance(a, news_claims.Accepted) and not a.hold]
        c = score_article(accepted, item.get("claims", []))
        total.update(c)
        total["articles"] += 1
        if c["wrong_value"] or c["wrong_player"] or c["spurious"] or c["missed"]:
            lines.append(
                f"- {v.article.url}: right {c['right']}, wrong value {c['wrong_value']}, "
                f"wrong player {c['wrong_player']}, spurious {c['spurious']}, "
                f"missed {c['missed']}"
            )
    precision = Decimal(total["right"]) / total["accepted"] if total["accepted"] else None
    passed = bool(
        total["articles"]
        and precision is not None
        and precision >= bar
        and not total["wrong_player"]
        and not total["failed"]
        and not total["missing"]
    )
    recall = total["right"] / total["expected"] if total["expected"] else None
    report = "\n".join(
        [
            f"# News eval {now:%Y-%m-%d %H:%M} UTC",
            "",
            f"Prompt {news_llm.PROMPT_VERSION}, model {model}, labels {labels_hash[:12]}, "
            f"bar {bar}.",
            "",
            f"- Articles: {total['articles']} read, {total['missing']} missing, "
            f"{total['failed']} failed",
            f"- Claims: {total['accepted']} accepted, {total['right']} right, "
            f"{total['wrong_value']} wrong value, {total['wrong_player']} wrong player, "
            f"{total['spurious']} spurious; {total['missed']} of {total['expected']} missed",
            f"- Precision: {precision:.3f}" if precision is not None else "- Precision: n/a",
            f"- Recall: {recall:.3f}" if recall is not None else "- Recall: n/a",
            f"- Cost: ${cost:.4f}",
            f"- Result: {'PASSED' if passed else 'FAILED'}",
            "",
            *lines,
        ]
    )
    run = m.NewsEvalRun(
        prompt_version=news_llm.PROMPT_VERSION,
        model=model,
        labels_hash=labels_hash,
        bar=bar,
        passed=passed,
        precision=precision.quantize(Decimal("0.0001")) if precision is not None else None,
        counts=dict(total),
        report=report + "\n",
        cost_usd=cost,
        run_at=now,
    )
    session.add(run)
    session.flush()
    return run


# Rough tokens per character of Dutch prose, for the estimate only.
CHARS_PER_TOKEN = 3.5
OUTPUT_ESTIMATE = 1_500


def reextract_candidates(session: Session, model: str | None = None) -> list[m.NewsArticle]:
    """Read articles whose claims came from another prompt version or model (R2):
    re-extraction is never needed for the current one. An article whose page was pruned
    keeps the claims it has."""
    current = extractor_version(model)
    return list(
        session.scalars(
            select(m.NewsArticle)
            .join(m.RawPayload, m.RawPayload.id == m.NewsArticle.raw_payload_id)
            .where(
                m.RawPayload.pruned_at.is_(None),
                m.NewsArticle.status.in_(("extracted", "irrelevant", "extract_failed")),
                m.NewsArticle.raw_payload_id.is_not(None),
                m.NewsArticle.extractor_version.is_distinct_from(current),
            )
            .order_by(m.NewsArticle.first_seen_at, m.NewsArticle.id)
        )
    )


def estimate(session: Session, articles: list[m.NewsArticle], model: str | None = None) -> Decimal:
    model = model or settings().news_model
    total = Decimal(0)
    for art in articles:
        body = session.get(m.RawPayload, art.raw_payload_id).body
        chars = len(news_llm.SYSTEM) + len(reader.extract(body).text)
        total += news_llm.price(model, int(chars / CHARS_PER_TOKEN), OUTPUT_ESTIMATE)
    return total
