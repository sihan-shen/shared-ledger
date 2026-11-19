"""Idempotent schema initialization for a dedicated PostgreSQL database."""

from pathlib import Path

import psycopg

_MIGRATIONS = (
    "001_initial.sql",
    "002_auth.sql",
    "003_ledger_opening.sql",
    "004_members.sql",
    "005_first_approval.sql",
    "006_repayments.sql",
    "007_income_category.sql",
    "008_void_unapproved.sql",
    "009_corrections.sql",
    "010_approved_void.sql",
    "011_refunds.sql",
)


def initialize_schema(dsn: str) -> None:
    """Apply current schema versions in order, without rewriting old SQL."""
    with psycopg.connect(dsn) as connection:
        connection.execute("SELECT pg_advisory_xact_lock(427001)")
        connection.execute("CREATE TABLE IF NOT EXISTS ledger_schema (version integer PRIMARY KEY)")
        versions = connection.execute(
            "SELECT version FROM ledger_schema ORDER BY version"
        ).fetchall()
        if versions != [(number,) for number in range(1, len(versions) + 1)] or len(versions) > len(
            _MIGRATIONS
        ):
            raise RuntimeError("数据库结构版本不受支持")
        for number, script in enumerate(_MIGRATIONS, start=1):
            if number > len(versions):
                connection.execute(Path(__file__).with_name(script).read_text())
                connection.execute("INSERT INTO ledger_schema VALUES (%s)", (number,))
