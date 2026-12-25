"""The data model: the shared data plane (one copy of the game for everyone) and, from
slice 5, the per-user plane (design: "Two data planes").

Per-user entities carry `user_id` (premise 5); their child rows cascade with them.
Rules never live here: the season `Ruleset` YAML in the engine is the source (D8);
`ruleset_version` only records which versions solves used.

Every normalized row says where it came from: `provenance`, the `raw_payload` it was
parsed from (D4), the parser version, and for the one-time import its legacy id.
Market prices, clubs and market membership are point-in-time `market_listing` rows,
so a draft pool can be rebuilt exactly as of any moment.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

PROVENANCES = ("legacy_import", "scorito", "odds_api", "footystats", "topscout", "manual")
POSITIONS = ("GK", "DEF", "MID", "FWD")
# Availability comes from Scorito and from two server-reachable sites (slice 3). The table
# has its own check: widening the shared provenance check would need a DROP CONSTRAINT.
AVAILABILITY_SOURCES = ("scorito", "blessuresenschorsingen", "fcupdate", "manual")
AVAILABILITY_STATUSES = ("available", "doubtful", "out")
AVAILABILITY_REASONS = ("injury", "suspension", "illness", "other", "unknown")
ALERT_SEVERITIES = ("info", "warning", "critical")
LINEUP_SOURCES = ("scorito", "sportsgambler")
LINEUP_KINDS = ("predicted", "confirmed")
# Per-match expected goals (ideas 8 and 9), with their own check like availability's.
XG_SOURCES = ("fotmob",)
# Per-user plane (slice 5).
ROSTER_SOURCES = ("draft_commit", "import", "transfer", "manual")
SYNC_VIAS = ("bookmarklet", "post", "paste", "telegram", "manual", "laravel")
SELECTION_STATUSES = ("recommended", "submitted", "locked", "scored")
SLOT_ROLES = ("xi", "bench", "tribune")
LOGIN_PURPOSES = ("login", "join")
# The news layer (slice 7, docs/designs/news-layer.md).
NEWS_KINDS = ("club_blog", "roundup", "official", "local_paper")
NEWS_DISCOVERY = ("rss", "sitemap", "listing")
NEWS_TRUST = ("watch", "trusted", "dropped")
NEWS_PAUSES = ("owner", "robots")
NEWS_ARTICLE_STATUSES = (
    "pending",  # discovered, not fetched yet
    "fetched",  # stored and parsed; extraction not tried yet
    "irrelevant",  # the cheap filter found no player or lineup word: no LLM call
    "waiting_key",  # the switch is on but there is no API key (R6)
    "waiting_budget",  # the month's cap is spent
    "waiting_eval",  # no passing eval for this prompt, model and golden set (R17)
    "extracted",
    "extract_failed",  # retries spent, a refusal or schema-invalid output (R5)
    "fetch_failed",  # the guard refused it, or the site kept failing
)
NEWS_CLAIM_KINDS = ("availability", "role")
NEWS_VALUES = ("out", "doubtful", "available", "start", "bench", "not_in_squad")
NEWS_REASONS = ("injury", "illness", "suspension", "personal", "rotation", "form", "other")
NEWS_CLAIM_STATUSES = ("active", "superseded", "held", "withdrawn")
NEWS_REJECT_REASONS = (
    "unmatched_player",
    "no_fixture",
    "quote_not_found",
    "unsupported_value",
    "past_match",
)

# Deterministic constraint names, so expand/contract migrations can name what they touch.
NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)
    type_annotation_map = {  # noqa: RUF012 (SQLAlchemy reads it as a class attribute)
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        list[Any]: JSONB,
        Decimal: Numeric(),
    }


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def provenance_check() -> CheckConstraint:
    return CheckConstraint(_in("provenance", PROVENANCES), name="provenance")


class Provenanced:
    """Where a row came from. Imported legacy rows have no raw payload (D16)."""

    provenance: Mapped[str] = mapped_column(String(32))
    parser_version: Mapped[str | None] = mapped_column(String(32))
    legacy_id: Mapped[int | None] = mapped_column(BigInteger, index=True)

    @declared_attr
    def raw_payload_id(cls) -> Mapped[int | None]:
        return mapped_column(ForeignKey("raw_payload.id", ondelete="SET NULL"), index=True)

    @declared_attr.directive
    def __table_args__(cls) -> tuple:
        return (provenance_check(),)


class RawPayload(Base):
    """Everything fetched, stored before parsing, so a parser fix is a re-run (D4)."""

    __tablename__ = "raw_payload"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source: Mapped[str] = mapped_column(String(64))
    endpoint: Mapped[str] = mapped_column(Text)
    params_hash: Mapped[str] = mapped_column(String(64))
    content_hash: Mapped[str] = mapped_column(String(64))
    content_type: Mapped[str] = mapped_column(String(64), default="application/json")
    body: Mapped[bytes] = mapped_column(LargeBinary)
    fetched_by: Mapped[str] = mapped_column(String(64))
    fetched_at: Mapped[datetime]
    parsed_at: Mapped[datetime | None]
    parse_error: Mapped[str | None] = mapped_column(Text)
    # Slice 3: the request as the fetcher described it (path ids, query, context such as the
    # market round a batch of matches belongs to). `params_hash` is its canonical hash.
    params: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    # The same content fetched again only moves this: it is what "data as of" means.
    last_seen_at: Mapped[datetime | None]
    parser_version: Mapped[str | None] = mapped_column(String(32))
    # News pages only (2026-12-09): when retention emptied `body` (`news.prune_pages`). The
    # row, its hashes and what was parsed from it stay; a pruned payload is never parsed.
    pruned_at: Mapped[datetime | None]
    __table_args__ = (
        UniqueConstraint("source", "endpoint", "params_hash", "content_hash"),
        Index("ix_raw_payload_source_fetched_at", "source", "fetched_at"),
    )


class RulesetVersion(Base):
    """Every ruleset version a solve ran under, by content hash (D8, D9)."""

    __tablename__ = "ruleset_version"
    id: Mapped[int] = mapped_column(primary_key=True)
    season_slug: Mapped[str] = mapped_column(String(16))
    version: Mapped[int]
    content_hash: Mapped[str] = mapped_column(String(64), unique=True)
    body: Mapped[dict[str, Any]]
    first_seen_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Season(Provenanced, Base):
    __tablename__ = "season"
    id: Mapped[int] = mapped_column(primary_key=True)
    slug: Mapped[str] = mapped_column(String(16), unique=True)  # "2026-27", as the ruleset
    name: Mapped[str] = mapped_column(String(64))
    year_start: Mapped[int] = mapped_column(SmallInteger)
    scorito_event_id: Mapped[int | None]
    scorito_market_id: Mapped[int | None]


class Round(Provenanced, Base):
    """A Scorito market round. Deadlines are data; which rounds are locked is ruleset."""

    __tablename__ = "round"
    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("season.id", ondelete="CASCADE"))
    number: Mapped[int] = mapped_column(SmallInteger)
    name: Mapped[str] = mapped_column(String(32))
    deadline_at: Mapped[datetime | None]
    starts_at: Mapped[datetime | None]
    scorito_market_round_id: Mapped[int | None] = mapped_column(unique=True)
    # Scorito's own captain factor, kept for the ruleset parity check (D8).
    scorito_captain_factor: Mapped[int | None] = mapped_column(SmallInteger)
    # Slice 3. Points are final after `definitive_at`. The match of the week is kept as
    # Scorito's match id, so it never depends on which payload was parsed first.
    definitive_at: Mapped[datetime | None]
    scorito_market_phase_id: Mapped[int | None]
    scorito_game_phase_id: Mapped[int | None]
    scorito_match_of_week_id: Mapped[int | None]
    __table_args__ = (
        provenance_check(),
        UniqueConstraint("season_id", "number"),
    )


class Club(Provenanced, Base):
    __tablename__ = "club"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    short_name: Mapped[str] = mapped_column(String(8), unique=True)
    scorito_team_id: Mapped[int | None] = mapped_column(unique=True)
    aliases: Mapped[list[Any]] = mapped_column(default=list)


class Player(Provenanced, Base):
    __tablename__ = "player"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    display_name: Mapped[str | None] = mapped_column(String(128))
    birth_date: Mapped[date | None] = mapped_column(Date)
    nationality: Mapped[str | None] = mapped_column(String(8))
    scorito_player_id: Mapped[int | None] = mapped_column(unique=True)


class MarketListing(Provenanced, Base):
    """A player on the Scorito market at a price, club and position, between two moments.

    A draft pool as of T is every listing with valid_from <= T < valid_to (or open).
    A player who leaves the market simply has no open listing (Ueda, 2026-09-01).
    """

    __tablename__ = "market_listing"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("season.id", ondelete="CASCADE"))
    player_id: Mapped[int] = mapped_column(ForeignKey("player.id", ondelete="CASCADE"))
    club_id: Mapped[int] = mapped_column(ForeignKey("club.id"))
    position: Mapped[str] = mapped_column(String(3))
    price: Mapped[int]
    valid_from: Mapped[datetime]
    valid_to: Mapped[datetime | None]
    scorito_team_player_id: Mapped[int | None]
    # Scorito's contract row: one price at one club from start to end (slice 3).
    scorito_contract_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    __table_args__ = (
        provenance_check(),
        CheckConstraint(_in("position", POSITIONS), name="position"),
        CheckConstraint("valid_to IS NULL OR valid_to > valid_from", name="interval"),
        CheckConstraint("price > 0", name="price"),
        Index("ix_market_listing_season_window", "season_id", "valid_from", "valid_to"),
        Index("ix_market_listing_player_from", "player_id", "valid_from"),
    )


class Fixture(Provenanced, Base):
    __tablename__ = "fixture"
    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("season.id", ondelete="CASCADE"))
    round_id: Mapped[int | None] = mapped_column(ForeignKey("round.id"), index=True)
    home_club_id: Mapped[int] = mapped_column(ForeignKey("club.id"))
    away_club_id: Mapped[int] = mapped_column(ForeignKey("club.id"))
    kickoff_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(String(16))
    home_score: Mapped[int | None] = mapped_column(SmallInteger)
    away_score: Mapped[int | None] = mapped_column(SmallInteger)
    scorito_match_id: Mapped[int | None] = mapped_column(unique=True)


class Appearance(Provenanced, Base):
    __tablename__ = "appearance"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    fixture_id: Mapped[int] = mapped_column(ForeignKey("fixture.id", ondelete="CASCADE"))
    player_id: Mapped[int] = mapped_column(ForeignKey("player.id", ondelete="CASCADE"), index=True)
    club_id: Mapped[int] = mapped_column(ForeignKey("club.id"))
    minutes: Mapped[int] = mapped_column(SmallInteger)
    started: Mapped[bool]
    goals: Mapped[int] = mapped_column(SmallInteger, default=0)
    assists: Mapped[int] = mapped_column(SmallInteger, default=0)
    own_goals: Mapped[int] = mapped_column(SmallInteger, default=0)
    penalties_scored: Mapped[int] = mapped_column(SmallInteger, default=0)
    penalties_missed: Mapped[int] = mapped_column(SmallInteger, default=0)
    penalties_saved: Mapped[int] = mapped_column(SmallInteger, default=0)
    yellow_cards: Mapped[int] = mapped_column(SmallInteger, default=0)
    red_cards: Mapped[int] = mapped_column(SmallInteger, default=0)
    clean_sheet: Mapped[bool] = mapped_column(default=False)
    goals_conceded: Mapped[int] = mapped_column(SmallInteger, default=0)
    xg: Mapped[Decimal | None]
    xa: Mapped[Decimal | None]
    points_total: Mapped[int | None]  # official Scorito points
    __table_args__ = (
        provenance_check(),
        UniqueConstraint("fixture_id", "player_id"),
    )


class PointsBreakdown(Base):
    """Scorito's official points per category. Legacy rows have no payload; rows from the
    `scorito.points` adapter carry theirs (slice 3)."""

    __tablename__ = "points_breakdown"
    appearance_id: Mapped[int] = mapped_column(
        ForeignKey("appearance.id", ondelete="CASCADE"), primary_key=True
    )
    points_type: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    points: Mapped[int]
    parser_version: Mapped[str | None] = mapped_column(String(32))
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payload.id", ondelete="SET NULL"), index=True
    )


class OddsQuote(Provenanced, Base):
    """A bookmaker price as fetched. `fetched_at` is what keeps backtests cutoff-safe."""

    __tablename__ = "odds_quote"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    fixture_id: Mapped[int] = mapped_column(ForeignKey("fixture.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(32))
    bookmaker: Mapped[str | None] = mapped_column(String(64))
    market_type: Mapped[str] = mapped_column(String(32))
    selection: Mapped[str] = mapped_column(String(32))
    line: Mapped[Decimal | None]
    decimal_odds: Mapped[Decimal]
    fetched_at: Mapped[datetime]
    __table_args__ = (
        provenance_check(),
        Index("ix_odds_quote_fixture_fetched", "fixture_id", "fetched_at"),
    )


class FixtureXg(Base):
    """Each side's expected goals in one played fixture, as FotMob publishes them (Opta's
    model) from the final whistle (ideas 8 and 9, docs/backtest.md)."""

    __tablename__ = "fixture_xg"
    id: Mapped[int] = mapped_column(primary_key=True)
    fixture_id: Mapped[int] = mapped_column(
        ForeignKey("fixture.id", ondelete="CASCADE"), unique=True
    )
    fotmob_match_id: Mapped[int] = mapped_column(unique=True)
    home_xg: Mapped[Decimal]
    away_xg: Mapped[Decimal]
    home_npxg: Mapped[Decimal | None]
    away_npxg: Mapped[Decimal | None]
    provenance: Mapped[str] = mapped_column(String(32))
    parser_version: Mapped[str | None] = mapped_column(String(32))
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payload.id", ondelete="SET NULL"), index=True
    )
    __table_args__ = (CheckConstraint(_in("provenance", XG_SOURCES), name="provenance"),)


class AppearanceXg(Base):
    """One player's expected goals and assists in one fixture, as FotMob lists him.
    `player_id` stays None while his name matches none of ours (a reparse retries)."""

    __tablename__ = "appearance_xg"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    fixture_id: Mapped[int] = mapped_column(ForeignKey("fixture.id", ondelete="CASCADE"))
    club_id: Mapped[int] = mapped_column(ForeignKey("club.id"))
    fotmob_player_id: Mapped[int]
    name: Mapped[str] = mapped_column(String(128))
    player_id: Mapped[int | None] = mapped_column(
        ForeignKey("player.id", ondelete="CASCADE"), index=True
    )
    minutes: Mapped[int] = mapped_column(SmallInteger)
    xg: Mapped[Decimal]
    npxg: Mapped[Decimal | None]
    xa: Mapped[Decimal]
    provenance: Mapped[str] = mapped_column(String(32))
    parser_version: Mapped[str | None] = mapped_column(String(32))
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payload.id", ondelete="SET NULL"), index=True
    )
    __table_args__ = (
        CheckConstraint(_in("provenance", XG_SOURCES), name="provenance"),
        UniqueConstraint("fixture_id", "fotmob_player_id"),
    )


class PlayerSeasonStat(Provenanced, Base):
    """A season-aggregate snapshot. `as_of` is when it was fetched: a snapshot taken after
    a backtest fold's deadline must never feed that fold."""

    __tablename__ = "player_season_stat"
    id: Mapped[int] = mapped_column(primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("player.id", ondelete="CASCADE"))
    season_id: Mapped[int] = mapped_column(ForeignKey("season.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(32))
    as_of: Mapped[datetime]
    stats: Mapped[dict[str, Any]]
    __table_args__ = (
        provenance_check(),
        UniqueConstraint("player_id", "season_id", "source", "as_of"),
    )


class ClubSeasonStat(Provenanced, Base):
    __tablename__ = "club_season_stat"
    id: Mapped[int] = mapped_column(primary_key=True)
    club_id: Mapped[int] = mapped_column(ForeignKey("club.id", ondelete="CASCADE"))
    season_id: Mapped[int] = mapped_column(ForeignKey("season.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(32))
    as_of: Mapped[datetime]
    stats: Mapped[dict[str, Any]]
    __table_args__ = (
        provenance_check(),
        UniqueConstraint("club_id", "season_id", "source", "as_of"),
    )


class ProjectionRun(Provenanced, Base):
    """Immutable once completed. Legacy runs are the backtest baseline (D3, T5)."""

    __tablename__ = "projection_run"
    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("season.id", ondelete="CASCADE"))
    purpose: Mapped[str] = mapped_column(String(16))
    model: Mapped[str] = mapped_column(String(64))
    as_of: Mapped[datetime | None]
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    completed_at: Mapped[datetime | None]
    # Set by `topscout reparse` when data this run may have read was re-parsed (D4).
    stale_since: Mapped[datetime | None]
    stale_reason: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        provenance_check(),
        CheckConstraint(_in("purpose", ("draft", "backtest")), name="purpose"),
    )


class PlayerRoundProjection(Base):
    __tablename__ = "player_round_projection"
    projection_run_id: Mapped[int] = mapped_column(
        ForeignKey("projection_run.id", ondelete="CASCADE"), primary_key=True
    )
    player_id: Mapped[int] = mapped_column(
        ForeignKey("player.id", ondelete="CASCADE"), primary_key=True
    )
    round_id: Mapped[int] = mapped_column(
        ForeignKey("round.id", ondelete="CASCADE"), primary_key=True
    )
    xp: Mapped[Decimal]
    p_start: Mapped[Decimal | None]
    p_play: Mapped[Decimal | None]
    band: Mapped[Decimal | None]
    expected_minutes: Mapped[Decimal | None]
    components: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class BacktestRun(Provenanced, Base):
    __tablename__ = "backtest_run"
    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("season.id", ondelete="CASCADE"))
    policy_version: Mapped[str] = mapped_column(String(64))
    params: Mapped[dict[str, Any]] = mapped_column(default=dict)
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    passed: Mapped[bool | None]
    completed_at: Mapped[datetime | None]


class BacktestFold(Base):
    """One rolling-origin fold: project at a round's deadline, score that round."""

    __tablename__ = "backtest_fold"
    id: Mapped[int] = mapped_column(primary_key=True)
    backtest_run_id: Mapped[int] = mapped_column(ForeignKey("backtest_run.id", ondelete="CASCADE"))
    round_id: Mapped[int] = mapped_column(ForeignKey("round.id", ondelete="CASCADE"))
    projection_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("projection_run.id", ondelete="SET NULL")
    )
    deadline_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(String(16))
    skip_reason: Mapped[str | None] = mapped_column(Text)
    coverage: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    legacy_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    # Slice 4: the fold's realized points, hindsight optimum and picks (gate audit trail).
    metrics: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    __table_args__ = (UniqueConstraint("backtest_run_id", "round_id"),)


