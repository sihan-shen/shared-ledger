"""Persistent first-entry commands, composed with the existing application service."""

from collections.abc import Callable
from dataclasses import asdict
from datetime import date
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.application.transactions import TransactionService
from app.domain.allocations import Allocation, AllocationPlan
from app.domain.ledgers import MembershipRole
from app.domain.transactions import (
    TransactionContent,
    TransactionStatus,
    TransactionType,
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
    audit_snapshot,
)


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
            version, _ = self._modify(
                connection, ledger, version_id, user_id, expected_revision, action, change
            )
        return version

    @staticmethod
    def _modify(connection, ledger, version_id, user_id, expected_revision, action, change):
        ledger.require_open()
        actor = ledger.member_for_user(user_id)
        repository = VersionRepository(connection)
        version = repository.load_locked(ledger.id, version_id)
        if version.row_revision != expected_revision:
            raise RevisionConflict("版本已变化，请刷新后重试")
        before = audit_snapshot(version)
        change(TransactionService(lambda _: ledger), version)
        repository.save(version, expected_revision)
        if action == "APPROVE":
            result = connection.execute(
                "UPDATE transactions SET current_version_id=%s,first_approved_at=clock_timestamp() "
                "WHERE id=(SELECT transaction_id FROM transaction_versions WHERE id=%s) "
                "AND current_version_id IS NULL AND first_approved_at IS NULL",
                (version.id, version.id),
            )
            if result.rowcount != 1:
                raise RevisionConflict("收支已有生效版本，请刷新后处理")
        operation_id = repository.append_audit(version, user_id, actor.id, action, before)
        if action == "APPROVE":
            AccountingRepository(connection).reconcile(ledger, actor, operation_id)
        return version, operation_id

    def _context(self, connection, token, ledger_id):
        if self._auth is None:
            raise RuntimeError("认证未配置")
        principal = self._auth.session_in(connection, token, lock_user=True)
        try:
            ledger = LedgerRepository(connection).load_locked(ledger_id)
            actor = ledger.member_for_user(principal.user_id)
            if ledger.status.value == "DELETED":
                raise PermissionError
        except PermissionError:
            raise LedgerUnavailable("账本不存在或不可访问") from None
        return ledger, actor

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

    @staticmethod
    def _content(ledger, data):
        shares = data["shares"]
        ids = [UUID(item["membership_id"]) for item in shares]
        if len(ids) != len(set(ids)):
            raise ValueError("同一承担人不能重复")
        if data["allocation_mode"] == "EQUAL":
            if any(item["amount_cents"] is not None for item in shares):
                raise ValueError("平均分摊不能指定个人金额")
            plan = AllocationPlan.equally(
                data["amount_cents"], {mid: ledger.require_member(mid).join_seq for mid in ids}
            )
        else:
            plan = AllocationPlan(
                data["amount_cents"],
                tuple(
                    Allocation(mid, item["amount_cents"])
                    for mid, item in zip(ids, shares, strict=True)
                ),
            )
        return TransactionContent(
            TransactionType(data.get("type", "EXPENSE")),
            date.fromisoformat(data["occurred_on"]),
            UUID(data["category_id"]),
            UUID(data["cash_actor_membership_id"]),
            plan,
            data["note"],
        )

    def execute(
        self,
        token: str,
        ledger_id: UUID,
        key: UUID,
        action: str,
        *,
        version_id: UUID | None = None,
        data: dict | None = None,
        expected_revision: int | None = None,
        reason: str | None = None,
    ) -> dict:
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
                    **self._info(connection, ledger, actor, version),
                    "operation_id": previous["operation_id"],
                }
            if action == "CREATE_DRAFT":
                version, operation_id = self._new(
                    connection, ledger, uuid4(), actor.user_id, self._content(ledger, data)
                )
            else:
                version = self._visible(connection, ledger, actor, version_id)
                self._authorize(actor, version, action)
                content = self._content(ledger, data) if action == "EDIT" else None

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
                    connection, ledger, version_id, actor.user_id, expected_revision, action, change
                )
            connection.execute(
                "INSERT INTO transaction_requests VALUES (%s,%s,%s,%s,%s,%s)",
                (actor.user_id, ledger_id, key, Jsonb(command), version.id, operation_id),
            )
            return {**self._info(connection, ledger, actor, version), "operation_id": operation_id}

    @staticmethod
    def _info(connection, ledger, actor, version):
        row = connection.execute(
            "SELECT v.transaction_id,v.version_no,t.created_at,t.current_version_id "
            "FROM transaction_versions v JOIN transactions t ON t.id=v.transaction_id "
            "WHERE v.id=%s",
            (version.id,),
        ).fetchone()
        writable = ledger.status.value == "ACTIVE"
        owner = actor.id == version.entered_by_membership_id
        editable = (
            writable
            and owner
            and version.status
            in (TransactionStatus.DRAFT, TransactionStatus.REJECTED, TransactionStatus.WITHDRAWN)
        )
        pending = writable and version.status == TransactionStatus.PENDING
        reviewer = MembershipRole.REVIEWER in actor.roles and not owner
        reviewed_at = None
        voided_by, voided_at = None, None
        if version.status == TransactionStatus.VOID:
            voided_by, voided_at = connection.execute(
                "SELECT actor_membership_id,created_at FROM audit_logs "
                "WHERE object_version_id=%s AND action='VOID' ORDER BY created_at DESC LIMIT 1",
                (version.id,),
            ).fetchone()
        if version.reviewed_by_membership_id is not None:
            reviewed_at = connection.execute(
                "SELECT max(created_at) FROM audit_logs WHERE object_version_id=%s AND action=%s",
                (
                    version.id,
                    "APPROVE" if version.status == TransactionStatus.APPROVED else "REJECT",
                ),
            ).fetchone()[0]
        return {
            **audit_snapshot(version),
            "transaction_id": row[0],
            "version_no": row[1],
            "created_at": row[2],
            "reviewed_at": reviewed_at,
            "voided_by_membership_id": voided_by,
            "voided_at": voided_at,
            "effective": row[3] == version.id,
            "can_edit": editable,
            "can_submit": editable,
            "can_withdraw": pending and owner,
            "can_approve": pending and reviewer,
            "can_reject": pending and reviewer,
            "can_void": writable
            and (owner or MembershipRole.ADMIN in actor.roles)
            and version.status
            in (TransactionStatus.DRAFT, TransactionStatus.REJECTED, TransactionStatus.WITHDRAWN),
        }

    def get(self, token: str, ledger_id: UUID, version_id: UUID) -> dict:
        with psycopg.connect(self._dsn) as connection:
            ledger, actor = self._context(connection, token, ledger_id)
            return self._info(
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
                "mine": "v.entered_by_membership_id=%s",
                "pending": "v.status='PENDING' AND v.entered_by_membership_id<>%s",
                "all": "TRUE",
            }[view]
            params = [ledger_id, actor.id, admin, reviewer]
            if view in ("mine", "pending"):
                params.append(actor.id)
            rows = connection.execute(
                "SELECT v.id FROM transaction_versions v "
                "JOIN transactions t ON t.id=v.transaction_id "
                "WHERE v.ledger_id=%s AND (v.status='APPROVED' OR v.entered_by_membership_id=%s "
                "OR %s OR (%s AND COALESCE(v.voided_from_status,v.status)<>'DRAFT')) AND "
                + where
                + " ORDER BY v.occurred_on DESC,t.created_at DESC NULLS LAST,v.id "
                "LIMIT %s OFFSET %s",
                (*params, limit + 1, offset),
            ).fetchall()
            return {
                "items": [
                    self._info(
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
