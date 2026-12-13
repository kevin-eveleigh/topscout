"""The claim rules (slice 7, docs/designs/news-layer.md "Claim rules", R9-R15, R18).

The LLM proposes; this module decides. A proposed claim becomes a `news_claim` only when:

1. its observation type maps to a value by the fixed table (and an absence has an
   absence's reason), else `unsupported_value`;
2. its quote, normalised (NFKC, straight quotes, collapsed whitespace, case folded),
   occurs in the stored version's text, else `quote_not_found`;
3. its player matches one of ours (`match_name`, club first; ambiguity refuses) and his
   surname appears in the quote or the same or an adjacent sentence, else
   `unmatched_player`;
4. a fixture follows from the fixture rule, else `no_fixture`; a statement about a match
   already played carries forward only for a lasting absence (injury, illness,
   suspension) or an explicit word about the next match (R13), else `past_match`.

Rejected proposals are kept in `news_claim_rejected` (R18), which nothing but the claim
review reads. A claim about another competition, or a fixture more than 5 days after the
claim's time, is stored but held: not shown, not scored.

Per source, player, fixture and kind (availability or role, R11) a later different value
supersedes the earlier one; the same value again is a run. A claim is a copy only with
evidence (R10): its article credits or links the earlier source, or its quote is at least
80% similar to the earlier quote. A claim whose quote a later version of its article no
longer contains is withdrawn (R12); while the quote is still there, a re-extraction that
misses it or quotes it differently changes nothing (owner, 2026-11-27).
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.ingest import resolve
from topscout.ingest.resolve import Players, normalize
from topscout.ingest.sources import article as reader
from topscout.ingest.sources.base import canonical, sha256

AMS = reader.AMS
HOLD_AFTER = timedelta(days=5)
PLAUSIBLE_BEFORE = timedelta(hours=24)
COPY_SIMILARITY = 0.8

# observation_type -> (value, kind); code accepts nothing else (claim rules table).
TYPES: dict[str, tuple[str, str]] = {
    "absent": ("out", "availability"),
    "uncertain": ("doubtful", "availability"),
    "fit_again": ("available", "availability"),
    "named_starter": ("start", "role"),
    "named_bench": ("bench", "role"),
    "left_out": ("not_in_squad", "role"),
}
ABSENCE_REASONS = {"injury", "illness", "suspension", "personal", "other"}
LASTING = {"injury", "illness", "suspension"}
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
# Typographic single and double quotes, and guillemets, read as straight ones.
QUOTES = str.maketrans(
    dict.fromkeys("\u2018\u2019\u201a", "'") | dict.fromkeys("\u201c\u201d\u201e\u00ab\u00bb", '"')
)


def norm_text(text: str) -> str:
    """The quote check's normal form: NFKC, straight quotes, collapsed whitespace, case
    folded."""
    return (
        re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text).translate(QUOTES))
        .strip()
        .casefold()
    )


def _words(text: str) -> set[str]:
    return set(normalize(text).split())


@dataclass
class Version:
    """One stored version of an article, as validation sees it."""

    article: m.NewsArticle
    source: m.NewsSource
    source_clubs: list[int]
    raw: m.RawPayload
    text: str
    links: tuple[str, ...]
    first_seen: datetime  # this version's fetched_at
    sentences: list[str] = field(default_factory=list)
    normal: str = ""

    def __post_init__(self) -> None:
        self.normal = norm_text(self.text)
        self.sentences = [norm_text(s) for s in SENTENCE.split(self.text) if s.strip()]


def published(art: m.NewsArticle, first_seen: datetime) -> datetime | None:
    """The page's own time, when plausible: not after our first sight, at most 24 h before."""
    at = art.published_at
    if at is None or at > first_seen or first_seen - at > PLAUSIBLE_BEFORE:
        return None
    return at


def ordering_time(art: m.NewsArticle, claim_first_seen: datetime, from_first_version: bool):
    """Originality's clock: the published time (plausible) for a claim in the article's
    first version, else when we first saw the version holding the quote."""
    if from_first_version:
        return published(art, claim_first_seen) or claim_first_seen
    return claim_first_seen


