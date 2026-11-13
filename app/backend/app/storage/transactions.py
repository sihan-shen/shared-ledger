"""Persistent first-entry commands, composed with the existing application service."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.application.transactions import TransactionService
from app.domain.ledgers import MembershipRole
from app.domain.transactions import (
    TransactionContent,
    TransactionVersion,
)
from app.storage.accounting import AccountingRepository
from app.storage.auth import PostgresAuth
from app.storage.ledgers import LedgerUnavailable
from app.storage.repository import (
    LedgerRepository,
    RequestKeyConflict,
    RevisionConflict,
    VersionRepository,
    active_ledger_context,
    audit_snapshot,
    transaction_content,
    version_info,
)


@dataclass(frozen=True, slots=True)
class TransactionDraft:
    action: str
    version_id: UUID | None = None
    data: dict | None = None
    expected_revision: int | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class _VersionCommand:
    ledger_id: UUID
    version_id: UUID
    user_id: UUID
    expected_revision: int
    action: str
    change: Callable[[TransactionService, TransactionVersion], None]


class PostgresTransactions:
    """One connection/transaction per command; all ledger writers must lock ledger first.

    HTTP callers use execute with a session; user_id methods are trusted internal APIs.
    """

    def __init__(self, dsn: str, auth: PostgresAuth | None = None) -> None:
        self._dsn, self._auth = dsn, auth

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
                "005_first_approval.sql",
                "006_repayments.sql",
                "007_income_category.sql",
                "008_void_unapproved.sql",
                "009_corrections.sql",
                "010_approved_void.sql",
                "011_refunds.sql",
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
            version, _ = self._new(connection, ledger, version_id, user_id, content)
        return version

    @staticmethod
    def _new(connection, ledger, version_id, user_id, content):
        version = TransactionService(lambda _: ledger).create_draft(
            ledger.id, version_id, user_id, content
        )
        repository = VersionRepository(connection)
        repository.insert(version)
        operation_id = repository.append_audit(
            version, user_id, ledger.member_for_user(user_id).id, "CREATE_DRAFT", None
        )
        return version, operation_id

    def edit(
        self,
        ledger_id: UUID,
        version_id: UUID,
        user_id: UUID,
        expected_revision: int,
        content: TransactionContent,
    ) -> TransactionVersion:
        return self._change(
            _VersionCommand(
                ledger_id,
                version_id,
                user_id,
                expected_revision,
                "EDIT",
                lambda service, version: service.edit(version, user_id, content),
            )
        )

    def submit(
        self,
        ledger_id: UUID,
        version_id: UUID,
        user_id: UUID,
        expected_revision: int,
    ) -> TransactionVersion:
        return self._change(
            _VersionCommand(
                ledger_id,
                version_id,
                user_id,
                expected_revision,
                "SUBMIT",
                lambda service, version: service.submit(version, user_id),
            )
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
            _VersionCommand(
                ledger_id,
                version_id,
                user_id,
                expected_revision,
                "WITHDRAW",
                lambda service, version: service.withdraw(version, user_id, reason),
            )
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
            _VersionCommand(
                ledger_id,
                version_id,
                user_id,
                expected_revision,
                "REJECT",
                lambda service, version: service.reject(version, user_id, reason),
            )
        )

    def _change(self, command: _VersionCommand) -> TransactionVersion:
        if type(command.expected_revision) is not int or command.expected_revision < 1:
            raise ValueError("必须提供有效的原修订号")
        with psycopg.connect(self._dsn) as connection:
            ledger = LedgerRepository(connection).load_locked(command.ledger_id)
            version, _ = self._modify(connection, ledger, command)
        return version

    @staticmethod
    def _modify(connection, ledger, command: _VersionCommand):
        ledger.require_open()
        actor = ledger.member_for_user(command.user_id)
        repository = VersionRepository(connection)
        version = repository.load_locked(ledger.id, command.version_id)
        if version.row_revision != command.expected_revision:
            raise RevisionConflict("版本已变化，请刷新后重试")
        before = audit_snapshot(version)
        command.change(TransactionService(lambda _: ledger), version)
        repository.save(version, command.expected_revision)
        if command.action == "APPROVE":
            result = connection.execute(
                "UPDATE transactions SET current_version_id=%s,first_approved_at=clock_timestamp() "
                "WHERE id=(SELECT transaction_id FROM transaction_versions WHERE id=%s) "
                "AND current_version_id IS NULL AND first_approved_at IS NULL",
                (version.id, version.id),
            )
            if result.rowcount != 1:
                raise RevisionConflict("收支已有生效版本，请刷新后处理")
        operation_id = repository.append_audit(
            version, command.user_id, actor.id, command.action, before
        )
        if command.action == "APPROVE":
            AccountingRepository(connection).reconcile(ledger, actor, operation_id)
        return version, operation_id

    def _context(self, connection, token, ledger_id):
        return active_ledger_context(connection, self._auth, token, ledger_id)

    @staticmethod
    def _visible(connection, ledger, actor, version_id):
        try:
            version = VersionRepository(connection).load_locked(ledger.id, version_id)
        except PermissionError:
            raise LedgerUnavailable("收支不存在或不可访问") from None
        if not ledger.can_view(actor, version):
            raise LedgerUnavailable("收支不存在或不可访问")
        return version

    @staticmethod
    def _authorize(actor, version, action):
        if action == "VOID" and MembershipRole.ADMIN in actor.roles:
            return
        if action in ("APPROVE", "REJECT"):
            actor.require_reviewer()
            if actor.id == version.entered_by_membership_id:
                raise PermissionError("不能审核自己录入的版本")
        elif actor.id != version.entered_by_membership_id:
            raise PermissionError("只有版本录入人可以执行此操作")

    def execute(
        self,
        token: str,
        ledger_id: UUID,
        key: UUID,
        draft: TransactionDraft,
    ) -> dict:
        action = draft.action
        version_id = draft.version_id
        data = draft.data
        expected_revision = draft.expected_revision
        reason = draft.reason
        if action not in (
            "CREATE_DRAFT",
            "EDIT",
            "SUBMIT",
            "WITHDRAW",
            "APPROVE",
            "REJECT",
            "VOID",
        ):
            raise ValueError("未知操作")
        if data is not None:
            data = {
                **data,
                "shares": sorted(data["shares"], key=lambda share: share["membership_id"]),
            }
            # Existing expense receipts predate the optional type field. Keep their
            # canonical command unchanged so an uncertain old write can still be retried.
            if data.get("type", "EXPENSE") == "EXPENSE":
                data.pop("type", None)
        reason = reason.strip() if reason is not None else None
        command = {
            "action": action,
            "version_id": str(version_id) if version_id else None,
            "data": data,
            "expected_revision": expected_revision,
            "reason": reason,
        }
        with psycopg.connect(self._dsn) as connection:
            ledger, actor = self._context(connection, token, ledger_id)
            ledger.require_open()
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    "SELECT * FROM transaction_requests WHERE user_id=%s "
                    "AND ledger_id=%s AND key=%s",
                    (actor.user_id, ledger_id, key),
                )
                previous = cursor.fetchone()
            if previous is not None:
                if previous["command"] != command:
                    raise RequestKeyConflict("此请求键已用于不同内容")
                version = self._visible(connection, ledger, actor, previous["version_id"])
                self._authorize(actor, version, action)
                return {
                    **version_info(connection, ledger, actor, version),
                    "operation_id": previous["operation_id"],
                }
            if action == "CREATE_DRAFT":
                version, operation_id = self._new(
                    connection, ledger, uuid4(), actor.user_id, transaction_content(ledger, data)
                )
            else:
                version = self._visible(connection, ledger, actor, version_id)
                self._authorize(actor, version, action)
                content = transaction_content(ledger, data) if action == "EDIT" else None

                def change(service, saved):
                    if action == "EDIT":
                        service.edit(saved, actor.user_id, content)
                    elif action == "SUBMIT":
                        service.submit(saved, actor.user_id)
                    elif action == "WITHDRAW":
                        service.withdraw(saved, actor.user_id, reason)
                    elif action == "APPROVE":
                        service.approve(saved, actor.user_id)
                    elif action == "REJECT":
                        service.reject(saved, actor.user_id, reason)
                    else:
                        service.void(saved, actor.user_id, reason)

                version, operation_id = self._modify(
                    connection,
                    ledger,
                    _VersionCommand(
                        ledger.id,
                        version_id,
                        actor.user_id,
                        expected_revision,
                        action,
                        change,
                    ),
                )
            connection.execute(
                "INSERT INTO transaction_requests VALUES (%s,%s,%s,%s,%s,%s)",
                (actor.user_id, ledger_id, key, Jsonb(command), version.id, operation_id),
            )
            return {
                **version_info(connection, ledger, actor, version),
                "operation_id": operation_id,
            }

    def get(self, token: str, ledger_id: UUID, version_id: UUID) -> dict:
        with psycopg.connect(self._dsn) as connection:
            ledger, actor = self._context(connection, token, ledger_id)
            return version_info(
                connection, ledger, actor, self._visible(connection, ledger, actor, version_id)
            )

    def list(self, token: str, ledger_id: UUID, view: str, offset: int, limit: int) -> dict:
        with psycopg.connect(self._dsn) as connection:
            ledger, actor = self._context(connection, token, ledger_id)
            admin = MembershipRole.ADMIN in actor.roles
            reviewer = MembershipRole.REVIEWER in actor.roles
            if view == "pending":
                actor.require_reviewer()
            where = {
                "approved": "t.current_version_id=v.id",
                "mine": "t.created_by_membership_id=%s",
                "pending": "v.status='PENDING' AND v.entered_by_membership_id<>%s",
                "all": "TRUE",
            }[view]
            params = [ledger_id, actor.id, admin, reviewer]
            if view in ("mine", "pending"):
                params.append(actor.id)
            rows = connection.execute(
                "SELECT v.id FROM transaction_versions v "
                "JOIN transactions t ON t.id=v.transaction_id AND "
                "v.id=COALESCE(t.current_version_id,(SELECT last.id FROM transaction_versions last "
                "WHERE last.transaction_id=t.id ORDER BY last.version_no DESC LIMIT 1)) "
                "WHERE v.ledger_id=%s AND (v.status IN "
                "('APPROVED','SUPERSEDED') OR v.voided_from_status='APPROVED' "
                "OR v.entered_by_membership_id=%s "
                "OR %s OR (%s AND COALESCE(v.voided_from_status,v.status)<>'DRAFT')) AND "
                + where
                + " ORDER BY v.occurred_on DESC,t.created_at DESC NULLS LAST,v.id "
                "LIMIT %s OFFSET %s",
                (*params, limit + 1, offset),
            ).fetchall()
            return {
                "items": [
                    version_info(
                        connection, ledger, actor, self._visible(connection, ledger, actor, row[0])
                    )
                    for row in rows[:limit]
                ],
                "next_offset": offset + limit if len(rows) > limit else None,
            }

    def figures(self, token: str, ledger_id: UUID) -> dict:
        with psycopg.connect(self._dsn) as connection:
            ledger, _ = self._context(connection, token, ledger_id)
            figures = AccountingRepository(connection).figures(ledger)
            return {
                **asdict(figures),
                "scope": "LEDGER_PERIOD",
                "difference_cents": figures.income_cents - figures.expense_cents,
                "members": [
                    {**asdict(m), "balance_cents": m.balance_cents} for m in figures.members
                ],
            }

    def history(self, token, ledger_id, version_id):
        with psycopg.connect(self._dsn) as connection:
            ledger, actor = self._context(connection, token, ledger_id)
            self._visible(connection, ledger, actor, version_id)
            rows = connection.execute(
                "SELECT id FROM transaction_versions WHERE transaction_id="
                "(SELECT transaction_id FROM transaction_versions WHERE id=%s) ORDER BY version_no",
                (version_id,),
            ).fetchall()
            return {
                "items": [
                    version_info(
                        connection, ledger, actor, self._visible(connection, ledger, actor, row[0])
                    )
                    for row in rows
                ]
            }
