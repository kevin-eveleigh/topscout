"""An article page's own text: title, published time and body, without the site around it.

Deterministic and DB-free: the fingerprint hashes the body (title and main text, R4), so
a re-fetch that differs only in ads, "related" links or counters is a duplicate, and the
article parser reads the same text the LLM gets. Where a page has no recognisable
article body (a new layout), the whole page's visible text stands in and the article is
marked `no_body` (T19), so an update is never missed silently.

Sources, in order: the page's JSON-LD (NewsArticle and friends), its meta tags, then the
largest article-like block of paragraphs.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup, Tag

AMS = ZoneInfo("Europe/Amsterdam")
MIN_BODY = 200  # characters: less than that is a teaser, not an article
MAX_TEXT = 40_000  # what the reader gets at most (the LLM's input and cost)
ARTICLE_TYPES = {"newsarticle", "article", "blogposting", "reportagenewsarticle", "report"}
NOISE = (
    "script", "style", "noscript", "nav", "aside", "footer", "header", "form", "iframe",
    "svg", "button", "figure", "template",
)  # fmt: skip
BODY_CLASS = re.compile(
    r"article[-_]?(body|content|text)|entry[-_]content|post[-_](content|body)|story[-_]body"
    r"|content[-_]body|article__body|news[-_]?(body|content|text)|article[-_]frame",
    re.IGNORECASE,
)


# Comment threads, tag lists, "lees ook" boxes and share bars inside an article's frame.
NOISE_CLASS = re.compile(
    r"^(comments?[-_]\w+|bottomtags|tags|readmorecontainer|share[-_]?\w*|footer_options)$",
    re.IGNORECASE,
)
# Text blocks some layouts write as classed <div>s instead of <p>/<h2>.
PARAGRAPH_CLASS = re.compile(r"(^|[-_])(paragraph|heading)[-_]content$|article[-_]{1,2}paragraph")


@dataclass(frozen=True)
class Article:
    title: str | None
    published_at: datetime | None
    body: str  # paragraphs separated by blank lines; the page's text when no body was found
    has_body: bool
    # Absolute links inside the body: crediting another outlet is evidence of a copy (R10).
    links: tuple[str, ...] = ()

    @property
    def text(self) -> str:
        """What the reader gets and what quotes are checked against: title, then body."""
        return f"{self.title}\n\n{self.body}" if self.title else self.body


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        at = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    return (at if at.tzinfo else at.replace(tzinfo=AMS)).astimezone(UTC)


def _ld_objects(soup: BeautifulSoup) -> list[dict]:
    out: list[dict] = []
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            item = stack.pop(0)
            if not isinstance(item, dict):
                continue
            stack += [g for g in item.get("@graph", []) if isinstance(g, dict)]
            kinds = item.get("@type")
            kinds = kinds if isinstance(kinds, list) else [kinds]
            if any(isinstance(k, str) and k.lower() in ARTICLE_TYPES for k in kinds):
                out.append(item)
    return out


def _meta(soup: BeautifulSoup, *names: str) -> str | None:
    for name in names:
        tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
        if tag is None:
            tag = soup.find(attrs={"itemprop": name})
        value = tag.get("content") or tag.get("datetime") if isinstance(tag, Tag) else None
        if value:
            return str(value)
    return None


def _is_block(el: Tag) -> bool:
    if el.name in ("p", "h2", "h3", "li", "blockquote"):
        return True
    return any(PARAGRAPH_CLASS.search(c) for c in el.get("class") or [])


def _blocks(node: Tag) -> list[str]:
    texts = [_clean(el.get_text(" ")) for el in node.find_all(_is_block)]
    out: list[str] = []
    for t in texts:  # a <p> inside a <blockquote> or <li> is listed twice
        if t and (not out or t not in out[-1]):
            out.append(t)
    return out


def _best_block(soup: BeautifulSoup) -> tuple[list[str], Tag | None]:
    candidates = [
        *soup.find_all(attrs={"itemprop": "articleBody"}),
        *soup.find_all(class_=BODY_CLASS),
        *soup.find_all(id=BODY_CLASS),  # FCUpdate (2026-10): div#article-frame, no <article>
        *soup.find_all("article"),
        *soup.find_all("main"),
        # Paragraphs as classed divs, no <article> (AjaxShowTime, 2026-10): their container.
        *dict.fromkeys(el.parent for el in soup.find_all(class_=PARAGRAPH_CLASS) if el.parent),
    ]
    best: list[str] = []
    where = None
    for node in candidates:
        blocks = _blocks(node)
        if sum(map(len, blocks)) > sum(map(len, best)):
            best, where = blocks, node
    return best, where


def extract(body: bytes) -> Article:
    soup = BeautifulSoup(body, "html.parser")
    ld = _ld_objects(soup)
    title = next((_clean(str(o["headline"])) for o in ld if o.get("headline")), None)
    title = title or _meta(soup, "og:title")
    if not title and soup.find("h1"):
        title = _clean(soup.find("h1").get_text(" "))
    if not title and soup.title:
        title = _clean(soup.title.get_text(" "))
    published = next(
        (parse_time(str(o["datePublished"])) for o in ld if o.get("datePublished")), None
    )
    published = published or parse_time(
        _meta(soup, "article:published_time", "datePublished", "pubdate", "publish-date", "date")
    )
    if published is None:
        time = soup.find("time", attrs={"datetime": True})
        published = parse_time(time["datetime"]) if time else None

    for tag in soup.find_all(NOISE):
        tag.decompose()
    for tag in soup.find_all(class_=NOISE_CLASS):
        tag.decompose()
    blocks, node = _best_block(soup)
    links = tuple(
        dict.fromkeys(
            str(a["href"])
            for a in (node.find_all("a", href=True) if node is not None else [])
            if str(a["href"]).startswith(("https://", "http://"))
        )
    )
    ld_body = next((str(o["articleBody"]) for o in ld if o.get("articleBody")), "")
    if len(_clean(ld_body)) > sum(map(len, blocks)):
        blocks = [_clean(p) for p in re.split(r"\n\s*\n|\r?\n", ld_body) if _clean(p)]
    text = "\n\n".join(blocks)
    has_body = len(text) >= MIN_BODY
    if not has_body:
        root = soup.body or soup
        text = "\n".join(
            t for t in (_clean(line) for line in root.get_text("\n").splitlines()) if t
        )
    return Article(title or None, published, text[:MAX_TEXT], has_body, links)


def fingerprint(body: bytes) -> bytes | None:
    """The part of an article page its content hash covers; None (hash the whole page)
    when there is no article body."""
    art = extract(body)
    return art.text.encode() if art.has_body else None
