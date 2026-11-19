"""Persistent first-entry commands; one locked ledger transaction per write, unlocked reads."""

from collections.abc import Callable
from dataclasses import asdict
from uuid import UUID, uuid4

import psycopg

from app.domain.ledgers import Ledger, Membership, MembershipRole
from app.domain.transactions import TransactionVersion
from app.storage.accounting import AccountingRepository
from app.storage.auth import PostgresAuth
from app.storage.repository import (
    LedgerUnavailable,
    LedgerWrite,
    Page,
    ReceiptStore,
    RevisionConflict,
    SessionAuth,
    VersionRepository,
    active_ledger_context,
    audit_snapshot,
    read_connection,
    transaction_content,
    version_info,
)


def _tx_command(action: str, **fields) -> dict:
    data = fields.get("data")
    if data is not None:
        data = {**data, "shares": sorted(data["shares"], key=lambda share: share["membership_id"])}
        # Existing expense receipts predate the optional type field; keep canonical form unchanged.
        if data.get("type", "EXPENSE") == "EXPENSE":
            data.pop("type", None)
    version_id = fields.get("version_id")
    reason = fields.get("reason")
    return {
        "action": action,
        "version_id": str(version_id) if version_id else None,
        "data": data,
        "expected_revision": fields.get("expected_revision"),
        "reason": reason.strip() if reason is not None else None,
    }


