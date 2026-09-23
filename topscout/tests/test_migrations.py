"""Migrations: complete, reversible in development, and never destructive (D16)."""

from __future__ import annotations

import shutil

from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, inspect

from topscout.core import migrate, migration_lint
from topscout.core.models import Base


def _head() -> str:
    from alembic.script import ScriptDirectory

    return ScriptDirectory.from_config(migrate.alembic_config()).get_current_head()


def test_upgrade_creates_every_table(db_url):
    tables = set(inspect(create_engine(db_url)).get_table_names())
    assert {t.name for t in Base.metadata.sorted_tables} <= tables
    assert {"procrastinate_jobs", "procrastinate_events", "alembic_version"} <= tables


def test_models_and_migrations_agree(db_url):
    """A model change without its migration fails here, not in production."""
    with create_engine(db_url).connect() as conn:
        ctx = MigrationContext.configure(conn, opts={"include_object": migrate.include_object})
        assert compare_metadata(ctx, Base.metadata) == []


def test_downgrade_then_upgrade_round_trips(db_url):
    migrate.downgrade(db_url, "base")
    assert set(inspect(create_engine(db_url)).get_table_names()) == {"alembic_version"}
    migrate.upgrade(db_url)
    assert "market_listing" in inspect(create_engine(db_url)).get_table_names()


def test_no_revision_is_destructive():
    assert migration_lint.violations() == []


def _with_extra_revision(tmp_path, monkeypatch, docstring: str):
    scripts = tmp_path / "migrations"
    shutil.copytree(migrate.MIGRATIONS, scripts, ignore=shutil.ignore_patterns("__pycache__"))
    (scripts / "versions" / "0099_drop_display_name.py").write_text(
        f'"""{docstring}"""\n'
        "from alembic import op\n"
        "revision = '0099'\n"
        f"down_revision = '{_head()}'\n"
        "branch_labels = None\n"
        "depends_on = None\n"
        "def upgrade():\n"
        "    op.drop_column('player', 'display_name')\n"
        "def downgrade():\n"
        "    pass\n"
    )
    monkeypatch.setattr(migrate, "MIGRATIONS", scripts)


def test_lint_blocks_a_destructive_revision(tmp_path, monkeypatch):
    _with_extra_revision(tmp_path, monkeypatch, "drop display_name")
    found = migration_lint.violations()
    assert [v.revision for v in found] == ["0099"]
    assert "DROP COLUMN display_name" in found[0].statement


def test_lint_allows_a_marked_contract_revision(tmp_path, monkeypatch):
    _with_extra_revision(tmp_path, monkeypatch, "drop display_name\n\nContract: follows 0003")
    assert migration_lint.violations() == []


def test_older_code_leaves_a_newer_schema_alone(db_url):
    """A rollback's migrate step must succeed against a schema from the release after it."""
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.exec_driver_sql("UPDATE alembic_version SET version_num = '9999'")
    try:
        assert migrate.upgrade(db_url) == "ahead"
    finally:
        with engine.begin() as conn:
            conn.exec_driver_sql(f"UPDATE alembic_version SET version_num = '{_head()}'")
    assert migrate.upgrade(db_url) == "upgraded"