class GamePhase(Provenanced, Base):
    """Scorito's half-season: budget, squad shape, selection window and golden subs.

    Kept for the ruleset parity check (D8). It never overrides the ruleset: Scorito's own
    `gamePhase` has disagreed with its info page on the second-half lock.
    """

    __tablename__ = "game_phase"
    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("season.id", ondelete="CASCADE"))
    scorito_game_phase_id: Mapped[int] = mapped_column(unique=True)
    budget: Mapped[int]
    squad: Mapped[dict[str, Any]]
    max_per_club: Mapped[int] = mapped_column(SmallInteger)
    opens_at: Mapped[datetime | None]
    deadline_at: Mapped[datetime | None]
    golden_subs: Mapped[int] = mapped_column(SmallInteger)
    golden_sub_bonus: Mapped[int]
    scorito_market_phase_ids: Mapped[list[Any]] = mapped_column(default=list)


class AvailabilitySignal(Base):
    """One source's view of one player's availability, as a stream of changes.

    A row is written when a source's statement about a player changes; seeing the same
    statement again only moves `last_seen_at`. A player a complete source list no longer
    mentions gets an `available` row. Unmatched names keep `player_id` empty and show up
    in the admin view instead of being dropped.
    """

    __tablename__ = "availability_signal"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("season.id", ondelete="CASCADE"))
    player_id: Mapped[int | None] = mapped_column(ForeignKey("player.id", ondelete="CASCADE"))
    club_id: Mapped[int | None] = mapped_column(ForeignKey("club.id"))
    round_id: Mapped[int | None] = mapped_column(ForeignKey("round.id", ondelete="SET NULL"))
    source: Mapped[str] = mapped_column(String(32))
    subject: Mapped[str] = mapped_column(String(160))  # player id, else the source's own key
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(16))
    play_probability: Mapped[Decimal | None] = mapped_column(Numeric(4, 3))
    expected_return: Mapped[date | None] = mapped_column(Date)
    detail: Mapped[str | None] = mapped_column(Text)
    source_player_name: Mapped[str | None] = mapped_column(String(128))
    observed_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    content_hash: Mapped[str] = mapped_column(String(64))
    provenance: Mapped[str] = mapped_column(String(32))
    parser_version: Mapped[str | None] = mapped_column(String(32))
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payload.id", ondelete="SET NULL"), index=True
    )
    __table_args__ = (
        CheckConstraint(_in("provenance", AVAILABILITY_SOURCES), name="provenance"),
        CheckConstraint(_in("source", AVAILABILITY_SOURCES), name="source"),
        CheckConstraint(_in("status", AVAILABILITY_STATUSES), name="status"),
        CheckConstraint(f"reason IS NULL OR {_in('reason', AVAILABILITY_REASONS)}", name="reason"),
        CheckConstraint(
            "play_probability IS NULL OR play_probability BETWEEN 0 AND 1", name="probability"
        ),
        Index("ix_availability_signal_subject", "source", "subject", "observed_at"),
        Index("ix_availability_signal_player_observed", "player_id", "observed_at"),
    )


