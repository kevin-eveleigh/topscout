"""What a payload's `content_hash` is computed over, per source.

The stored body is always exactly what was fetched (D4). For most sources the hash is the
body's own, so any change at all is a new payload. A page that changes on almost every
load without saying anything new is hashed over the part that carries its information
instead, so a load that differs only in noise is a duplicate (only `last_seen_at` moves)
and the first copy's raw body stays.

- **blessuresenschorsingen** (2026-10-16): about 30 copies of 750 kB a day, of which 13
  differ in their injury cards. The rest change the "Populair deze week" / "Meest
  bekeken" widgets, relative times and image links, and each card's days-out counter
  ("54 dagen", one more each day: it follows from the first copy). The fingerprint is the
  cards themselves (link, visible text with the counter masked, icon labels), in page
  order. A page with no cards at all (a new layout, an error page) is hashed whole, so
  every such page is kept for a parser fix to replay.
- **news.article** (slice 7, R4): the article's title and body text (`article.py`), so
  ads, "related" links and counters don't make a new version. A page without an article
  body is hashed whole (T19), and the article is marked `no_body`.

DB-free and dependency-light: the fetch side and the agent import it.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable

from bs4 import BeautifulSoup

from topscout.ingest.sources import article

CARD_LINK = re.compile(r"^/[a-z0-9-]+-\d+$")
DAYS_OUT = re.compile(r"^\d+ dagen?$")


def blessures(body: bytes) -> bytes | None:
    """The injury cards of a blessuresenschorsingen page; None when there are none."""
    soup = BeautifulSoup(body, "html.parser")
    cards = []
    for a in soup.find_all("a", href=CARD_LINK):
        texts = [re.sub(r"\s+", " ", t).strip() for t in a.stripped_strings]
        if a.find("strong") is None or "Status" not in texts:
            continue
        cards.append([
            a["href"],
            ["<days>" if DAYS_OUT.match(t) else t for t in texts],
            [img.get("alt") or "" for img in a.find_all("img")],
        ])  # fmt: skip
    return json.dumps(cards, ensure_ascii=False).encode() if cards else None


# Adapter key -> the part of the body its hash covers (None: hash the whole body).
FINGERPRINTS: dict[str, Callable[[bytes], bytes | None]] = {
    "blessuresenschorsingen": blessures,
    "news.article": article.fingerprint,
}


def content_hash(adapter: str, body: bytes) -> str:
    part = FINGERPRINTS[adapter](body) if adapter in FINGERPRINTS else None
    return hashlib.sha256(body if part is None else part).hexdigest()
