"""Noisy pages hash over the part that carries their information (2026-10-16)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime

from sqlalchemy import func, select

from topscout.core import models as m
from topscout.ingest import service
from topscout.ingest.sources import web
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


def test_only_the_noisy_source_is_fingerprinted():
    assert set(FINGERPRINTS) == {web.BLESSURES}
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