class IngestToken(Base):
    """A narrow, revocable credential (D7). Only its SHA-256 is stored; the token itself
    is shown once, by `topscout token create`."""

    __tablename__ = "ingest_token"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    scope: Mapped[str] = mapped_column(String(16), default="ingest")
    # Adapter-key prefixes this token may upload, e.g. ["scorito."].
    sources: Mapped[list[Any]] = mapped_column(default=list)
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]
    __table_args__ = (CheckConstraint(_in("scope", ("ingest",)), name="scope"),)


class OpsAlert(Base):
    """Something the owner must look at: a parity mismatch, stale agent data, a parse
    error. One open row per (kind, key); it resolves itself when the cause goes away."""

    __tablename__ = "ops_alert"
    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(32))
    key: Mapped[str] = mapped_column(String(160))
    severity: Mapped[str] = mapped_column(String(16))
    summary: Mapped[str] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(default=dict)
    first_seen_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    resolved_at: Mapped[datetime | None]
    notified_at: Mapped[datetime | None]
    # The owner has seen it and accepts it for now (the known lock-date conflict): it
    # stays open and listed, but no longer fails the owner-alerts check. A changed
    # summary clears it, so a new development alerts again.
    acknowledged_at: Mapped[datetime | None]
    __table_args__ = (
        CheckConstraint(_in("severity", ALERT_SEVERITIES), name="severity"),
        Index(
            "uq_ops_alert_open",
            "kind",
            "key",
            unique=True,
            postgresql_where=text("resolved_at IS NULL"),
        ),
    )


