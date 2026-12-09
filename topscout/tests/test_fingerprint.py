"""Noisy pages hash over the part that carries their information (2026-10-16)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from sqlalchemy import func, select

from topscout.core import models as m
from topscout.ingest import service
from topscout.ingest.sources import news, web
from topscout.ingest.sources.base import Fetched
from topscout.ingest.sources.fingerprint import FINGERPRINTS

CARD = (
    '<a href="/steven-berghuis-1"><img alt="Blessure"/><strong>Steven Berghuis</strong>'
    '<span>Status</span><span class="rounded-full">{pill}</span><span>{days} dagen</span>'
    '<img alt="Basisspeler"/></a>'
)


def page(*, pill="OUT", days=54, popular="Luciano Valente", stamp="2026-10-16T10:00"):
    return (
        f"<html><body><div x-data=\"relativeTime({{ timestamp: '{stamp}' }})\"></div>"
        f'<div>Populair deze week</div><a href="/x-9">{popular}</a>'
        f"{CARD.format(pill=pill, days=days)}</body></html>"
    ).encode()


def fetched(body: bytes, at=datetime(2026, 10, 16, 10, tzinfo=UTC)) -> Fetched:
    return Fetched(web.BLESSURES, "https://www.blessuresenschorsingen.nl/", {}, body,
                   "text/html", at)  # fmt: skip


def test_noise_keeps_the_hash_and_a_card_change_moves_it():
    base = fetched(page()).content_hash
    assert fetched(page(popular="Ricardo Pepi", stamp="2026-10-16T10:30")).content_hash == base
    assert fetched(page(days=55)).content_hash == base  # the days-out counter ticks daily
    assert fetched(page(pill="50%")).content_hash != base


def test_a_page_without_cards_is_hashed_whole_so_every_one_is_kept():
    for body in (b"<html>Er ging iets mis</html>", b"<html>Nieuwe opmaak</html>"):
        assert fetched(body).content_hash == hashlib.sha256(body).hexdigest()


NEW_CARD = (
    '<section><h2>Ajax</h2><a href="/steven-berghuis-1"><img alt="Blessure"/>'
    "<strong>Steven Berghuis</strong>"
    '<span style="--status-color: #F44336;">{pill}</span><p>niet fit</p>'
    "<span>Terugkeer</span><span>al</span><strong>{days} dagen</strong></a></section>"
)


def test_the_redesigned_cards_are_fingerprinted_too():
    """The redesign of 2026-12-09 dropped the "Status" label: every load was kept whole."""

    def new(pill="OUT", days=5, popular="Luciano Valente"):
        return (
            f'<html><body><a href="/x-9"><strong>{popular}</strong></a>'
            f"{NEW_CARD.format(pill=pill, days=days)}</body></html>"
        ).encode()

    base = fetched(new()).content_hash
    assert base != hashlib.sha256(new()).hexdigest()  # the cards, not the whole page
    assert fetched(new(popular="Ricardo Pepi", days=6)).content_hash == base
    assert fetched(new(pill="50%")).content_hash != base


def test_only_the_noisy_sources_are_fingerprinted():
    # Slice 7 added news articles, on purpose (R4).
    assert set(FINGERPRINTS) == {web.BLESSURES, news.ARTICLE}
    other = Fetched(web.FCUPDATE, "https://www.fcupdate.nl/x", {}, b"abc", "text/html",
                    datetime(2026, 10, 16, tzinfo=UTC))  # fmt: skip
    assert other.content_hash == hashlib.sha256(b"abc").hexdigest()


def test_a_noisy_copy_is_stored_as_a_duplicate_with_the_first_body(session):
    first = service.store(session, fetched(page()), "test")
    later = fetched(page(popular="Ricardo Pepi", days=55), datetime(2026, 10, 16, 11, tzinfo=UTC))
    again = service.store(session, later, "test")
    assert first.created and not again.created  # (needs_parse: the first was never parsed)
    assert again.raw_payload_id == first.raw_payload_id
    raw = session.get(m.RawPayload, first.raw_payload_id)
    assert raw.body == page() and raw.last_seen_at == later.fetched_at  # the raw first copy
    changed = service.store(session, fetched(page(pill="25%"), later.fetched_at), "test")
    assert changed.created
    assert session.scalar(select(func.count()).select_from(m.RawPayload)) == 2


# --- news articles (slice 7: R4, T5, T19) ---------------------------------------------------

BODY = (
    "Steijn traint dinsdag apart en is onzeker voor de wedstrijd tegen AZ. Trainer Van "
    "Persie wil geen risico nemen met de middenvelder, die vorige week een tik kreeg. "
    "Ook Hancko ontbrak op de training, maar hij zou zondag gewoon kunnen spelen."
)


def article_page(*, body=BODY, related="Lees ook: Ajax wint", ads="advertentie 17"):
    return (
        "<html><head><title>1908.nl</title></head><body>"
        f'<nav><a href="/">Home</a></nav><div class="ad">{ads}</div>'
        f"<article><h1>Steijn onzeker voor AZ</h1><p>{body}</p></article>"
        f'<aside><a href="/x">{related}</a></aside></body></html>'
    ).encode()


def article(body: bytes, at=datetime(2026, 10, 20, 10, tzinfo=UTC)) -> Fetched:
    return Fetched(news.ARTICLE, "https://www.1908.nl/nieuws/steijn", {}, body, "text/html", at)


def test_an_article_re_fetch_that_only_changes_ads_and_related_links_is_a_duplicate():
    base = article(article_page()).content_hash
    assert (
        article(article_page(related="Lees ook: PSV verliest", ads="advertentie 3")).content_hash
        == base
    )
    updated = article_page(body=BODY + " Update: Steijn traint toch mee.")
    assert article(updated).content_hash != base


def test_a_page_without_an_article_body_is_hashed_whole():
    teaser = b"<html><body><article><p>Kort bericht.</p></article></body></html>"
    assert article(teaser).content_hash == hashlib.sha256(teaser).hexdigest()