def observation_moment(day: str | None, base: datetime) -> datetime | None:
    """A relative day ("dinsdag", "gisteren") against the base time's Amsterdam date: the
    most recent such day, at its start."""
    if not day:
        return None
    local = base.astimezone(AMS).date()
    if day == "today":
        d = local
    elif day == "yesterday":
        d = local - timedelta(days=1)
    else:
        d = local - timedelta(days=(local.weekday() - WEEKDAYS.index(day)) % 7)
    return datetime.combine(d, time(0), tzinfo=AMS).astimezone(UTC)


@dataclass(frozen=True)
class Accepted:
    player_id: int
    club_id: int
    fixture_id: int
    kind: str
    value: str
    reason: str | None
    quote: str
    observed_on: date | None
    first_seen: datetime
    ordering_at: datetime
    hold: str | None  # other_competition | too_far
    proposal: dict[str, Any]


@dataclass(frozen=True)
class Rejected:
    reason: str
    detail: str
    proposal: dict[str, Any]
    fixture_text: str | None = None


class Validator:
    """Everything one article version's claims are checked against, loaded once."""

    def __init__(self, session: Session, version: Version):
        self.session = session
        self.v = version
        at = version.first_seen
        self.season_id = _season_at(session, at)
        self.players = Players(session, self.season_id, at) if self.season_id else None
        self.club_of = {pid: club for pid, _, club in (self.players.rows if self.players else [])}
        self.names = dict(
            session.execute(
                select(m.Player.id, m.Player.name).where(m.Player.id.in_(list(self.club_of)))
            ).all()
        )
        # Dutch outlets write club names as sportsgambler does, or as Scorito does.
        self.clubs = resolve.Clubs(session, "sportsgambler")
        self._fixtures: dict[int, list[m.Fixture]] = {}

    def fixtures(self, club_id: int) -> list[m.Fixture]:
        if club_id not in self._fixtures:
            self._fixtures[club_id] = list(
                self.session.scalars(
                    select(m.Fixture)
                    .where(
                        m.Fixture.season_id == self.season_id,
                        or_(m.Fixture.home_club_id == club_id, m.Fixture.away_club_id == club_id),
                    )
                    .order_by(m.Fixture.kickoff_at, m.Fixture.id)
                )
            )
        return self._fixtures[club_id]

    # --- the checks ---------------------------------------------------------------------

    def check(self, p: dict[str, Any]) -> Accepted | Rejected:
        mapped = TYPES.get(p.get("observation_type", ""))
        if mapped is None:
            return Rejected("unsupported_value", f"type {p.get('observation_type')!r}", p)
        value, kind = mapped
        reason = p.get("reason")
        if value == "out":
            reason = reason or "other"
            if reason not in ABSENCE_REASONS:
                return Rejected("unsupported_value", f"an absence for {reason}", p)

        quote = norm_text(p.get("quote") or "")
        if len(quote) < 8 or quote not in self.v.normal:
            return Rejected("quote_not_found", (p.get("quote") or "")[:200], p)

        player_id = self.player(p)
        if player_id is None:
            return Rejected("unmatched_player", f"no single player for {p.get('player')!r}", p)
        if not self.named_near(player_id, quote):
            name = self.names.get(player_id, "?")
            return Rejected("unmatched_player", f"{name}'s name is not at the quote", p)

        club_id = self.club_of[player_id]
        claim_first_seen = self.first_version_with(quote)
        article_first_seen = self.v.article.first_seen_at or claim_first_seen
        from_first = claim_first_seen <= article_first_seen
        ordering = ordering_time(self.v.article, claim_first_seen, from_first)
        base = published(self.v.article, article_first_seen)
        observed = observation_moment(p.get("observed_day"), base or ordering)
        fixture_text = " ".join(x for x in (p.get("opponent"), p.get("observed_day")) if x) or None
        fixture, why = self.fixture(club_id, p, observed or ordering, ordering, value, reason)
        if fixture is None:
            return Rejected(
                why, f"club {club_id}, {fixture_text or 'no match named'}", p, fixture_text
            )
        hold = None
        if p.get("competition") not in ("league", "unknown", None) or self.foreign(p):
            hold = "other_competition"
        elif fixture.kickoff_at - ordering > HOLD_AFTER:
            hold = "too_far"
        return Accepted(
            player_id=player_id,
            club_id=club_id,
            fixture_id=fixture.id,
            kind=kind,
            value=value,
            reason=reason,
            quote=p["quote"].strip(),
            observed_on=observed.astimezone(AMS).date() if observed else None,
            first_seen=claim_first_seen,
            ordering_at=ordering,
            hold=hold,
            proposal=p,
        )

    def player(self, p: dict[str, Any]) -> int | None:
        if self.players is None:
            return None
        name = p.get("player") or ""
        team = self.clubs.id(p.get("team"))
        hints = [team] if team else (self.v.source_clubs or [None])
        hits = {self.players.match(name, club) for club in hints} - {None}
        return hits.pop() if len(hits) == 1 else None

    def named_near(self, player_id: int, quote: str) -> bool:
        """The matched player's surname is in the quote or in the same or an adjacent
        sentence (the quote attribution rule)."""
        tokens = normalize(self.names.get(player_id, "")).split()
        if not tokens:
            return False
        surname = tokens[-1]
        if surname in _words(quote):
            return True
        for i, sentence in enumerate(self.v.sentences):
            if quote in sentence or sentence in quote:
                window = self.v.sentences[max(0, i - 1) : i + 2]
                if any(surname in _words(s) for s in window):
                    return True
        return False

    def first_version_with(self, quote: str) -> datetime:
        """When we first saw a stored version of this article whose text holds the quote
        (R4: a claim in an update gets the update's time; one already there keeps its)."""
        earlier = self.session.execute(
            select(m.RawPayload.fetched_at, m.RawPayload.body)
            .where(
                m.RawPayload.source == self.v.raw.source,
                m.RawPayload.endpoint == self.v.raw.endpoint,
                m.RawPayload.fetched_at < self.v.first_seen,
                m.RawPayload.pruned_at.is_(None),
            )
            .order_by(m.RawPayload.fetched_at)
        ).all()
        for fetched_at, body in earlier:
            if quote in norm_text(reader.extract(body).text):
                return fetched_at
        return self.v.first_seen

    def foreign(self, p: dict[str, Any]) -> bool:
        """The claim names an opponent that is no league club (Atalanta, Porto): it is about
        another competition, whatever the model put down, so the fixture rule's fallback to
        the next league match would read it wrong."""
        return bool(p.get("opponent")) and self.clubs.id(p["opponent"]) is None

    def fixture(
        self,
        club_id: int,
        p: dict[str, Any],
        moment: datetime,
        ordering: datetime,
        value: str,
        reason: str | None,
    ) -> tuple[m.Fixture | None, str]:
        """The fixture rule, on timestamps: the named match, else the club's first league
        match after the claim's time; never one that kicked off before the claim (then a
        lasting absence moves to the next match, R13). A named match is the meeting nearest
        the claim: a preview first seen after kickoff is about that match, not the return
        fixture months later, and its word about "the next match" meant that one."""
        fixtures = self.fixtures(club_id)
        opponent = self.clubs.id(p.get("opponent"))
        if opponent is not None and opponent != club_id:
            between = [f for f in fixtures if opponent in (f.home_club_id, f.away_club_id)]
            if p.get("about_played_match"):
                fixture = next((f for f in reversed(between) if f.kickoff_at <= ordering), None)
            else:
                fixture = min(between, key=lambda f: abs(f.kickoff_at - moment), default=None)
        elif p.get("about_played_match"):
            fixture = next((f for f in reversed(fixtures) if f.kickoff_at <= ordering), None)
        else:
            fixture = next((f for f in fixtures if f.kickoff_at > moment), None)
        if fixture is None:
            return None, "no_fixture"
        if p.get("about_played_match") or fixture.kickoff_at <= ordering:
            lasting = value == "out" and reason in LASTING
            if not (lasting or (p.get("about_played_match") and p.get("about_next_match"))):
                return None, "past_match"
            after = max(fixture.kickoff_at, ordering)
            fixture = next((f for f in fixtures if f.kickoff_at > after), None)
            if fixture is None:
                return None, "no_fixture"
        return fixture, ""