class RoundDeadlineChange(Base):
    """A round's deadline moved (a postponed first match moves it to the next first
    match). Alerts are keyed on (round, deadline), so a move restarts the countdown."""

    __tablename__ = "round_deadline_change"
    id: Mapped[int] = mapped_column(primary_key=True)
    round_id: Mapped[int] = mapped_column(ForeignKey("round.id", ondelete="CASCADE"), index=True)
    previous_at: Mapped[datetime | None]
    deadline_at: Mapped[datetime | None]
    observed_at: Mapped[datetime]
    provenance: Mapped[str] = mapped_column(String(32))
    parser_version: Mapped[str | None] = mapped_column(String(32))
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payload.id", ondelete="SET NULL"), index=True
    )
    __table_args__ = (provenance_check(),)


class Lineup(Base):
    """One version of one source's lineup for one fixture: predicted days ahead, confirmed
    ~30-60 minutes before kickoff. A new row only when the lineup changes, so what was
    known before a deadline stays reconstructable (backtests)."""

    __tablename__ = "lineup"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    fixture_id: Mapped[int] = mapped_column(ForeignKey("fixture.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(16))
    formation_home: Mapped[str | None] = mapped_column(String(16))
    formation_away: Mapped[str | None] = mapped_column(String(16))
    observed_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    content_hash: Mapped[str] = mapped_column(String(64))
    provenance: Mapped[str] = mapped_column(String(32))
    parser_version: Mapped[str | None] = mapped_column(String(32))
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payload.id", ondelete="SET NULL"), index=True
    )
    # Whether this version lists each side's bench (slice 7, R24): a confirmed XI without
    # a bench can't prove a player is out of the squad. None on rows from before 0013.
    bench_listed_home: Mapped[bool | None]
    bench_listed_away: Mapped[bool | None]
    __table_args__ = (
        CheckConstraint(_in("source", LINEUP_SOURCES), name="source"),
        CheckConstraint(_in("provenance", LINEUP_SOURCES), name="provenance"),
        CheckConstraint(_in("kind", LINEUP_KINDS), name="kind"),
        Index("ix_lineup_fixture_source_observed", "fixture_id", "source", "observed_at"),
    )


class LineupPlayer(Base):
    __tablename__ = "lineup_player"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    lineup_id: Mapped[int] = mapped_column(ForeignKey("lineup.id", ondelete="CASCADE"), index=True)
    side: Mapped[str] = mapped_column(String(4))
    role: Mapped[str] = mapped_column(String(8))
    player_id: Mapped[int | None] = mapped_column(
        ForeignKey("player.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(128))
    shirt: Mapped[int | None] = mapped_column(SmallInteger)
    __table_args__ = (
        CheckConstraint(_in("side", ("home", "away")), name="side"),
        CheckConstraint(_in("role", ("starting", "bench")), name="role"),
    )


# --- the per-user plane (slice 5) ---------------------------------------------------------
#
# Every per-user entity carries `user_id` (premise 5); child rows (roster players,
# selection slots) belong to their parent and cascade with it. "user" is reserved in
# Postgres, hence `app_user`.


class AppUser(Base):
    __tablename__ = "app_user"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)  # stored lowercased
    display_name: Mapped[str | None] = mapped_column(String(64))
    is_owner: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_login_at: Mapped[datetime | None]
    disabled_at: Mapped[datetime | None]
    # "Koppel Telegram" on the week page, waved away: it stays in Instellingen.
    telegram_prompt_dismissed_at: Mapped[datetime | None]


class LoginToken(Base):
    """A magic link: single use, short-lived, only its hash stored. A `join` link carries
    the league it was requested for and creates the user when it is used."""

    __tablename__ = "login_token"
    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    purpose: Mapped[str] = mapped_column(String(8))
    email: Mapped[str] = mapped_column(String(254))
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    league_id: Mapped[int | None] = mapped_column(ForeignKey("league.id", ondelete="CASCADE"))
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None]
    requested_from: Mapped[str | None] = mapped_column(String(64))
    __table_args__ = (
        CheckConstraint(_in("purpose", LOGIN_PURPOSES), name="purpose"),
        Index("ix_login_token_email_created", "email", "created_at"),
    )


class AccessRequest(Base):
    """An address that asked for a sign-in link without an account or an invite. The
    visitor isn't told; the owner invites or dismisses it on the admin page. Deleted
    once invited, or 30 days after the last attempt."""

    __tablename__ = "access_request"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True)  # stored lowercased
    attempts: Mapped[int] = mapped_column(default=1, server_default="1")
    first_requested_at: Mapped[datetime]
    last_requested_at: Mapped[datetime]
    notified_at: Mapped[datetime | None]  # when the owner was mailed about it
    dismissed_at: Mapped[datetime | None]


