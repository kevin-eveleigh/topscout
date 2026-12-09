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
  every such page is kept for a parser fix to replay. The site's redesign of 2026-12-09
  dropped the "Status" label; a card is now told by its coloured status pill
  (`blessures_cards`, shared with the parser).
- **news.article** (slice 7, R4): the article's title and body text (`article.py`), so
  ads, "related" links and counters don't make a new version. A page without an article
  body is hashed whole (T19), and the article is marked `no_body`.

DB-free and dependency-light: the fetch side and the agent import it.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable, Iterator

from bs4 import BeautifulSoup, Tag

from topscout.ingest.sources import article

# A player's page: "/donat-barany-4104", "/jeremiah-st.-juste-1319".
CARD_LINK = re.compile(r"^/[a-z0-9.-]+-\d+$")
DAYS_OUT = re.compile(r"^\d+ dagen?$")
# The redesign's status pill carries its colour in a custom property.
STATUS_PILL = re.compile(r"--status-color")


def card_texts(a: Tag) -> list[str]:
    return [re.sub(r"\s+", " ", t).strip() for t in a.stripped_strings]


def blessures_cards(soup: BeautifulSoup) -> Iterator[Tag]:
    """A blessuresenschorsingen page's player cards, in page order: a link to the player
    with his name in bold and a status. Until 2026-12-09 the status followed a "Status"
    label; since the redesign it is a pill coloured by `--status-color`, and the "Populair
    deze week" links have neither."""
    for a in soup.find_all("a", href=CARD_LINK):
        if a.find("strong") is None:
            continue
        if a.find("span", style=STATUS_PILL) is not None or "Status" in card_texts(a):
            yield a


def blessures(body: bytes) -> bytes | None:
    """The injury cards of a blessuresenschorsingen page; None when there are none."""
    cards = [
        [
            a["href"],
            ["<days>" if DAYS_OUT.match(t) else t for t in card_texts(a)],
            [img.get("alt") or "" for img in a.find_all("img")],
        ]
        for a in blessures_cards(BeautifulSoup(body, "html.parser"))
    ]
    return json.dumps(cards, ensure_ascii=False).encode() if cards else None


# Adapter key -> the part of the body its hash covers (None: hash the whole body).
FINGERPRINTS: dict[str, Callable[[bytes], bytes | None]] = {
    "blessuresenschorsingen": blessures,
    "news.article": article.fingerprint,
}


def content_hash(adapter: str, body: bytes) -> str:
    part = FINGERPRINTS[adapter](body) if adapter in FINGERPRINTS else None
    return hashlib.sha256(body if part is None else part).hexdigest()