def _season_at(session: Session, at: datetime) -> int | None:
    """The season of the fixture nearest `at` (the outlets carry no ids)."""
    distance = func.abs(func.extract("epoch", m.Fixture.kickoff_at - at))
    return session.scalar(select(m.Fixture.season_id).order_by(distance).limit(1))


# --- writing ----------------------------------------------------------------------------------


def claim_key(article_id: int, a: Accepted) -> str:
    return sha256(
        canonical([article_id, a.player_id, a.fixture_id, a.kind, a.value, norm_text(a.quote)])
    )


def _source_words(source: m.NewsSource) -> set[str]:
    host = (urlsplit(source.base_url).hostname or "").removeprefix("www.")
    return {normalize(source.name), normalize(host), normalize(host.split(".")[0])} - {""}


def copy_evidence(
    session: Session, claim: m.NewsClaim, other: m.NewsClaim, credits: str | None, links
) -> str | None:
    """Why `claim` copies `other` (credit, link, quote), or None: independent."""
    earlier = session.get(m.NewsSource, other.source_id)
    if credits and earlier is not None:
        said = normalize(credits)
        if any(w and (w in said or said in w) for w in _source_words(earlier)):
            return "credit"
    if links and earlier is not None:
        theirs = session.get(m.NewsArticle, other.article_id)
        hosts = {h.removeprefix("www.") for h in [urlsplit(earlier.base_url).hostname or ""]}
        for link in links:
            host = (urlsplit(link).hostname or "").removeprefix("www.")
            if (theirs is not None and link.rstrip("/") == theirs.url.rstrip("/")) or host in hosts:
                return "link"
    ratio = difflib.SequenceMatcher(None, norm_text(claim.quote), norm_text(other.quote)).ratio()
    return "quote" if ratio >= COPY_SIMILARITY else None