class UserSession(Base):
    """A signed-in browser: the cookie holds the token, the table its hash."""

    __tablename__ = "user_session"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None]
    user_agent: Mapped[str | None] = mapped_column(String(256))


class League(Base):
    """An invite group. v1 shares nothing between members (owner, 2026-09-24): joining
    only needs the owner's invite code."""

    __tablename__ = "league"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    invite_code: Mapped[str] = mapped_column(String(32), unique=True)
    owner_user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    scorito_poule_id: Mapped[int | None]
    max_members: Mapped[int] = mapped_column(SmallInteger, default=12, server_default="12")
    invites_closed_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class LeagueMember(Base):
    __tablename__ = "league_member"
    league_id: Mapped[int] = mapped_column(
        ForeignKey("league.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True
    )
    joined_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Team(Base):
    """A user's real Scorito entry: one per user per season in v1."""

    __tablename__ = "team"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    season_id: Mapped[int] = mapped_column(ForeignKey("season.id", ondelete="CASCADE"))
    name: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    last_synced_at: Mapped[datetime | None]
    # How many golden subs the user says they used, and a round of the half they said it
    # in: it counts for that half only (each half has its own subs).
    golden_subs_used: Mapped[int | None] = mapped_column(SmallInteger)
    golden_subs_used_round: Mapped[int | None] = mapped_column(SmallInteger)
    # The weekly rebuild's Altijd / Nooit kiezen (slice 8, W17): player id -> {"c": "lock" |
    # "block", "round": set in, "for": the player a hand pick replaced}. They carry over to
    # the next round until removed; `coach/rebuild.py` owns them.
    rebuild_choices: Mapped[dict[str, Any]] = mapped_column(
        default=dict, server_default=text("'{}'::jsonb")
    )
    __table_args__ = (UniqueConstraint("user_id", "season_id"),)


class TeamSync(Base):
    """Every team upload as received (bookmarklet, direct POST, paste, the squad picker),
    stored before it is applied, like `raw_payload` for the shared plane. The same
    content again only moves `last_seen_at`."""

    __tablename__ = "team_sync"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    team_id: Mapped[int] = mapped_column(ForeignKey("team.id", ondelete="CASCADE"))
    via: Mapped[str] = mapped_column(String(16))
    content_hash: Mapped[str] = mapped_column(String(64))
    body: Mapped[dict[str, Any]]
    round_id: Mapped[int | None] = mapped_column(ForeignKey("round.id", ondelete="SET NULL"))
    received_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    error: Mapped[str | None] = mapped_column(Text)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    __table_args__ = (
        CheckConstraint(_in("via", SYNC_VIAS), name="via"),
        UniqueConstraint("team_id", "content_hash"),
    )


class TeamRoster(Base):
    """A committed 18, versioned. Only a real commitment creates one (a sync showing a
    different 18, a draft commit, a transfer), never a what-if."""

    __tablename__ = "team_roster"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    team_id: Mapped[int] = mapped_column(ForeignKey("team.id", ondelete="CASCADE"))
    effective_round: Mapped[int] = mapped_column(SmallInteger)
    source: Mapped[str] = mapped_column(String(16))
    sync_id: Mapped[int | None] = mapped_column(ForeignKey("team_sync.id", ondelete="SET NULL"))
    golden_subs_used: Mapped[int | None] = mapped_column(SmallInteger)
    created_at: Mapped[datetime]
    __table_args__ = (
        CheckConstraint(_in("source", ROSTER_SOURCES), name="source"),
        Index("ix_team_roster_team_created", "team_id", "created_at"),
    )


class TeamRosterPlayer(Base):
    __tablename__ = "team_roster_player"
    roster_id: Mapped[int] = mapped_column(
        ForeignKey("team_roster.id", ondelete="CASCADE"), primary_key=True
    )
    player_id: Mapped[int] = mapped_column(
        ForeignKey("player.id", ondelete="CASCADE"), primary_key=True
    )


class Recommendation(Base):
    """What the engine advised a team for a round, from one projection run. Immutable: a
    new row only when the answer changes; `checked_run_id` is the latest run that gave
    the same answer. Deterministic (D9): the same run and roster give the same row."""

    __tablename__ = "recommendation"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    team_id: Mapped[int] = mapped_column(ForeignKey("team.id", ondelete="CASCADE"))
    round_id: Mapped[int] = mapped_column(ForeignKey("round.id", ondelete="CASCADE"))
    roster_id: Mapped[int] = mapped_column(ForeignKey("team_roster.id", ondelete="CASCADE"))
    projection_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("projection_run.id", ondelete="SET NULL")
    )
    checked_run_id: Mapped[int | None] = mapped_column(
        ForeignKey("projection_run.id", ondelete="SET NULL")
    )
    ruleset_version: Mapped[int]
    ruleset_hash: Mapped[str] = mapped_column(String(64))
    engine_version: Mapped[str] = mapped_column(String(32))
    answer_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))
    starters: Mapped[list[Any]] = mapped_column(default=list)
    bench: Mapped[list[Any]] = mapped_column(default=list)
    tribune: Mapped[list[Any]] = mapped_column(default=list)
    captain_player_id: Mapped[int | None] = mapped_column(ForeignKey("player.id"))
    prediction: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    expected_points: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    detail: Mapped[dict[str, Any]] = mapped_column(default=dict)
    created_at: Mapped[datetime]
    checked_at: Mapped[datetime]
    __table_args__ = (
        CheckConstraint(_in("status", ("ok", "no_lineup")), name="status"),
        Index("ix_recommendation_team_round", "team_id", "round_id", "created_at"),
    )


