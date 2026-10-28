"""The news layer's parsers (slice 7): deterministic, no LLM (R2).

- `news.listing`: a source's RSS or Atom feed, sitemap or listing page. Each article link
  on the source's own hosts (and matching its link pattern, if set) becomes a
  `news_article` row due for its first fetch. Parsing never fetches: the news worker
  fetches due articles (follow-ups only re-parse stored payloads).
- `news.article`: one stored version of an article page: its title, published time and
  body text (`ingest.sources.article`). An article's first-seen time is the
  `fetched_at` of its first stored version, never the time it was last seen again
  (`Context.observed_at`), so a re-fetch can't make old news look new (finding 3).

Reading an article into claims happens after this, in `ingest.news`.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.ingest.parsers.base import Context, ParseError, Parser, Report
from topscout.ingest.sources import article as reader
from topscout.ingest.sources import news

# A first discovery of a busy feed must not queue its whole archive: only recent posts,
# and a bounded number per payload (each one is fetched twice).
RECENT = timedelta(days=3)
PER_LISTING = 25
TRACKING = re.compile(r"^(utm_|fbclid$|gclid$|mc_)")


@dataclass(frozen=True)
class Entry:
    url: str
    title: str | None = None
    published_at: datetime | None = None


def canonical_url(url: str, base: str | None = None) -> str | None:
    """Absolute https URL without fragment or tracking parameters; None for anything
    that isn't a web link."""
    absolute = urljoin(base, url.strip()) if base else url.strip()
    parts = urlsplit(absolute)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if not TRACKING.match(k)])
    return urlunsplit(("https", parts.netloc.lower(), parts.path or "/", query, ""))


def _when(text: str | None) -> datetime | None:
    if not text:
        return None
    text = text.strip()
    try:
        at = parsedate_to_datetime(text)
    except (TypeError, ValueError):
        return reader.parse_time(text)
    return (at if at.tzinfo else at.replace(tzinfo=reader.AMS)).astimezone(UTC)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _child(el: ET.Element, *names: str) -> ET.Element | None:
    for child in el:
        if _local(child.tag) in names:
            return child
    return None


def _text(el: ET.Element | None) -> str | None:
    return el.text.strip() if el is not None and el.text and el.text.strip() else None


def _xml(body: bytes) -> ET.Element | None:
    head = body[:4096].lstrip().lower()
    if not head.startswith(b"<?xml") and not re.match(rb"<(rss|feed|urlset|sitemapindex)\b", head):
        return None
    if b"<!doctype" in head or b"<!entity" in body[:65536].lower():
        raise ParseError("XML with a DTD or entities: refused")
    try:
        return ET.fromstring(body)
    except ET.ParseError as exc:
        raise ParseError(f"malformed XML: {exc}") from exc


def entries(body: bytes, base_url: str) -> list[Entry]:
    """Article links in a feed, sitemap or listing page, in the page's order."""
    root = _xml(body)
    if root is None:
        return _listing(body, base_url)
    kind = _local(root.tag)
    out: list[Entry] = []
    if kind == "rss":
        channel = _child(root, "channel")
        for item in channel if channel is not None else []:
            if _local(item.tag) != "item":
                continue
            link = _text(_child(item, "link")) or _text(_child(item, "guid"))
            if link:
                out.append(
                    Entry(link, _text(_child(item, "title")), _when(_text(_child(item, "pubdate"))))
                )
    elif kind == "feed":  # Atom
        for item in root:
            if _local(item.tag) != "entry":
                continue
            links = [c for c in item if _local(c.tag) == "link"]
            href = next(
                (c.get("href") for c in links if c.get("rel", "alternate") == "alternate"), None
            )
            when = _text(_child(item, "published")) or _text(_child(item, "updated"))
            if href:
                out.append(Entry(href, _text(_child(item, "title")), _when(when)))
    elif kind == "urlset":
        for url in root:
            if _local(url.tag) != "url":
                continue
            loc = _text(_child(url, "loc"))
            news_el = _child(url, "news")
            title = _text(_child(news_el, "title")) if news_el is not None else None
            when = _text(_child(news_el, "publication_date")) if news_el is not None else None
            if loc:
                out.append(Entry(loc, title, _when(when or _text(_child(url, "lastmod")))))
    elif kind == "sitemapindex":
        raise ParseError("a sitemap index: point the source at one of its sitemaps")
    else:
        raise ParseError(f"unknown feed type <{kind}>")
    return out


