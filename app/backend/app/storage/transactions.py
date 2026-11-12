"""Persistent first-entry commands, composed with the existing application service."""

from collections.abc import Callable
from pathlib import Path
from uuid import UUID

import psycopg

from app.application.transactions import TransactionService
from app.domain.transactions import TransactionContent, TransactionVersion
from app.storage.repository import (
    LedgerRepository,
    RevisionConflict,
    VersionRepository,
    audit_snapshot,
)


class PostgresTransactions:
    """One connection/transaction per command; all ledger writers must lock ledger first.

    Only trusted authenticated callers may supply user_id. No business HTTP route is wired.
    Full approval is intentionally absent until effective versions and accounting are ready.
    """

    def __init__(self, dsn: str) -> None:
        self._dsn = dsn

    def initialize(self) -> None:
        """Apply current schema versions in order, without rewriting old SQL."""
        with psycopg.connect(self._dsn) as connection:
            connection.execute("SELECT pg_advisory_xact_lock(427001)")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS ledger_schema (version integer PRIMARY KEY)"
            )
            versions = connection.execute(
                "SELECT version FROM ledger_schema ORDER BY version"
            ).fetchall()
            scripts = (
                "001_initial.sql",
                "002_auth.sql",
                "003_ledger_opening.sql",
                "004_members.sql",
            )
            if versions != [(number,) for number in range(1, len(versions) + 1)] or len(
                versions
            ) > len(scripts):
                raise RuntimeError("数据库结构版本不受支持")
            for number, script in enumerate(scripts, start=1):
                if number > len(versions):
                    connection.execute(Path(__file__).with_name(script).read_text())
                    connection.execute("INSERT INTO ledger_schema VALUES (%s)", (number,))

    def create_draft(
        self, ledger_id: UUID, version_id: UUID, user_id: UUID, content: TransactionContent
    ) -> TransactionVersion:
        with psycopg.connect(self._dsn) as connection:
            ledger = LedgerRepository(connection).load_locked(ledger_id)
            service = TransactionService(lambda _: ledger)
            version = service.create_draft(ledger_id, version_id, user_id, content)
            repository = VersionRepository(connection)
            repository.insert(version)
            repository.append_audit(
                version,
                user_id,
                ledger.member_for_user(user_id).id,
                "CREATE_DRAFT",
                None,
            )
        return version

    def edit(
        self,
        ledger_id: UUID,
        version_id: UUID,
        user_id: UUID,
        expected_revision: int,
        content: TransactionContent,
    ) -> TransactionVersion:
        return self._change(
            ledger_id,
            version_id,
            user_id,
            expected_revision,
            "EDIT",
            lambda service, version: service.edit(version, user_id, content),
        )

    def submit(
        self,
        ledger_id: UUID,
        version_id: UUID,
        user_id: UUID,
        expected_revision: int,
    ) -> TransactionVersion:
        return self._change(
            ledger_id,
            version_id,
            user_id,
            expected_revision,
            "SUBMIT",
            lambda service, version: service.submit(version, user_id),
        )

    def withdraw(
        self,
        ledger_id: UUID,
        version_id: UUID,
        user_id: UUID,
        expected_revision: int,
        reason: str,
    ) -> TransactionVersion:
        return self._change(
            ledger_id,
            version_id,
            user_id,
            expected_revision,
            "WITHDRAW",
            lambda service, version: service.withdraw(version, user_id, reason),
        )

    def reject(
        self,
        ledger_id: UUID,
        version_id: UUID,
        user_id: UUID,
        expected_revision: int,
        reason: str,
    ) -> TransactionVersion:
        return self._change(
            ledger_id,
            version_id,
            user_id,
            expected_revision,
            "REJECT",
            lambda service, version: service.reject(version, user_id, reason),
        )

    def _change(
        self,
        ledger_id: UUID,
        version_id: UUID,
        user_id: UUID,
        expected_revision: int,
        action: str,
        change: Callable[[TransactionService, TransactionVersion], None],
    ) -> TransactionVersion:
        if type(expected_revision) is not int or expected_revision < 1:
            raise ValueError("必须提供有效的原修订号")
        with psycopg.connect(self._dsn) as connection:
            ledger = LedgerRepository(connection).load_locked(ledger_id)
            # Check current access before loading private version contents.
            ledger.require_open()
            actor = ledger.member_for_user(user_id)
            repository = VersionRepository(connection)
            version = repository.load_locked(ledger_id, version_id)
            if version.row_revision != expected_revision:
                raise RevisionConflict("版本已变化，请刷新后重试")
            before = audit_snapshot(version)
            change(TransactionService(lambda _: ledger), version)
            repository.save(version, expected_revision)
            repository.append_audit(version, user_id, actor.id, action, before)
        return version
