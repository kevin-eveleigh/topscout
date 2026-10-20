"""news layer

Expand only (slice 7, docs/designs/news-layer.md): the news sources and their clubs,
robots.txt per host, articles, the LLM call cache and spend ledger, claims (with both
clocks and `withdrawn_at`), rejected claims for the claim review, eval runs, the
per-side "bench listed" flag on lineups (R24) and the captain early warning's own
notification preference. Nothing reads them until TOPSCOUT_NEWS_ENABLED is on.

Revision ID: 0013
Revises: 0012
Created: 2026-10-20 23:30:00
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "news_eval_run",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("prompt_version", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("labels_hash", sa.String(length=64), nullable=False),
        sa.Column("bar", sa.Numeric(precision=4, scale=3), nullable=False),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("precision", sa.Numeric(precision=5, scale=4), nullable=True),
        sa.Column("counts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("report", sa.Text(), nullable=False),
        sa.Column("cost_usd", sa.Numeric(precision=10, scale=6), nullable=False),
        sa.Column("run_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_news_eval_run")),
    )
    op.create_index(
        "ix_news_eval_run_version",
        "news_eval_run",
        ["prompt_version", "model", "labels_hash", "run_at"],
        unique=False,
    )
    op.create_table(
        "news_extraction",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("text_hash", sa.String(length=64), nullable=False),
        sa.Column("prompt_version", sa.String(length=32), nullable=False),
        sa.Column("model", sa.String(length=64), nullable=False),
        sa.Column("purpose", sa.String(length=8), nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("stop_reason", sa.String(length=32), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=False),
        sa.Column("output_tokens", sa.Integer(), nullable=False),
        sa.Column("cost_usd", sa.Numeric(precision=10, scale=6), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("purpose IN ('live', 'eval')", name=op.f("ck_news_extraction_purpose")),
        sa.CheckConstraint("status IN ('ok', 'failed')", name=op.f("ck_news_extraction_status")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_news_extraction")),
    )
    op.create_index(
        "ix_news_extraction_created_at", "news_extraction", ["created_at"], unique=False
    )
    op.create_index(
        "uq_news_extraction_cached",
        "news_extraction",
        ["text_hash", "prompt_version", "model"],
        unique=True,
        postgresql_where=sa.text("status = 'ok'"),
    )
    op.create_table(
        "news_robots",
        sa.Column("host", sa.String(length=255), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.SmallInteger(), nullable=True),
        sa.Column("body", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("host", name=op.f("pk_news_robots")),
    )
    op.create_table(
        "news_source",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("base_url", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("discovery", sa.String(length=16), nullable=False),
        sa.Column("discovery_url", sa.Text(), nullable=False),
        sa.Column("hosts", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("link_pattern", sa.Text(), nullable=True),
        sa.Column("interval_min", sa.SmallInteger(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("paused_reason", sa.String(length=16), nullable=True),
        sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("trust", sa.String(length=16), server_default="watch", nullable=False),
        sa.Column("trust_set_by_owner_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("last_discovery_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_discovery_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_discovery_links", sa.Integer(), nullable=True),
        sa.Column("discovery_error", sa.Text(), nullable=True),
        sa.Column("discovery_failing_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("resume_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("test_result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("resume_result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "discovery IN ('rss', 'sitemap', 'listing')", name=op.f("ck_news_source_discovery")
        ),
        sa.CheckConstraint(
            "kind IN ('club_blog', 'roundup', 'official', 'local_paper')",
            name=op.f("ck_news_source_kind"),
        ),
        sa.CheckConstraint(
            "paused_reason IS NULL OR paused_reason IN ('owner', 'robots')",
            name=op.f("ck_news_source_paused_reason"),
        ),
        sa.CheckConstraint(
            "trust IN ('watch', 'trusted', 'dropped')", name=op.f("ck_news_source_trust")
        ),
        sa.CheckConstraint("interval_min >= 15", name=op.f("ck_news_source_interval")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_news_source")),
    )
    op.create_table(
        "news_article",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("discovered_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fetches", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("next_fetch_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("fetch_error", sa.Text(), nullable=True),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.Column("no_body", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("extract_error", sa.Text(), nullable=True),
        sa.Column("extract_attempts", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("extracted_payload_id", sa.BigInteger(), nullable=True),
        sa.Column("extractor_version", sa.String(length=64), nullable=True),
        sa.Column("extracted_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'fetched', 'irrelevant', 'waiting_key', 'waiting_budget', 'waiting_eval', 'extracted', 'extract_failed', 'fetch_failed')",
            name=op.f("ck_news_article_status"),
        ),
        sa.ForeignKeyConstraint(
            ["extracted_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_news_article_extracted_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_news_article_raw_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["news_source.id"],
            name=op.f("fk_news_article_source_id_news_source"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_news_article")),
        sa.UniqueConstraint("url", name=op.f("uq_news_article_url")),
    )
    op.create_index(
        "ix_news_article_next_fetch_at", "news_article", ["next_fetch_at"], unique=False
    )
    op.create_index(
        op.f("ix_news_article_raw_payload_id"), "news_article", ["raw_payload_id"], unique=False
    )
    op.create_index(
        "ix_news_article_source_discovered",
        "news_article",
        ["source_id", "discovered_at"],
        unique=False,
    )
    op.create_index("ix_news_article_status", "news_article", ["status"], unique=False)
    op.create_table(
        "news_claim_rejected",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("article_id", sa.BigInteger(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.Column("extraction_id", sa.BigInteger(), nullable=True),
        sa.Column("player_name", sa.String(length=128), nullable=True),
        sa.Column("fixture_text", sa.Text(), nullable=True),
        sa.Column("observation_type", sa.String(length=32), nullable=True),
        sa.Column("value", sa.String(length=16), nullable=True),
        sa.Column("quote", sa.Text(), nullable=True),
        sa.Column("reason", sa.String(length=24), nullable=False),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("extractor_version", sa.String(length=64), nullable=False),
        sa.Column("dedupe_key", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "reason IN ('unmatched_player', 'no_fixture', 'quote_not_found', 'unsupported_value', 'past_match')",
            name=op.f("ck_news_claim_rejected_reason"),
        ),
        sa.ForeignKeyConstraint(
            ["article_id"],
            ["news_article.id"],
            name=op.f("fk_news_claim_rejected_article_id_news_article"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["extraction_id"],
            ["news_extraction.id"],
            name=op.f("fk_news_claim_rejected_extraction_id_news_extraction"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_news_claim_rejected_raw_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["news_source.id"],
            name=op.f("fk_news_claim_rejected_source_id_news_source"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_news_claim_rejected")),
        sa.UniqueConstraint("dedupe_key", name=op.f("uq_news_claim_rejected_dedupe_key")),
    )
    op.create_index(
        op.f("ix_news_claim_rejected_article_id"),
        "news_claim_rejected",
        ["article_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_news_claim_rejected_raw_payload_id"),
        "news_claim_rejected",
        ["raw_payload_id"],
        unique=False,
    )
    op.create_table(
        "news_source_club",
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("club_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["club_id"],
            ["club.id"],
            name=op.f("fk_news_source_club_club_id_club"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["news_source.id"],
            name=op.f("fk_news_source_club_source_id_news_source"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("source_id", "club_id", name=op.f("pk_news_source_club")),
    )
    op.create_table(
        "news_claim",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("article_id", sa.BigInteger(), nullable=False),
        sa.Column("source_id", sa.Integer(), nullable=False),
        sa.Column("raw_payload_id", sa.BigInteger(), nullable=True),
        sa.Column("extraction_id", sa.BigInteger(), nullable=True),
        sa.Column("player_id", sa.Integer(), nullable=False),
        sa.Column("club_id", sa.Integer(), nullable=False),
        sa.Column("fixture_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("value", sa.String(length=16), nullable=False),
        sa.Column("reason", sa.String(length=16), nullable=True),
        sa.Column("quote", sa.Text(), nullable=False),
        sa.Column("observation", sa.Text(), nullable=True),
        sa.Column("observation_type", sa.String(length=16), nullable=False),
        sa.Column("observed_on", sa.Date(), nullable=True),
        sa.Column("speaker", sa.String(length=16), nullable=True),
        sa.Column("certainty", sa.String(length=16), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ordering_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("original_claim_id", sa.BigInteger(), nullable=True),
        sa.Column("copy_evidence", sa.String(length=16), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="active", nullable=False),
        sa.Column("hold_reason", sa.String(length=24), nullable=True),
        sa.Column("superseded_by_id", sa.BigInteger(), nullable=True),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("extractor_version", sa.String(length=64), nullable=False),
        sa.Column("claim_key", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('availability', 'role')", name=op.f("ck_news_claim_kind")),
        sa.CheckConstraint(
            "reason IS NULL OR reason IN ('injury', 'illness', 'suspension', 'personal', 'rotation', 'form', 'other')",
            name=op.f("ck_news_claim_reason"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'superseded', 'held', 'withdrawn')",
            name=op.f("ck_news_claim_status"),
        ),
        sa.CheckConstraint(
            "value IN ('out', 'doubtful', 'available', 'start', 'bench', 'not_in_squad')",
            name=op.f("ck_news_claim_value"),
        ),
        sa.ForeignKeyConstraint(
            ["article_id"],
            ["news_article.id"],
            name=op.f("fk_news_claim_article_id_news_article"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(["club_id"], ["club.id"], name=op.f("fk_news_claim_club_id_club")),
        sa.ForeignKeyConstraint(
            ["extraction_id"],
            ["news_extraction.id"],
            name=op.f("fk_news_claim_extraction_id_news_extraction"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["fixture_id"],
            ["fixture.id"],
            name=op.f("fk_news_claim_fixture_id_fixture"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["original_claim_id"],
            ["news_claim.id"],
            name=op.f("fk_news_claim_original_claim_id_news_claim"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["player_id"],
            ["player.id"],
            name=op.f("fk_news_claim_player_id_player"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["raw_payload_id"],
            ["raw_payload.id"],
            name=op.f("fk_news_claim_raw_payload_id_raw_payload"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["source_id"],
            ["news_source.id"],
            name=op.f("fk_news_claim_source_id_news_source"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["superseded_by_id"],
            ["news_claim.id"],
            name=op.f("fk_news_claim_superseded_by_id_news_claim"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_news_claim")),
        sa.UniqueConstraint("claim_key", name=op.f("uq_news_claim_claim_key")),
    )
    op.create_index(op.f("ix_news_claim_article_id"), "news_claim", ["article_id"], unique=False)
    op.create_index(
        "ix_news_claim_player_fixture", "news_claim", ["player_id", "fixture_id"], unique=False
    )
    op.create_index(
        op.f("ix_news_claim_raw_payload_id"), "news_claim", ["raw_payload_id"], unique=False
    )
    op.create_index(
        "ix_news_claim_source_ordering", "news_claim", ["source_id", "ordering_at"], unique=False
    )
    op.add_column(
        "notification_pref",
        sa.Column("captain_news", sa.Boolean(), server_default=sa.text("true"), nullable=False),
    )
    op.add_column("lineup", sa.Column("bench_listed_home", sa.Boolean(), nullable=True))
    op.add_column("lineup", sa.Column("bench_listed_away", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("notification_pref", "captain_news")
    op.drop_column("lineup", "bench_listed_away")
    op.drop_column("lineup", "bench_listed_home")
    op.drop_index("ix_news_claim_source_ordering", table_name="news_claim")
    op.drop_index(op.f("ix_news_claim_raw_payload_id"), table_name="news_claim")
    op.drop_index("ix_news_claim_player_fixture", table_name="news_claim")
    op.drop_index(op.f("ix_news_claim_article_id"), table_name="news_claim")
    op.drop_table("news_claim")
    op.drop_table("news_source_club")
    op.drop_index(op.f("ix_news_claim_rejected_raw_payload_id"), table_name="news_claim_rejected")
    op.drop_index(op.f("ix_news_claim_rejected_article_id"), table_name="news_claim_rejected")
    op.drop_table("news_claim_rejected")
    op.drop_index("ix_news_article_status", table_name="news_article")
    op.drop_index("ix_news_article_source_discovered", table_name="news_article")
    op.drop_index(op.f("ix_news_article_raw_payload_id"), table_name="news_article")
    op.drop_index("ix_news_article_next_fetch_at", table_name="news_article")
    op.drop_table("news_article")
    op.drop_table("news_source")
    op.drop_table("news_robots")
    op.drop_index(
        "uq_news_extraction_cached",
        table_name="news_extraction",
        postgresql_where=sa.text("status = 'ok'"),
    )
    op.drop_index("ix_news_extraction_created_at", table_name="news_extraction")
    op.drop_table("news_extraction")
    op.drop_index("ix_news_eval_run_version", table_name="news_eval_run")
    op.drop_table("news_eval_run")
