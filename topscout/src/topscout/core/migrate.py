"""Alembic, driven from code: the migrations ship inside the package (and the image)."""

from __future__ import annotations

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine

from topscout.settings import settings

log = logging.getLogger(__name__)

MIGRATIONS = Path(__file__).resolve().parents[1] / "migrations"


def include_object(obj, name, type_, reflected, compare_to) -> bool:
    """Autogenerate compares only our models: Procrastinate's tables and indexes are managed
    by its vendored SQL, and would otherwise show up as tables to drop."""
    table = obj if type_ == "table" else getattr(obj, "table", None)
    table_name = getattr(table, "name", name) or ""
    return not table_name.startswith("procrastinate")


def alembic_config(url: str | None = None) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.set_main_option("sqlalchemy.url", url or settings().database_url)
    return cfg


def database_revisions(url: str | None = None) -> set[str]:
    engine = create_engine(url or settings().database_url)
    try:
        with engine.connect() as conn:
            return set(MigrationContext.configure(conn).get_current_heads())
    finally:
        engine.dispose()


def upgrade(url: str | None = None, revision: str = "head") -> str:
    """Upgrade, unless the database is already ahead of this code.

    Auto-rollback (D16) redeploys the previous image against the newer schema. Migrations
    only ever expand, so the old code runs fine there; its migrate step just has nothing
    to do. Without this check Alembic would fail on the unknown revision and break the
    very rollback it is meant to allow.
    """
    cfg = alembic_config(url)
    known = {rev.revision for rev in ScriptDirectory.from_config(cfg).walk_revisions()}
    unknown = database_revisions(url) - known
    if unknown:
        log.warning("database is at %s, ahead of this code: nothing to migrate", sorted(unknown))
        return "ahead"
    command.upgrade(cfg, revision)
    return "upgraded"


def downgrade(url: str | None = None, revision: str = "base") -> None:
    command.downgrade(alembic_config(url), revision)
