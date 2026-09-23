"""shared game schema

Revision ID: 0001
Revises:
Created: 2026-09-23 01:37:38.209909
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "raw_payload",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.String(length=64), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("params_hash", sa.String(length=64), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("content_type", sa.String(length=64), nullable=False),
        sa.Column("body", sa.LargeBinary(), nullable=False),
        sa.Column("fetched_by", sa.String(length=64), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("parsed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("parse_error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_raw_payload")),
        sa.UniqueConstraint(
            "source",
            "endpoint",
            "params_hash",
            "content_hash",
            name=op.f("uq_raw_payload_source_endpoint_params_hash_content_hash"),
        ),
    )
    op.create_index(
        "ix_raw_payload_source_fetched_at", "raw_payload", ["source", "fetched_at"], unique=False
    )
    op.create_table(
        "ruleset_version",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("season_slug", sa.String(length=16), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("body", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "first_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ruleset_version")),
        sa.UniqueConstraint("content_hash", name=op.f("uq_ruleset_version_content_hash")),
    )
    op.create_table(
        "club",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("short_name", sa.String(length=8), nullable=False),
        sa.Column("scorito_team_id", sa.Integer(), nullable=True),
        sa.Column("aliases", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("provenance", sa.String(length=32), nullable=False),
        sa.Column("parser_version", sa.String(length=32), nullable=True),
        sa.Column("legacy_id", sa.BigInteger(), nullable=True),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "provenance IN ('legacy_import', 'scorito', 'odds_api', 'footystats', 'topscout', 'manual')",
            name=op.f("ck_club_provenance"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_club_raw_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_club")),
        sa.UniqueConstraint("scorito_team_id", name=op.f("uq_club_scorito_team_id")),
        sa.UniqueConstraint("short_name", name=op.f("uq_club_short_name")),
    )
    op.create_index(op.f("ix_club_legacy_id"), "club", ["legacy_id"], unique=False)
    op.create_index(op.f("ix_club_raw_payload_id"), "club", ["raw_payload_id"], unique=False)
    op.create_table(
        "player",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=True),
        sa.Column("birth_date", sa.Date(), nullable=True),
        sa.Column("nationality", sa.String(length=8), nullable=True),
        sa.Column("scorito_player_id", sa.Integer(), nullable=True),
        sa.Column("provenance", sa.String(length=32), nullable=False),
        sa.Column("parser_version", sa.String(length=32), nullable=True),
        sa.Column("legacy_id", sa.BigInteger(), nullable=True),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "provenance IN ('legacy_import', 'scorito', 'odds_api', 'footystats', 'topscout', 'manual')",
            name=op.f("ck_player_provenance"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_player_raw_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_player")),
        sa.UniqueConstraint("scorito_player_id", name=op.f("uq_player_scorito_player_id")),
    )
    op.create_index(op.f("ix_player_legacy_id"), "player", ["legacy_id"], unique=False)
    op.create_index(op.f("ix_player_raw_payload_id"), "player", ["raw_payload_id"], unique=False)
    op.create_table(
        "season",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("slug", sa.String(length=16), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("year_start", sa.SmallInteger(), nullable=False),
        sa.Column("scorito_event_id", sa.Integer(), nullable=True),
        sa.Column("scorito_market_id", sa.Integer(), nullable=True),
        sa.Column("provenance", sa.String(length=32), nullable=False),
        sa.Column("parser_version", sa.String(length=32), nullable=True),
        sa.Column("legacy_id", sa.BigInteger(), nullable=True),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "provenance IN ('legacy_import', 'scorito', 'odds_api', 'footystats', 'topscout', 'manual')",
            name=op.f("ck_season_provenance"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_season_raw_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_season")),
        sa.UniqueConstraint("slug", name=op.f("uq_season_slug")),
    )
    op.create_index(op.f("ix_season_legacy_id"), "season", ["legacy_id"], unique=False)
    op.create_index(op.f("ix_season_raw_payload_id"), "season", ["raw_payload_id"], unique=False)
    op.create_table(
        "backtest_run",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("policy_version", sa.String(length=64), nullable=False),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("metrics", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("passed", sa.Boolean(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provenance", sa.String(length=32), nullable=False),
        sa.Column("parser_version", sa.String(length=32), nullable=True),
        sa.Column("legacy_id", sa.BigInteger(), nullable=True),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "provenance IN ('legacy_import', 'scorito', 'odds_api', 'footystats', 'topscout', 'manual')",
            name=op.f("ck_backtest_run_provenance"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_backtest_run_raw_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["season_id"],
            ["season.id"],
            name=op.f("fk_backtest_run_season_id_season"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_backtest_run")),
    )
    op.create_index(op.f("ix_backtest_run_legacy_id"), "backtest_run", ["legacy_id"], unique=False)
    op.create_index(
        op.f("ix_backtest_run_raw_payload_id"), "backtest_run", ["raw_payload_id"], unique=False
    )
    op.create_table(
        "club_season_stat",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("club_id", sa.Integer(), nullable=False),
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stats", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("provenance", sa.String(length=32), nullable=False),
        sa.Column("parser_version", sa.String(length=32), nullable=True),
        sa.Column("legacy_id", sa.BigInteger(), nullable=True),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "provenance IN ('legacy_import', 'scorito', 'odds_api', 'footystats', 'topscout', 'manual')",
            name=op.f("ck_club_season_stat_provenance"),
        ),
        sa.ForeignKeyConstraint(
            ["club_id"],
            ["club.id"],
            name=op.f("fk_club_season_stat_club_id_club"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_club_season_stat_raw_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["season_id"],
            ["season.id"],
            name=op.f("fk_club_season_stat_season_id_season"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_club_season_stat")),
        sa.UniqueConstraint(
            "club_id",
            "season_id",
            "source",
            "as_of",
            name=op.f("uq_club_season_stat_club_id_season_id_source_as_of"),
        ),
    )
    op.create_index(
        op.f("ix_club_season_stat_legacy_id"), "club_season_stat", ["legacy_id"], unique=False
    )
    op.create_index(
        op.f("ix_club_season_stat_raw_payload_id"),
        "club_season_stat",
        ["raw_payload_id"],
        unique=False,
    )
    op.create_table(
        "market_listing",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("player_id", sa.Integer(), nullable=False),
        sa.Column("club_id", sa.Integer(), nullable=False),
        sa.Column("position", sa.String(length=3), nullable=False),
        sa.Column("price", sa.Integer(), nullable=False),
        sa.Column("valid_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scorito_team_player_id", sa.Integer(), nullable=True),
        sa.Column("provenance", sa.String(length=32), nullable=False),
        sa.Column("parser_version", sa.String(length=32), nullable=True),
        sa.Column("legacy_id", sa.BigInteger(), nullable=True),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "position IN ('GK', 'DEF', 'MID', 'FWD')", name=op.f("ck_market_listing_position")
        ),
        sa.CheckConstraint(
            "provenance IN ('legacy_import', 'scorito', 'odds_api', 'footystats', 'topscout', 'manual')",
            name=op.f("ck_market_listing_provenance"),
        ),
        sa.CheckConstraint("price > 0", name=op.f("ck_market_listing_price")),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to > valid_from", name=op.f("ck_market_listing_interval")
        ),
        sa.ForeignKeyConstraint(
            ["club_id"], ["club.id"], name=op.f("fk_market_listing_club_id_club")
        ),
        sa.ForeignKeyConstraint(
            ["player_id"],
            ["player.id"],
            name=op.f("fk_market_listing_player_id_player"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_market_listing_raw_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["season_id"],
            ["season.id"],
            name=op.f("fk_market_listing_season_id_season"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_market_listing")),
    )
    op.create_index(
        op.f("ix_market_listing_legacy_id"), "market_listing", ["legacy_id"], unique=False
    )
    op.create_index(
        "ix_market_listing_player_from", "market_listing", ["player_id", "valid_from"], unique=False
    )
    op.create_index(
        op.f("ix_market_listing_raw_payload_id"), "market_listing", ["raw_payload_id"], unique=False
    )
    op.create_index(
        "ix_market_listing_season_window",
        "market_listing",
        ["season_id", "valid_from", "valid_to"],
        unique=False,
    )
    op.create_table(
        "player_season_stat",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("player_id", sa.Integer(), nullable=False),
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stats", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("provenance", sa.String(length=32), nullable=False),
        sa.Column("parser_version", sa.String(length=32), nullable=True),
        sa.Column("legacy_id", sa.BigInteger(), nullable=True),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "provenance IN ('legacy_import', 'scorito', 'odds_api', 'footystats', 'topscout', 'manual')",
            name=op.f("ck_player_season_stat_provenance"),
        ),
        sa.ForeignKeyConstraint(
            ["player_id"],
            ["player.id"],
            name=op.f("fk_player_season_stat_player_id_player"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_player_season_stat_raw_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["season_id"],
            ["season.id"],
            name=op.f("fk_player_season_stat_season_id_season"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_player_season_stat")),
        sa.UniqueConstraint(
            "player_id",
            "season_id",
            "source",
            "as_of",
            name=op.f("uq_player_season_stat_player_id_season_id_source_as_of"),
        ),
    )
    op.create_index(
        op.f("ix_player_season_stat_legacy_id"), "player_season_stat", ["legacy_id"], unique=False
    )
    op.create_index(
        op.f("ix_player_season_stat_raw_payload_id"),
        "player_season_stat",
        ["raw_payload_id"],
        unique=False,
    )
    op.create_table(
        "projection_run",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("purpose", sa.String(length=16), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=True),
        sa.Column("params", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("provenance", sa.String(length=32), nullable=False),
        sa.Column("parser_version", sa.String(length=32), nullable=True),
        sa.Column("legacy_id", sa.BigInteger(), nullable=True),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "provenance IN ('legacy_import', 'scorito', 'odds_api', 'footystats', 'topscout', 'manual')",
            name=op.f("ck_projection_run_provenance"),
        ),
        sa.CheckConstraint(
            "purpose IN ('draft', 'backtest')", name=op.f("ck_projection_run_purpose")
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_projection_run_raw_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["season_id"],
            ["season.id"],
            name=op.f("fk_projection_run_season_id_season"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_projection_run")),
    )
    op.create_index(
        op.f("ix_projection_run_legacy_id"), "projection_run", ["legacy_id"], unique=False
    )
    op.create_index(
        op.f("ix_projection_run_raw_payload_id"), "projection_run", ["raw_payload_id"], unique=False
    )
    op.create_table(
        "round",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("number", sa.SmallInteger(), nullable=False),
        sa.Column("name", sa.String(length=32), nullable=False),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scorito_market_round_id", sa.Integer(), nullable=True),
        sa.Column("scorito_captain_factor", sa.SmallInteger(), nullable=True),
        sa.Column("provenance", sa.String(length=32), nullable=False),
        sa.Column("parser_version", sa.String(length=32), nullable=True),
        sa.Column("legacy_id", sa.BigInteger(), nullable=True),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "provenance IN ('legacy_import', 'scorito', 'odds_api', 'footystats', 'topscout', 'manual')",
            name=op.f("ck_round_provenance"),
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_round_raw_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["season_id"], ["season.id"], name=op.f("fk_round_season_id_season"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_round")),
        sa.UniqueConstraint(
            "scorito_market_round_id", name=op.f("uq_round_scorito_market_round_id")
        ),
        sa.UniqueConstraint("season_id", "number", name=op.f("uq_round_season_id_number")),
    )
    op.create_index(op.f("ix_round_legacy_id"), "round", ["legacy_id"], unique=False)
    op.create_index(op.f("ix_round_raw_payload_id"), "round", ["raw_payload_id"], unique=False)
    op.create_table(
        "backtest_fold",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("backtest_run_id", sa.Integer(), nullable=False),
        sa.Column("round_id", sa.Integer(), nullable=False),
        sa.Column("projection_run_id", sa.Integer(), nullable=True),
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("skip_reason", sa.Text(), nullable=True),
        sa.Column("coverage", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("legacy_id", sa.BigInteger(), nullable=True),
        sa.ForeignKeyConstraint(
            ["backtest_run_id"],
            ["backtest_run.id"],
            name=op.f("fk_backtest_fold_backtest_run_id_backtest_run"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["projection_run_id"],
            ["projection_run.id"],
            name=op.f("fk_backtest_fold_projection_run_id_projection_run"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["round_id"],
            ["round.id"],
            name=op.f("fk_backtest_fold_round_id_round"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_backtest_fold")),
        sa.UniqueConstraint(
            "backtest_run_id", "round_id", name=op.f("uq_backtest_fold_backtest_run_id_round_id")
        ),
    )
    op.create_index(
        op.f("ix_backtest_fold_legacy_id"), "backtest_fold", ["legacy_id"], unique=False
    )
    op.create_table(
        "fixture",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("season_id", sa.Integer(), nullable=False),
        sa.Column("round_id", sa.Integer(), nullable=True),
        sa.Column("home_club_id", sa.Integer(), nullable=False),
        sa.Column("away_club_id", sa.Integer(), nullable=False),
        sa.Column("kickoff_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("home_score", sa.SmallInteger(), nullable=True),
        sa.Column("away_score", sa.SmallInteger(), nullable=True),
        sa.Column("scorito_match_id", sa.Integer(), nullable=True),
        sa.Column("provenance", sa.String(length=32), nullable=False),
        sa.Column("parser_version", sa.String(length=32), nullable=True),
        sa.Column("legacy_id", sa.BigInteger(), nullable=True),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "provenance IN ('legacy_import', 'scorito', 'odds_api', 'footystats', 'topscout', 'manual')",
            name=op.f("ck_fixture_provenance"),
        ),
        sa.ForeignKeyConstraint(
            ["away_club_id"], ["club.id"], name=op.f("fk_fixture_away_club_id_club")
        ),
        sa.ForeignKeyConstraint(
            ["home_club_id"], ["club.id"], name=op.f("fk_fixture_home_club_id_club")
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_fixture_raw_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(["round_id"], ["round.id"], name=op.f("fk_fixture_round_id_round")),
        sa.ForeignKeyConstraint(
            ["season_id"],
            ["season.id"],
            name=op.f("fk_fixture_season_id_season"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_fixture")),
        sa.UniqueConstraint("scorito_match_id", name=op.f("uq_fixture_scorito_match_id")),
    )
    op.create_index(op.f("ix_fixture_legacy_id"), "fixture", ["legacy_id"], unique=False)
    op.create_index(op.f("ix_fixture_raw_payload_id"), "fixture", ["raw_payload_id"], unique=False)
    op.create_index(op.f("ix_fixture_round_id"), "fixture", ["round_id"], unique=False)
    op.create_table(
        "player_round_projection",
        sa.Column("projection_run_id", sa.Integer(), nullable=False),
        sa.Column("player_id", sa.Integer(), nullable=False),
        sa.Column("round_id", sa.Integer(), nullable=False),
        sa.Column("xp", sa.Numeric(), nullable=False),
        sa.Column("p_start", sa.Numeric(), nullable=True),
        sa.Column("p_play", sa.Numeric(), nullable=True),
        sa.Column("band", sa.Numeric(), nullable=True),
        sa.Column("expected_minutes", sa.Numeric(), nullable=True),
        sa.Column("components", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(
            ["player_id"],
            ["player.id"],
            name=op.f("fk_player_round_projection_player_id_player"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["projection_run_id"],
            ["projection_run.id"],
            name=op.f("fk_player_round_projection_projection_run_id_projection_run"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["round_id"],
            ["round.id"],
            name=op.f("fk_player_round_projection_round_id_round"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "projection_run_id", "player_id", "round_id", name=op.f("pk_player_round_projection")
        ),
    )
    op.create_table(
        "appearance",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("fixture_id", sa.Integer(), nullable=False),
        sa.Column("player_id", sa.Integer(), nullable=False),
        sa.Column("club_id", sa.Integer(), nullable=False),
        sa.Column("minutes", sa.SmallInteger(), nullable=False),
        sa.Column("started", sa.Boolean(), nullable=False),
        sa.Column("goals", sa.SmallInteger(), nullable=False),
        sa.Column("assists", sa.SmallInteger(), nullable=False),
        sa.Column("own_goals", sa.SmallInteger(), nullable=False),
        sa.Column("penalties_scored", sa.SmallInteger(), nullable=False),
        sa.Column("penalties_missed", sa.SmallInteger(), nullable=False),
        sa.Column("penalties_saved", sa.SmallInteger(), nullable=False),
        sa.Column("yellow_cards", sa.SmallInteger(), nullable=False),
        sa.Column("red_cards", sa.SmallInteger(), nullable=False),
        sa.Column("clean_sheet", sa.Boolean(), nullable=False),
        sa.Column("goals_conceded", sa.SmallInteger(), nullable=False),
        sa.Column("xg", sa.Numeric(), nullable=True),
        sa.Column("xa", sa.Numeric(), nullable=True),
        sa.Column("points_total", sa.Integer(), nullable=True),
        sa.Column("provenance", sa.String(length=32), nullable=False),
        sa.Column("parser_version", sa.String(length=32), nullable=True),
        sa.Column("legacy_id", sa.BigInteger(), nullable=True),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "provenance IN ('legacy_import', 'scorito', 'odds_api', 'footystats', 'topscout', 'manual')",
            name=op.f("ck_appearance_provenance"),
        ),
        sa.ForeignKeyConstraint(["club_id"], ["club.id"], name=op.f("fk_appearance_club_id_club")),
        sa.ForeignKeyConstraint(
            ["fixture_id"],
            ["fixture.id"],
            name=op.f("fk_appearance_fixture_id_fixture"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["player_id"],
            ["player.id"],
            name=op.f("fk_appearance_player_id_player"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_appearance_raw_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_appearance")),
        sa.UniqueConstraint(
            "fixture_id", "player_id", name=op.f("uq_appearance_fixture_id_player_id")
        ),
    )
    op.create_index(op.f("ix_appearance_legacy_id"), "appearance", ["legacy_id"], unique=False)
    op.create_index(op.f("ix_appearance_player_id"), "appearance", ["player_id"], unique=False)
    op.create_index(
        op.f("ix_appearance_raw_payload_id"), "appearance", ["raw_payload_id"], unique=False
    )
    op.create_table(
        "odds_quote",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("fixture_id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("bookmaker", sa.String(length=64), nullable=True),
        sa.Column("market_type", sa.String(length=32), nullable=False),
        sa.Column("selection", sa.String(length=32), nullable=False),
        sa.Column("line", sa.Numeric(), nullable=True),
        sa.Column("decimal_odds", sa.Numeric(), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("provenance", sa.String(length=32), nullable=False),
        sa.Column("parser_version", sa.String(length=32), nullable=True),
        sa.Column("legacy_id", sa.BigInteger(), nullable=True),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "provenance IN ('legacy_import', 'scorito', 'odds_api', 'footystats', 'topscout', 'manual')",
            name=op.f("ck_odds_quote_provenance"),
        ),
        sa.ForeignKeyConstraint(
            ["fixture_id"],
            ["fixture.id"],
            name=op.f("fk_odds_quote_fixture_id_fixture"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_odds_quote_raw_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_odds_quote")),
    )
    op.create_index(
        "ix_odds_quote_fixture_fetched", "odds_quote", ["fixture_id", "fetched_at"], unique=False
    )
    op.create_index(op.f("ix_odds_quote_legacy_id"), "odds_quote", ["legacy_id"], unique=False)
    op.create_index(
        op.f("ix_odds_quote_raw_payload_id"), "odds_quote", ["raw_payload_id"], unique=False
    )
    op.create_table(
        "points_breakdown",
        sa.Column("appearance_id", sa.BigInteger(), nullable=False),
        sa.Column("points_type", sa.SmallInteger(), nullable=False),
        sa.Column("points", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["appearance_id"],
            ["appearance.id"],
            name=op.f("fk_points_breakdown_appearance_id_appearance"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("appearance_id", "points_type", name=op.f("pk_points_breakdown")),
    )


def downgrade() -> None:
    op.drop_table("points_breakdown")
    op.drop_index(op.f("ix_odds_quote_raw_payload_id"), table_name="odds_quote")
    op.drop_index(op.f("ix_odds_quote_legacy_id"), table_name="odds_quote")
    op.drop_index("ix_odds_quote_fixture_fetched", table_name="odds_quote")
    op.drop_table("odds_quote")
    op.drop_index(op.f("ix_appearance_raw_payload_id"), table_name="appearance")
    op.drop_index(op.f("ix_appearance_player_id"), table_name="appearance")
    op.drop_index(op.f("ix_appearance_legacy_id"), table_name="appearance")
    op.drop_table("appearance")
    op.drop_table("player_round_projection")
    op.drop_index(op.f("ix_fixture_round_id"), table_name="fixture")
    op.drop_index(op.f("ix_fixture_raw_payload_id"), table_name="fixture")
    op.drop_index(op.f("ix_fixture_legacy_id"), table_name="fixture")
    op.drop_table("fixture")
    op.drop_index(op.f("ix_backtest_fold_legacy_id"), table_name="backtest_fold")
    op.drop_table("backtest_fold")
    op.drop_index(op.f("ix_round_raw_payload_id"), table_name="round")
    op.drop_index(op.f("ix_round_legacy_id"), table_name="round")
    op.drop_table("round")
    op.drop_index(op.f("ix_projection_run_raw_payload_id"), table_name="projection_run")
    op.drop_index(op.f("ix_projection_run_legacy_id"), table_name="projection_run")
    op.drop_table("projection_run")
    op.drop_index(op.f("ix_player_season_stat_raw_payload_id"), table_name="player_season_stat")
    op.drop_index(op.f("ix_player_season_stat_legacy_id"), table_name="player_season_stat")
    op.drop_table("player_season_stat")
    op.drop_index("ix_market_listing_season_window", table_name="market_listing")
    op.drop_index(op.f("ix_market_listing_raw_payload_id"), table_name="market_listing")
    op.drop_index("ix_market_listing_player_from", table_name="market_listing")
    op.drop_index(op.f("ix_market_listing_legacy_id"), table_name="market_listing")
    op.drop_table("market_listing")
    op.drop_index(op.f("ix_club_season_stat_raw_payload_id"), table_name="club_season_stat")
    op.drop_index(op.f("ix_club_season_stat_legacy_id"), table_name="club_season_stat")
    op.drop_table("club_season_stat")
    op.drop_index(op.f("ix_backtest_run_raw_payload_id"), table_name="backtest_run")
    op.drop_index(op.f("ix_backtest_run_legacy_id"), table_name="backtest_run")
    op.drop_table("backtest_run")
    op.drop_index(op.f("ix_season_raw_payload_id"), table_name="season")
    op.drop_index(op.f("ix_season_legacy_id"), table_name="season")
    op.drop_table("season")
    op.drop_index(op.f("ix_player_raw_payload_id"), table_name="player")
    op.drop_index(op.f("ix_player_legacy_id"), table_name="player")
    op.drop_table("player")
    op.drop_index(op.f("ix_club_raw_payload_id"), table_name="club")
    op.drop_index(op.f("ix_club_legacy_id"), table_name="club")
    op.drop_table("club")
    op.drop_table("ruleset_version")
    op.drop_index("ix_raw_payload_source_fetched_at", table_name="raw_payload")
    op.drop_table("raw_payload")