class GoldenSubSearch(Base):
    """The golden-sub calculator's "Zoek de beste met mijn schattingen" (docs/web.md): the
    engine's transfer solve on xp with the user's own return rounds. Private to the user,
    never read by the advice, deleted after a day."""

    __tablename__ = "golden_sub_search"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"), index=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("team.id", ondelete="CASCADE"))
    round_id: Mapped[int] = mapped_column(ForeignKey("round.id", ondelete="CASCADE"))
    projection_run_id: Mapped[int] = mapped_column(
        ForeignKey("projection_run.id", ondelete="CASCADE")
    )
    returns: Mapped[dict[str, Any]] = mapped_column(default=dict)  # player id -> round | None
    subs_left: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[str] = mapped_column(String(16))
    result: Mapped[list[Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]
    __table_args__ = (CheckConstraint(_in("status", ("queued", "done", "failed")), name="status"),)


class RoundSelection(Base):
    """A team's round: recommended -> submitted (a sync before the deadline, provisional)
    -> locked (a sync after it) -> scored. Without a post-deadline sync the round is
    scored on the last provisional lineup and marked unconfirmed. Points are lineup
    points from the shared per-player points; the prediction is scored separately.
    `coach/round_selection.py` owns it: its life and the questions asked of it."""

    __tablename__ = "round_selection"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    team_id: Mapped[int] = mapped_column(ForeignKey("team.id", ondelete="CASCADE"))
    round_id: Mapped[int] = mapped_column(ForeignKey("round.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16))
    roster_id: Mapped[int | None] = mapped_column(ForeignKey("team_roster.id", ondelete="SET NULL"))
    captain_player_id: Mapped[int | None] = mapped_column(ForeignKey("player.id"))
    prediction: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    source: Mapped[str | None] = mapped_column(String(16))
    sync_id: Mapped[int | None] = mapped_column(ForeignKey("team_sync.id", ondelete="SET NULL"))
    submitted_at: Mapped[datetime | None]
    locked_at: Mapped[datetime | None]
    # The advice this round is judged against: the last recommendation before the deadline.
    recommendation_id: Mapped[int | None] = mapped_column(
        ForeignKey("recommendation.id", ondelete="SET NULL")
    )
    # The last recommendation the user was shown ("changed since you last looked").
    seen_recommendation_id: Mapped[int | None] = mapped_column(
        ForeignKey("recommendation.id", ondelete="SET NULL")
    )
    points_actual: Mapped[Decimal | None] = mapped_column(Numeric(8, 1))
    prediction_points: Mapped[int | None]
    recommended_points: Mapped[Decimal | None] = mapped_column(Numeric(8, 1))
    recommended_prediction_points: Mapped[int | None]
    unconfirmed: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    scored_at: Mapped[datetime | None]
    updated_at: Mapped[datetime]
    __table_args__ = (
        CheckConstraint(_in("status", SELECTION_STATUSES), name="status"),
        UniqueConstraint("team_id", "round_id"),
    )


class RoundRebuild(Base):
    """The weekly rebuild of one free round for one team (slice 8, round mode,
    docs/designs/weekly-draft.md). `coach/rebuild.py` owns it.

    - `revision` goes up on every write; a write that saw an older one is refused (R11).
    - `base_roster_id`: the 18 the changes count from when "aanpassen" corrected it (R3);
      otherwise the roster newest at the previous round's deadline.
    - `draft`: the last good best 18, shown "niet bijgewerkt" when a solve fails (R4).
    - `adopted`: the 18 "Alles overnemen" made the squad, with its time (W6, W9).
    - `ticks`: the changes done in Scorito, [{"out": id | None, "in": id}] (W5, R9);
      `steps`: the ticks after them: "lineup", "captain", "prediction".
    - `notes`: one-off lines (a carried choice that dropped off, W17)."""

    __tablename__ = "round_rebuild"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("team.id", ondelete="CASCADE"))
    round_id: Mapped[int] = mapped_column(ForeignKey("round.id", ondelete="CASCADE"))
    revision: Mapped[int] = mapped_column(default=0, server_default=text("0"))
    base_roster_id: Mapped[int | None] = mapped_column(
        ForeignKey("team_roster.id", ondelete="SET NULL")
    )
    draft: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    adopted: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    ticks: Mapped[list[Any]] = mapped_column(default=list, server_default=text("'[]'::jsonb"))
    steps: Mapped[list[Any]] = mapped_column(default=list, server_default=text("'[]'::jsonb"))
    notes: Mapped[list[Any]] = mapped_column(default=list, server_default=text("'[]'::jsonb"))
    lineup_cleared_at: Mapped[datetime | None]
    updated_at: Mapped[datetime]
    __table_args__ = (UniqueConstraint("team_id", "round_id"),)


class RoundSelectionSlot(Base):
    __tablename__ = "round_selection_slot"
    selection_id: Mapped[int] = mapped_column(
        ForeignKey("round_selection.id", ondelete="CASCADE"), primary_key=True
    )
    player_id: Mapped[int] = mapped_column(
        ForeignKey("player.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(8))
    __table_args__ = (CheckConstraint(_in("role", SLOT_ROLES), name="role"),)


class ImportToken(Base):
    """A user's import-only token for the direct-POST bookmarklet (D7): hashed,
    revocable, one active per user. It can upload that user's team and nothing else."""

    __tablename__ = "import_token"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime]
    last_used_at: Mapped[datetime | None]
    revoked_at: Mapped[datetime | None]


class NotificationPref(Base):
    __tablename__ = "notification_pref"
    user_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True
    )
    nudge: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    final_call: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    availability: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    deadline_moves: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    # Whether the captain starts, from the confirmed lineup of his match (2026-10-19).
    captain: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    # The captain early warning from trusted news sources (slice 7), its own switch.
    captain_news: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    # The advice you were sent changed materially before the deadline (2026-11-21).
    advice_changes: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    # The channels: Telegram once linked, email when switched on here (off by default).
    email: Mapped[bool] = mapped_column(default=False, server_default=text("false"))


class TelegramLink(Base):
    """A user's Telegram chat. Linking: the web app shows a one-time code (hashed here)
    as a t.me deep link; the bot's /start <code> binds the chat."""

    __tablename__ = "telegram_link"
    user_id: Mapped[int] = mapped_column(
        ForeignKey("app_user.id", ondelete="CASCADE"), primary_key=True
    )
    chat_id: Mapped[int | None] = mapped_column(BigInteger, unique=True)
    username: Mapped[str | None] = mapped_column(String(64))
    link_code_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    code_expires_at: Mapped[datetime | None]
    linked_at: Mapped[datetime | None]
    blocked_at: Mapped[datetime | None]  # the user blocked the bot: stop sending


class Notification(Base):
    """The outbox. `key` is the idempotency key: one row per reminder per (round,
    deadline), per availability change per user, per owner alert version. A row is
    rendered and sent when due, on the alerts queue; a reminder whose deadline moved is
    cancelled, never sent."""

    __tablename__ = "notification"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("app_user.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(32))
    key: Mapped[str] = mapped_column(String(200), unique=True)
    channel: Mapped[str] = mapped_column(String(16), default="telegram")
    due_at: Mapped[datetime]
    created_at: Mapped[datetime]
    context: Mapped[dict[str, Any]] = mapped_column(default=dict)
    body: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None]
    cancelled_at: Mapped[datetime | None]
    cancel_reason: Mapped[str | None] = mapped_column(String(64))
    attempts: Mapped[int] = mapped_column(SmallInteger, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        Index(
            "ix_notification_pending",
            "due_at",
            postgresql_where=text("sent_at IS NULL AND cancelled_at IS NULL"),
        ),
    )


class AvailabilityState(Base):
    """Shared: each player's effective availability (the most recent statement across
    sources, as the model reads it). A status change writes an `availability_change`,
    which fans out to the users who own the player: exactly one alert per change."""

    __tablename__ = "availability_state"
    player_id: Mapped[int] = mapped_column(
        ForeignKey("player.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(16))
    expected_return: Mapped[date | None] = mapped_column(Date)
    signal_id: Mapped[int | None] = mapped_column(
        ForeignKey("availability_signal.id", ondelete="SET NULL")
    )
    changed_at: Mapped[datetime]


class AvailabilityChange(Base):
    __tablename__ = "availability_change"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("player.id", ondelete="CASCADE"))
    previous_status: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(16))
    expected_return: Mapped[date | None] = mapped_column(Date)
    detail: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(32))
    signal_id: Mapped[int | None] = mapped_column(
        ForeignKey("availability_signal.id", ondelete="SET NULL")
    )
    changed_at: Mapped[datetime]
    fanned_out_at: Mapped[datetime | None]
    __table_args__ = (Index("ix_availability_change_player", "player_id", "changed_at"),)


# --- the news layer (slice 7, docs/designs/news-layer.md) ----------------------------------
#
# Club-close outlets, read by an LLM into quoted claims that code verifies. Articles are
# stored as raw payloads (`news.listing`, `news.article`) like every other source; the
# LLM's answers are cached apart from the parse (R2), so a reparse never calls it.


class NewsSource(Base):
    """An outlet the owner curates. Saved disabled; the owner enables it after "Test
    discovery" (R20). `revision` moves on every edit, pause, resume and trust change, so
    a queued job's result for an older revision is never applied (R28)."""

    __tablename__ = "news_source"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(128))
    base_url: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16))
    discovery: Mapped[str] = mapped_column(String(16))
    discovery_url: Mapped[str] = mapped_column(Text)
    # Hosts its articles live on besides the base URL's own (and its www. twin) (R1).
    hosts: Mapped[list[Any]] = mapped_column(default=list)
    # A listing page also links menus and tags: article links must match this, if set.
    link_pattern: Mapped[str | None] = mapped_column(Text)
    interval_min: Mapped[int] = mapped_column(SmallInteger, default=45)
    enabled: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    # Why collection is off (owner | robots); None with enabled off: never switched on.
    paused_reason: Mapped[str | None] = mapped_column(String(16))
    paused_at: Mapped[datetime | None]
    trust: Mapped[str] = mapped_column(String(16), default="watch", server_default="watch")
    # Set when the owner chose the trust state: the rule proposes nothing until cleared.
    trust_set_by_owner_at: Mapped[datetime | None]
    notes: Mapped[str | None] = mapped_column(Text)
    revision: Mapped[int] = mapped_column(default=1, server_default="1")
    # Discovery's own record, for the News tab and "bronnen bekeken om" (R25).
    last_discovery_attempt_at: Mapped[datetime | None]
    last_discovery_at: Mapped[datetime | None]
    last_discovery_links: Mapped[int | None]
    discovery_error: Mapped[str | None] = mapped_column(Text)
    discovery_failing_since: Mapped[datetime | None]
    # The owner pressed Resume; the worker re-checks robots.txt before it applies (R20).
    resume_requested_at: Mapped[datetime | None]
    # The latest queued admin job of each kind: revision, queued and done times, outcome.
    test_result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    resume_result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]
    __table_args__ = (
        CheckConstraint(_in("kind", NEWS_KINDS), name="kind"),
        CheckConstraint(_in("discovery", NEWS_DISCOVERY), name="discovery"),
        CheckConstraint(_in("trust", NEWS_TRUST), name="trust"),
        CheckConstraint(
            f"paused_reason IS NULL OR {_in('paused_reason', NEWS_PAUSES)}", name="paused_reason"
        ),
        CheckConstraint("interval_min >= 15", name="interval"),
    )