class PostgresTransactions:
    """One connection/transaction per command; all ledger writers lock user -> ledger -> rows."""

    def __init__(self, dsn: str, auth: PostgresAuth) -> None:
        self._dsn, self._auth = dsn, auth

    @staticmethod
    def _visible(
        connection, ledger: Ledger, actor: Membership, version_id: UUID, *, for_update=False
    ):
        try:
            version = VersionRepository(connection).load(
                ledger.id, version_id, for_update=for_update
            )
        except PermissionError:
            raise LedgerUnavailable("收支不存在或不可访问") from None
        if not ledger.can_view(actor, version):
            raise LedgerUnavailable("收支不存在或不可访问")
        return version

    @staticmethod
    def _authorize(actor: Membership, version: TransactionVersion, action: str) -> None:
        if action == "VOID" and MembershipRole.ADMIN in actor.roles:
            return
        if action in ("APPROVE", "REJECT"):
            actor.require_reviewer()
            if actor.id == version.entered_by_membership_id:
                raise PermissionError("不能审核自己录入的版本")
        elif actor.id != version.entered_by_membership_id:
            raise PermissionError("只有版本录入人可以执行此操作")

    def create_draft(self, req: LedgerWrite, data: dict) -> dict:
        command = _tx_command("CREATE_DRAFT", data=data)
        with psycopg.connect(self._dsn) as connection:
            ledger, actor = active_ledger_context(
                connection, self._auth, req.session, req.ledger_id, writable=True
            )
            receipts = ReceiptStore(connection, "transaction_requests", actor.user_id, req)
            previous = receipts.find(command)
            if previous is not None:
                version = self._visible(connection, ledger, actor, previous["version_id"])
                return {
                    **version_info(connection, ledger, actor, version),
                    "operation_id": previous["operation_id"],
                }
            content = transaction_content(ledger, command["data"])
            ledger.validate_content(content)
            version = TransactionVersion(uuid4(), actor.id, content, ledger_id=ledger.id)
            repository = VersionRepository(connection)
            repository.insert(version)
            operation_id = repository.append_audit(
                version, actor.user_id, actor.id, "CREATE_DRAFT", None
            )
            receipts.save(command, version.id, operation_id)
            return {
                **version_info(connection, ledger, actor, version),
                "operation_id": operation_id,
            }

    def edit(self, req: LedgerWrite, version_id: UUID, data: dict, expected_revision: int) -> dict:
        command = _tx_command(
            "EDIT",
            version_id=version_id,
            data=data,
            expected_revision=expected_revision,
        )

        def apply(ledger: Ledger, actor: Membership, version: TransactionVersion) -> bool:
            content = transaction_content(ledger, command["data"])
            ledger.validate_content(content)
            version.edit(actor.id, content)
            return True

        return self._mutate(req, version_id, expected_revision, command, apply)

    def submit(self, req: LedgerWrite, version_id: UUID, expected_revision: int) -> dict:
        command = _tx_command("SUBMIT", version_id=version_id, expected_revision=expected_revision)

        def apply(ledger: Ledger, actor: Membership, version: TransactionVersion) -> bool:
            ledger.validate_content(version.content)
            version.submit(actor.id)
            return False

        return self._mutate(req, version_id, expected_revision, command, apply)

    def withdraw(
        self, req: LedgerWrite, version_id: UUID, expected_revision: int, reason: str
    ) -> dict:
        command = _tx_command(
            "WITHDRAW",
            version_id=version_id,
            expected_revision=expected_revision,
            reason=reason,
        )

        def apply(_ledger: Ledger, actor: Membership, version: TransactionVersion) -> bool:
            version.withdraw(actor.id, command["reason"])
            return False

        return self._mutate(req, version_id, expected_revision, command, apply)

    def approve(self, req: LedgerWrite, version_id: UUID, expected_revision: int) -> dict:
        command = _tx_command("APPROVE", version_id=version_id, expected_revision=expected_revision)

        def apply(ledger: Ledger, actor: Membership, version: TransactionVersion) -> bool:
            ledger.require_member(version.entered_by_membership_id)
            ledger.validate_content(version.content)
            version.approve(actor.id)
            return False

        return self._mutate(req, version_id, expected_revision, command, apply)

    def reject(
        self, req: LedgerWrite, version_id: UUID, expected_revision: int, reason: str
    ) -> dict:
        command = _tx_command(
            "REJECT",
            version_id=version_id,
            expected_revision=expected_revision,
            reason=reason,
        )

        def apply(_ledger: Ledger, actor: Membership, version: TransactionVersion) -> bool:
            version.reject(actor.id, command["reason"])
            return False

        return self._mutate(req, version_id, expected_revision, command, apply)

    def void(self, req: LedgerWrite, version_id: UUID, expected_revision: int, reason: str) -> dict:
        command = _tx_command(
            "VOID",
            version_id=version_id,
            expected_revision=expected_revision,
            reason=reason,
        )

        def apply(_ledger: Ledger, actor: Membership, version: TransactionVersion) -> bool:
            version.void(actor.id, command["reason"], is_admin=MembershipRole.ADMIN in actor.roles)
            return False

        return self._mutate(req, version_id, expected_revision, command, apply)

    def _mutate(
        self,
        req: LedgerWrite,
        version_id: UUID,
        expected_revision: int,
        command: dict,
        apply: Callable[[Ledger, Membership, TransactionVersion], bool],
    ) -> dict:
        action = command["action"]
        with psycopg.connect(self._dsn) as connection:
            ledger, actor = active_ledger_context(
                connection, self._auth, req.session, req.ledger_id, writable=True
            )
            receipts = ReceiptStore(connection, "transaction_requests", actor.user_id, req)
            previous = receipts.find(command)
            if previous is not None:
                version = self._visible(connection, ledger, actor, previous["version_id"])
                self._authorize(actor, version, action)
                return {
                    **version_info(connection, ledger, actor, version),
                    "operation_id": previous["operation_id"],
                }
            version = self._visible(connection, ledger, actor, version_id, for_update=True)
            self._authorize(actor, version, action)
            if version.row_revision != expected_revision:
                raise RevisionConflict("版本已变化，请刷新后重试")
            before = audit_snapshot(version)
            update_allocations = apply(ledger, actor, version)
            repository = VersionRepository(connection)
            repository.save(version, expected_revision, update_allocations=update_allocations)
            if action == "APPROVE":
                result = connection.execute(
                    "UPDATE transactions SET current_version_id=%s,"
                    "first_approved_at=clock_timestamp() "
                    "WHERE id=(SELECT transaction_id FROM transaction_versions WHERE id=%s) "
                    "AND current_version_id IS NULL AND first_approved_at IS NULL",
                    (version.id, version.id),
                )
                if result.rowcount != 1:
                    raise RevisionConflict("收支已有生效版本，请刷新后处理")
            operation_id = repository.append_audit(version, actor.user_id, actor.id, action, before)
            if action == "APPROVE":
                AccountingRepository(connection).reconcile(ledger, actor, operation_id)
            receipts.save(command, version.id, operation_id)
            return {
                **version_info(connection, ledger, actor, version),
                "operation_id": operation_id,
            }

    def get(self, caller: SessionAuth, ledger_id: UUID, version_id: UUID) -> dict:
        with read_connection(self._dsn) as connection:
            ledger, actor = active_ledger_context(connection, self._auth, caller, ledger_id)
            return version_info(
                connection, ledger, actor, self._visible(connection, ledger, actor, version_id)
            )

    def list(self, caller: SessionAuth, ledger_id: UUID, view: str, page: Page) -> dict:
        with read_connection(self._dsn) as connection:
            ledger, actor = active_ledger_context(connection, self._auth, caller, ledger_id)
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
                (*params, page.limit + 1, page.offset),
            ).fetchall()
            return {
                "items": [
                    version_info(
                        connection, ledger, actor, self._visible(connection, ledger, actor, row[0])
                    )
                    for row in rows[: page.limit]
                ],
                "next_offset": page.offset + page.limit if len(rows) > page.limit else None,
            }

    def figures(self, caller: SessionAuth, ledger_id: UUID) -> dict:
        with read_connection(self._dsn) as connection:
            ledger, _ = active_ledger_context(connection, self._auth, caller, ledger_id)
            figures = AccountingRepository(connection).figures(ledger)
            return {
                **asdict(figures),
                "scope": "LEDGER_PERIOD",
                "difference_cents": figures.income_cents - figures.expense_cents,
                "members": [
                    {**asdict(m), "balance_cents": m.balance_cents} for m in figures.members
                ],
            }

    def history(self, caller: SessionAuth, ledger_id: UUID, version_id: UUID) -> dict:
        with read_connection(self._dsn) as connection:
            ledger, actor = active_ledger_context(connection, self._auth, caller, ledger_id)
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