def _link_copy(session: Session, claim: m.NewsClaim, credits: str | None, links) -> None:
    others = session.scalars(
        select(m.NewsClaim)
        .where(
            m.NewsClaim.player_id == claim.player_id,
            m.NewsClaim.fixture_id == claim.fixture_id,
            m.NewsClaim.value == claim.value,
            m.NewsClaim.source_id != claim.source_id,
            m.NewsClaim.ordering_at < claim.ordering_at,
            m.NewsClaim.id != claim.id,
        )
        .order_by(m.NewsClaim.ordering_at, m.NewsClaim.id)
    ).all()
    for other in others:
        evidence = copy_evidence(session, claim, other, credits, links)
        if evidence:
            claim.original_claim_id = other.original_claim_id or other.id
            claim.copy_evidence = evidence
            return


def _supersede(session: Session, claim: m.NewsClaim) -> None:
    """Per source, player, fixture and kind: the latest claim stands; an earlier one with
    another value is superseded (a later one with another value supersedes this one)."""
    peers = session.scalars(
        select(m.NewsClaim).where(
            m.NewsClaim.source_id == claim.source_id,
            m.NewsClaim.player_id == claim.player_id,
            m.NewsClaim.fixture_id == claim.fixture_id,
            m.NewsClaim.kind == claim.kind,
            m.NewsClaim.id != claim.id,
            m.NewsClaim.status.in_(("active", "superseded")),
        )
    ).all()
    newer = [p for p in peers if p.ordering_at > claim.ordering_at and p.value != claim.value]
    if newer:
        claim.status = "superseded"
        claim.superseded_by_id = min(newer, key=lambda p: p.ordering_at).id
    for p in peers:
        if p.status == "active" and p.ordering_at < claim.ordering_at and p.value != claim.value:
            p.status, p.superseded_by_id = "superseded", claim.id


def store_rejected(
    session: Session, v: Version, extraction: m.NewsExtraction | None, r: Rejected, now: datetime
) -> bool:
    p = r.proposal
    key = sha256(
        canonical(
            [v.raw.id, v.article.extractor_version, p.get("player"), p.get("observation_type"),
             p.get("quote"), r.reason]
        )
    )  # fmt: skip
    mapped = TYPES.get(p.get("observation_type", ""))
    stmt = (
        insert(m.NewsClaimRejected)
        .values(
            article_id=v.article.id,
            source_id=v.source.id,
            raw_payload_id=v.raw.id,
            extraction_id=extraction.id if extraction else None,
            player_name=(p.get("player") or "")[:128] or None,
            fixture_text=r.fixture_text,
            observation_type=(p.get("observation_type") or "")[:32] or None,
            value=mapped[0] if mapped else None,
            quote=p.get("quote"),
            reason=r.reason,
            detail=r.detail[:2000],
            extractor_version=v.article.extractor_version or "",
            dedupe_key=key,
            created_at=now,
        )
        .on_conflict_do_nothing(index_elements=["dedupe_key"])
        .returning(m.NewsClaimRejected.id)
    )
    return session.scalar(stmt) is not None


