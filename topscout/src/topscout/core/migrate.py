"""Alembic, driven from code: the migrations ship inside the package (and the image)."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config

from topscout.settings import settings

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


def upgrade(url: str | None = None, revision: str = "head") -> None:
    command.upgrade(alembic_config(url), revision)


def downgrade(url: str | None = None, revision: str = "base") -> None:
    command.downgrade(alembic_config(url), revision)