def _listing(body: bytes, base_url: str) -> list[Entry]:
    soup = BeautifulSoup(body, "html.parser")
    for tag in soup.find_all(["nav", "footer", "header", "script", "style"]):
        tag.decompose()
    out = []
    for a in soup.find_all("a", href=True):
        path = urlsplit(urljoin(base_url, a["href"])).path
        # An article link has a slug or an id: menus and tag pages have short paths.
        if len(path.strip("/")) < 12 or not re.search(r"[-_]|\d{3,}", path):
            continue
        title = re.sub(r"\s+", " ", a.get_text(" ")).strip() or None
        out.append(Entry(a["href"], title))
    return out


def _source_hosts(source: m.NewsSource) -> frozenset[str]:
    return news.allowed_hosts(source.base_url, source.hosts or [])


class NewsListing(Parser):
    adapter = news.LISTING
    version = 1
    provenance = "topscout"

    def parse(self, body: bytes, params: dict[str, Any]) -> list[Entry]:
        return entries(body, params.get("base_url") or "")

    def apply(self, session: Session, parsed: list[Entry], ctx: Context) -> Report:
        report = Report()
        source = session.get(m.NewsSource, ctx.params.get("source_id"))
        if source is None:
            report.notes.append("source no longer exists")
            return report
        at = ctx.raw.fetched_at
        hosts = _source_hosts(source)
        pattern = re.compile(source.link_pattern) if source.link_pattern else None
        seen: dict[str, Entry] = {}
        for entry in parsed:
            url = canonical_url(entry.url, ctx.raw.endpoint)
            if url is None or urlsplit(url).hostname not in hosts:
                continue
            if url.rstrip("/") == source.base_url.rstrip("/"):
                continue
            if pattern is not None and not pattern.search(url):
                continue
            seen.setdefault(url, entry)
        report.counts["links"] = len(seen)
        recent = [
            (url, e)
            for url, e in seen.items()
            if e.published_at is None or e.published_at >= at - RECENT
        ][:PER_LISTING]
        if not recent:
            return report
        rows = [
            {
                "source_id": source.id,
                "url": url,
                "title": e.title,
                "published_at": e.published_at,
                "discovered_at": at,
                "next_fetch_at": at,
                "status": "pending",
            }
            for url, e in recent
        ]
        new = session.execute(
            insert(m.NewsArticle)
            .values(rows)
            .on_conflict_do_nothing(index_elements=["url"])
            .returning(m.NewsArticle.id)
        ).all()
        report.counts["new_articles"] = len(new)
        return report


class NewsArticle(Parser):
    adapter = news.ARTICLE
    # 2 (2026-10-28): bodies written as classed divs (AjaxShowTime) are read as bodies.
    # 3 (2026-10-28): FCUpdate's div#article-frame is the body; comments and tags are not.
    version = 3
    provenance = "topscout"

    def parse(self, body: bytes, params: dict[str, Any]) -> reader.Article:
        return reader.extract(body)

    def apply(self, session: Session, parsed: reader.Article, ctx: Context) -> Report:
        report = Report()
        art = session.get(m.NewsArticle, ctx.params.get("article_id"))
        if art is None:
            report.notes.append("article no longer exists")
            return report
        first = ctx.raw.fetched_at
        art.first_seen_at = min(art.first_seen_at or first, first)
        art.title = parsed.title or art.title
        if parsed.published_at is not None:
            art.published_at = parsed.published_at
        newest = session.scalar(
            select(m.RawPayload.id)
            .where(m.RawPayload.source == news.ARTICLE, m.RawPayload.endpoint == ctx.raw.endpoint)
            .order_by(m.RawPayload.fetched_at.desc(), m.RawPayload.id.desc())
            .limit(1)
        )
        if newest == ctx.raw.id:
            art.raw_payload_id = ctx.raw.id
            art.no_body = not parsed.has_body
            if art.extracted_payload_id != ctx.raw.id:
                art.status = "fetched"  # this version still has to be read
        report.counts["no_body" if not parsed.has_body else "article"] += 1
        return report
