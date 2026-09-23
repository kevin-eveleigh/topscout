"""The shared data plane: one copy of the game for everyone (design: "Two data planes").

Per-user tables (users, teams, selections, draft sessions) arrive with slice 5 as an
additive migration. Rules never live here: the season `Ruleset` YAML in the engine is
the source (D8); `ruleset_version` only records which versions solves used.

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
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, declared_attr, mapped_column

PROVENANCES = ("legacy_import", "scorito", "odds_api", "footystats", "topscout", "manual")
POSITIONS = ("GK", "DEF", "MID", "FWD")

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
    __tablename__ = "points_breakdown"
    appearance_id: Mapped[int] = mapped_column(
        ForeignKey("appearance.id", ondelete="CASCADE"), primary_key=True
    )
    points_type: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    points: Mapped[int]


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
    __table_args__ = (UniqueConstraint("backtest_run_id", "round_id"),)
