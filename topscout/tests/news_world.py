"""The projection world with named clubs and players, news sources, stored article
versions and a fake Claude that answers from recorded responses (no key, no network).

Round 5's deadline is Friday 2026-09-04 18:00 UTC; its matches kick off then, on
Saturday 14:00 and on Sunday 10:00 UTC (20 hours apart).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

from topscout.core import models as m
from topscout.ingest import service
from topscout.ingest.sources import news
from topscout.ingest.sources.base import Fetched

import projection_world as pw

CLUBS = ["Feyenoord", "AZ", "PSV", "Ajax", "FC Twente", "FC Utrecht"]
PLAYERS = {
    (0, 6): "Sem Steijn",
    (0, 3): "David Hancko",
    (0, 9): "Ayase Ueda",
    (0, 7): "Quinten Timber",
    (1, 9): "Troy Parrott",
    (1, 6): "Sven Mijnans",
    (2, 7): "Ismael Saibari",
    (2, 9): "Guus Til",
    (3, 6): "Kenneth Taylor",
}


@dataclass
class NewsWorld:
    pw: pw.World
    sources: dict[str, m.NewsSource] = field(default_factory=dict)

    def club(self, i: int) -> m.Club:
        return self.pw.clubs[i]

    def player(self, name: str) -> m.Player:
        key = next(k for k, v in PLAYERS.items() if v == name)
        return self.pw.players[key]

    def fixture(self, round_no: int, club_i: int) -> m.Fixture:
        cid = self.pw.clubs[club_i].id
        return next(
            f for f in self.pw.fixtures[round_no] if cid in (f.home_club_id, f.away_club_id)
        )

    def opponent(self, round_no: int, club_i: int) -> int:
        f = self.fixture(round_no, club_i)
        other = f.away_club_id if f.home_club_id == self.pw.clubs[club_i].id else f.home_club_id
        return next(i for i, c in enumerate(self.pw.clubs) if c.id == other)


def build(session, *, played_rounds: int = 4) -> NewsWorld:
    world = pw.build(session, played_rounds=played_rounds)
    for i, name in enumerate(CLUBS):
        world.clubs[i].name = name
    for key, name in PLAYERS.items():
        world.players[key].name = name
    session.flush()
    nw = NewsWorld(world)
    nw.sources["1908"] = source(session, "1908.nl", "https://www.1908.nl", clubs=[world.clubs[0]])
    nw.sources["vi"] = source(session, "VI", "https://www.vi.nl", clubs=[], kind="roundup")
    return nw


def source(session, name, base_url, *, clubs, kind="club_blog", **kw) -> m.NewsSource:
    at = datetime(2026, 8, 1, tzinfo=UTC)
    src = m.NewsSource(
        name=name,
        base_url=base_url,
        kind=kind,
        discovery="rss",
        discovery_url=f"{base_url}/feed",
        enabled=True,
        created_at=at,
        updated_at=at,
        **kw,
    )
    session.add(src)
    session.flush()
    for club in clubs:
        session.add(m.NewsSourceClub(source_id=src.id, club_id=club.id))
    session.flush()
    return src


def page(body: str, *, title: str = "Nieuws", published: datetime | None = None, links=()) -> bytes:
    meta = (
        f'<meta property="article:published_time" content="{published.isoformat()}">'
        if published
        else ""
    )
    anchors = "".join(f'<p>Bron: <a href="{u}">{u}</a></p>' for u in links)
    paragraphs = "".join(f"<p>{p}</p>" for p in body.split("\n\n"))
    return (
        f"<html><head><title>{title}</title>{meta}</head><body><nav>Menu Home</nav>"
        f"<article><h1>{title}</h1>{paragraphs}{anchors}</article>"
        "<aside>Lees ook: iets anders</aside></body></html>"
    ).encode()


def article(session, src: m.NewsSource, slug: str, *, discovered: datetime) -> m.NewsArticle:
    art = m.NewsArticle(
        source_id=src.id,
        url=f"{src.base_url}/nieuws/{slug}",
        discovered_at=discovered,
        next_fetch_at=discovered,
        status="pending",
    )
    session.add(art)
    session.flush()
    return art


def store_version(session, art: m.NewsArticle, body: bytes, at: datetime) -> m.RawPayload:
    """One fetched version, stored raw and parsed as the worker does."""
    req = news.article(art.source_id, art.id, art.url)
    fetched = Fetched(news.ARTICLE, req.endpoint, req.params, body, "text/html", at)
    stored = service.store(session, fetched, "worker")
    if stored.needs_parse:
        service.parse(session, stored.raw_payload_id)
    session.refresh(art)
    return session.get(m.RawPayload, stored.raw_payload_id)


def proposal(player: str, quote: str, obs: str = "named_bench", **kw) -> dict[str, Any]:
    """One claim as the LLM's schema has it."""
    return {
        "player": player,
        "team": None,
        "opponent": None,
        "observation_type": obs,
        "reason": None,
        "observation": quote[:60],
        "observed_day": None,
        "speaker": "reporter",
        "certainty": "expected",
        "quote": quote,
        "about_played_match": False,
        "about_next_match": False,
        "competition": "league",
        "credits": None,
        **kw,
    }


def response(claims=(), *, stop="end_turn", text=None, usage=(1200, 300), category=None):
    """A recorded Messages API response, as the SDK hands it back."""
    body = text if text is not None else json.dumps({"claims": list(claims)})
    return SimpleNamespace(
        content=[SimpleNamespace(type="text", text=body)] if stop != "refusal" else [],
        stop_reason=stop,
        stop_details=SimpleNamespace(category=category) if stop == "refusal" else None,
        usage=SimpleNamespace(input_tokens=usage[0], output_tokens=usage[1]),
    )


class FakeAPI:
    """Answers `messages.create` from a queue of responses or exceptions, and records
    every request."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests: list[dict[str, Any]] = []
        self.messages = self

    def create(self, **kwargs):
        self.requests.append(kwargs)
        if not self.answers:
            raise AssertionError("an unexpected LLM call")
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


class NoCalls:
    """A client that fails the test if anything calls the LLM."""

    @property
    def messages(self):
        raise AssertionError("no LLM call may happen here")


def deadline(round_no: int) -> datetime:
    return pw.deadline(round_no)


def before(round_no: int, hours: float) -> datetime:
    return pw.deadline(round_no) - timedelta(hours=hours)
