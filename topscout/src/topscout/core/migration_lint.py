"""Expand/contract guard (D16): no revision may destroy what the previous release reads.

Auto-rollback redeploys the previous image against the NEW schema, so an upgrade may
only add. Dropping, renaming or retyping is a separate "contract" revision shipped a
release later, and it must say so in its docstring (a line starting "Contract:" naming
the expand revision it follows). This module renders each revision's upgrade SQL offline
and flags destructive statements in any revision that isn't marked as a contract.
"""

from __future__ import annotations

import io
import re
from contextlib import redirect_stdout
from dataclasses import dataclass

from alembic import command
from alembic.script import ScriptDirectory

from topscout.core.migrate import alembic_config

DESTRUCTIVE = re.compile(
    r"^[ \t]*("
    r"DROP\s+(TABLE|COLUMN|INDEX|TYPE|SCHEMA|VIEW|FUNCTION|TRIGGER|CONSTRAINT)"
    r"|ALTER\s+TABLE\s+\S+\s+(DROP|RENAME)"
    r"|ALTER\s+TABLE\s+\S+\s+ALTER\s+COLUMN\s+\S+\s+(TYPE|SET\s+NOT\s+NULL)"
    r"|ALTER\s+\w+\s+\S+\s+RENAME"
    r"|TRUNCATE"
    r")",
    re.IGNORECASE | re.MULTILINE,
)


@dataclass(frozen=True)
class Violation:
    revision: str
    statement: str


def upgrade_sql(revision: str, down: str | None) -> str:
    cfg = alembic_config("postgresql+psycopg://lint@localhost/lint")
    buf = io.StringIO()
    cfg.output_buffer = buf
    with redirect_stdout(io.StringIO()):
        command.upgrade(cfg, f"{down}:{revision}" if down else revision, sql=True)
    return buf.getvalue()


def is_contract(doc: str | None) -> bool:
    return any(line.strip().startswith("Contract:") for line in (doc or "").splitlines())


def violations() -> list[Violation]:
    found: list[Violation] = []
    scripts = ScriptDirectory.from_config(alembic_config())
    for rev in scripts.walk_revisions():
        if is_contract(rev.module.__doc__):
            continue
        sql = upgrade_sql(rev.revision, rev.down_revision)
        for match in DESTRUCTIVE.finditer(sql):
            line = sql[match.start() : sql.find("\n", match.start())].strip()
            found.append(Violation(rev.revision, line))
    return found