class NewsSourceClub(Base):
    """The clubs a source covers; a source without any is "general"."""

    __tablename__ = "news_source_club"
    source_id: Mapped[int] = mapped_column(
        ForeignKey("news_source.id", ondelete="CASCADE"), primary_key=True
    )
    club_id: Mapped[int] = mapped_column(
        ForeignKey("club.id", ondelete="CASCADE"), primary_key=True
    )


class NewsRobots(Base):
    """Each host's robots.txt, as last fetched: checked before every news request and
    fetched again after 24 hours."""

    __tablename__ = "news_robots"
    host: Mapped[str] = mapped_column(String(255), primary_key=True)
    fetched_at: Mapped[datetime]
    status: Mapped[int | None] = mapped_column(SmallInteger)
    body: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)


class NewsArticle(Base):
    """One article URL a source's discovery found. Fetched at discovery and once more six
    hours later (R4); each distinct version is its own raw payload."""

    __tablename__ = "news_article"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("news_source.id", ondelete="CASCADE"))
    url: Mapped[str] = mapped_column(Text, unique=True)
    title: Mapped[str | None] = mapped_column(Text)
    # The page's own clock, when it states one; ours is `first_seen_at`.
    published_at: Mapped[datetime | None]
    discovered_at: Mapped[datetime]
    first_seen_at: Mapped[datetime | None]
    fetches: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    next_fetch_at: Mapped[datetime | None]  # None: no more fetches planned
    last_fetched_at: Mapped[datetime | None]
    fetch_error: Mapped[str | None] = mapped_column(Text)
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payload.id", ondelete="SET NULL"), index=True
    )
    # No article body found (a new layout): the whole page is hashed and read (T19).
    no_body: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending")
    extract_error: Mapped[str | None] = mapped_column(Text)
    extract_attempts: Mapped[int] = mapped_column(SmallInteger, default=0, server_default="0")
    # The version (payload) and extractor that produced the current claims.
    extracted_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payload.id", ondelete="SET NULL")
    )
    extractor_version: Mapped[str | None] = mapped_column(String(64))
    extracted_at: Mapped[datetime | None]
    __table_args__ = (
        CheckConstraint(_in("status", NEWS_ARTICLE_STATUSES), name="status"),
        Index("ix_news_article_status", "status"),
        Index("ix_news_article_next_fetch_at", "next_fetch_at"),
        Index("ix_news_article_source_discovered", "source_id", "discovered_at"),
    )