def apply(
    session: Session,
    v: Version,
    extraction: m.NewsExtraction | None,
    result: dict[str, Any],
    now: datetime,
) -> Counter:
    """Validate and store one extraction of one article version; withdraw what the
    article no longer says."""
    counts: Counter = Counter()
    validator = Validator(session, v)
    produced: set[str] = set()
    for proposal in result.get("claims", []):
        verdict = validator.check(proposal)
        if isinstance(verdict, Rejected):
            counts[f"rejected:{verdict.reason}"] += 1
            store_rejected(session, v, extraction, verdict, now)
            continue
        key = claim_key(v.article.id, verdict)
        if key in produced:
            continue
        produced.add(key)
        existing = session.scalar(select(m.NewsClaim).where(m.NewsClaim.claim_key == key))
        if existing is None:
            existing = _same_statement(session, v, verdict)
            if existing is not None:
                produced.add(existing.claim_key)
        if existing is not None:
            counts["kept"] += 1
            continue
        claim = m.NewsClaim(
            article_id=v.article.id,
            source_id=v.source.id,
            raw_payload_id=v.raw.id,
            extraction_id=extraction.id if extraction else None,
            player_id=verdict.player_id,
            club_id=verdict.club_id,
            fixture_id=verdict.fixture_id,
            kind=verdict.kind,
            value=verdict.value,
            reason=verdict.reason,
            quote=verdict.quote,
            observation=(proposal.get("observation") or None),
            observation_type=proposal["observation_type"],
            observed_on=verdict.observed_on,
            speaker=proposal.get("speaker"),
            certainty=proposal.get("certainty"),
            published_at=v.article.published_at,
            first_seen_at=verdict.first_seen,
            available_at=max(verdict.first_seen, now),
            ordering_at=verdict.ordering_at,
            status="held" if verdict.hold else "active",
            hold_reason=verdict.hold,
            extractor_version=v.article.extractor_version or "",
            claim_key=key,
            created_at=now,
        )
        session.add(claim)
        session.flush()
        if claim.status == "active":
            _link_copy(session, claim, proposal.get("credits"), v.links)
            _supersede(session, claim)
        counts["held" if verdict.hold else "new"] += 1
    gone = session.scalars(
        select(m.NewsClaim).where(
            m.NewsClaim.article_id == v.article.id,
            m.NewsClaim.claim_key.not_in(produced or {""}),
            m.NewsClaim.status != "withdrawn",
        )
    ).all()
    for claim in gone:
        # Only the outlet takes a statement back: while its quote is still in the text, a
        # re-read that missed it changes nothing (owner, 2026-11-27).
        if norm_text(claim.quote) in v.normal:
            counts["kept:quote_still_there"] += 1
            continue
        claim.status, claim.withdrawn_at = "withdrawn", v.first_seen
        counts["withdrawn"] += 1
    session.flush()
    return counts


def _same_statement(session: Session, v: Version, a: Accepted) -> m.NewsClaim | None:
    """This article's standing claim saying the same thing (player, match, kind, value)
    in a quote the version still contains: a re-read that quotes it differently is not
    a new report, so the earlier claim keeps its times."""
    for claim in session.scalars(
        select(m.NewsClaim)
        .where(
            m.NewsClaim.article_id == v.article.id,
            m.NewsClaim.player_id == a.player_id,
            m.NewsClaim.fixture_id == a.fixture_id,
            m.NewsClaim.kind == a.kind,
            m.NewsClaim.value == a.value,
            m.NewsClaim.status.in_(("active", "held")),
        )
        .order_by(m.NewsClaim.id)
    ):
        if norm_text(claim.quote) in v.normal:
            return claim
    return None