class NewsExtraction(Base):
    """One LLM call: the cache (an `ok` row per article text, prompt version and model,
    reused by reparse and re-extraction, R2) and the spend ledger the cap reads."""

    __tablename__ = "news_extraction"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    text_hash: Mapped[str] = mapped_column(String(64))
    prompt_version: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(String(8))
    status: Mapped[str] = mapped_column(String(8))
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    stop_reason: Mapped[str | None] = mapped_column(String(32))
    error: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 6), default=Decimal(0))
    created_at: Mapped[datetime]
    __table_args__ = (
        CheckConstraint(_in("purpose", ("live", "eval")), name="purpose"),
        CheckConstraint(_in("status", ("ok", "failed")), name="status"),
        Index(
            "uq_news_extraction_cached",
            "text_hash",
            "prompt_version",
            "model",
            unique=True,
            postgresql_where=text("status = 'ok'"),
        ),
        Index("ix_news_extraction_created_at", "created_at"),
    )


class NewsClaim(Base):
    """One verified statement about one player and one fixture. `value` is our reading
    of the quoted `observation` for that fixture, and is what gets scored and shown.

    Two clocks (R8): `ordering_at` (the page's published time when plausible, else our
    first-seen time) orders sources for originality; `available_at` is when the verified
    claim was in our hands, max(first seen of its version, extraction time), and decides
    earliness and which window a claim falls in (the owner, 2026-11-12)."""

    __tablename__ = "news_claim"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    article_id: Mapped[int] = mapped_column(
        ForeignKey("news_article.id", ondelete="CASCADE"), index=True
    )
    source_id: Mapped[int] = mapped_column(ForeignKey("news_source.id", ondelete="CASCADE"))
    # The stored version whose text holds the quote: the claim's evidence (R12).
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payload.id", ondelete="SET NULL"), index=True
    )
    extraction_id: Mapped[int | None] = mapped_column(
        ForeignKey("news_extraction.id", ondelete="SET NULL")
    )
    player_id: Mapped[int] = mapped_column(ForeignKey("player.id", ondelete="CASCADE"))
    club_id: Mapped[int] = mapped_column(ForeignKey("club.id"))
    fixture_id: Mapped[int] = mapped_column(ForeignKey("fixture.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))
    value: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str | None] = mapped_column(String(16))
    quote: Mapped[str] = mapped_column(Text)
    observation: Mapped[str | None] = mapped_column(Text)
    observation_type: Mapped[str] = mapped_column(String(16))
    observed_on: Mapped[date | None] = mapped_column(Date)
    speaker: Mapped[str | None] = mapped_column(String(16))
    certainty: Mapped[str | None] = mapped_column(String(16))
    published_at: Mapped[datetime | None]
    first_seen_at: Mapped[datetime]
    available_at: Mapped[datetime]
    ordering_at: Mapped[datetime]
    # A copy, with the evidence that made it one (R10): credit, link or quote.
    original_claim_id: Mapped[int | None] = mapped_column(
        ForeignKey("news_claim.id", ondelete="SET NULL")
    )
    copy_evidence: Mapped[str | None] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="active", server_default="active")
    hold_reason: Mapped[str | None] = mapped_column(String(24))
    superseded_by_id: Mapped[int | None] = mapped_column(
        ForeignKey("news_claim.id", ondelete="SET NULL")
    )
    # The first-seen time of the first stored version without the quote (R12, DR5).
    withdrawn_at: Mapped[datetime | None]
    extractor_version: Mapped[str] = mapped_column(String(64))
    # (article, player, fixture, kind, value, quote): one row per claim across versions.
    claim_key: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime]
    __table_args__ = (
        CheckConstraint(_in("kind", NEWS_CLAIM_KINDS), name="kind"),
        CheckConstraint(_in("value", NEWS_VALUES), name="value"),
        CheckConstraint(f"reason IS NULL OR {_in('reason', NEWS_REASONS)}", name="reason"),
        CheckConstraint(_in("status", NEWS_CLAIM_STATUSES), name="status"),
        Index("ix_news_claim_player_fixture", "player_id", "fixture_id"),
        Index("ix_news_claim_source_ordering", "source_id", "ordering_at"),
    )


class NewsClaimRejected(Base):
    """A claim the LLM proposed that failed validation, kept for the claim review (R18).
    Nothing else reads this table: a rejected claim can't leak into the feed or scores."""

    __tablename__ = "news_claim_rejected"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    article_id: Mapped[int] = mapped_column(
        ForeignKey("news_article.id", ondelete="CASCADE"), index=True
    )
    source_id: Mapped[int] = mapped_column(ForeignKey("news_source.id", ondelete="CASCADE"))
    raw_payload_id: Mapped[int | None] = mapped_column(
        ForeignKey("raw_payload.id", ondelete="SET NULL"), index=True
    )
    extraction_id: Mapped[int | None] = mapped_column(
        ForeignKey("news_extraction.id", ondelete="SET NULL")
    )
    player_name: Mapped[str | None] = mapped_column(String(128))
    fixture_text: Mapped[str | None] = mapped_column(Text)
    observation_type: Mapped[str | None] = mapped_column(String(32))
    value: Mapped[str | None] = mapped_column(String(16))
    quote: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(String(24))
    detail: Mapped[str | None] = mapped_column(Text)
    extractor_version: Mapped[str] = mapped_column(String(64))
    # Over the payload, extractor and proposed claim: each rejection is stored once.
    dedupe_key: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[datetime]
    __table_args__ = (CheckConstraint(_in("reason", NEWS_REJECT_REASONS), name="reason"),)


class NewsEvalRun(Base):
    """`topscout news eval` on the box: the golden set against the real API (R17). Live
    extraction runs only while the latest row for the current prompt version, model and
    golden labels passed (R26)."""

    __tablename__ = "news_eval_run"
    id: Mapped[int] = mapped_column(primary_key=True)
    prompt_version: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(64))
    labels_hash: Mapped[str] = mapped_column(String(64))
    bar: Mapped[Decimal] = mapped_column(Numeric(4, 3))
    passed: Mapped[bool]
    precision: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    counts: Mapped[dict[str, Any]] = mapped_column(default=dict)
    report: Mapped[str] = mapped_column(Text, default="")
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 6), default=Decimal(0))
    run_at: Mapped[datetime]
    __table_args__ = (
        Index("ix_news_eval_run_version", "prompt_version", "model", "labels_hash", "run_at"),
    )
