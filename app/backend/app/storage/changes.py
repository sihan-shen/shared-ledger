"""Correction and void commands inside one locked ledger transaction, unlocked on reads."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row

from app.domain.changes import ChangeConflict, ChangeKind, ChangeRequest, ChangeStatus
from app.domain.ledgers import Ledger, LedgerStatus, Membership, MembershipRole
from app.domain.limits import required_reason
from app.domain.transactions import TransactionStatus, TransactionVersion, content_relations
from app.storage.accounting import AccountingRepository
from app.storage.change_repository import (
    ChangeRepository,
    change_snapshot,
    refund_data,
    restore_refund,
)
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


@dataclass(frozen=True, slots=True)
class _Context:
    connection: psycopg.Connection
    ledger: Ledger
    actor: Membership
    repository: ChangeRepository
    versions: VersionRepository


def _normalized_proposal(payload: dict) -> tuple[dict | None, str, object]:
    reason = required_reason(payload["reason"])
    refund = restore_refund(payload.get("refund_metadata"))
    proposed = payload.get("proposed")
    if proposed is not None:
        proposed = {
            **proposed,
            "shares": sorted(proposed["shares"], key=lambda s: s["membership_id"]),
        }
    return proposed, reason, refund


def _change_command(action: str, **fields) -> dict:
    transaction_id = fields.get("transaction_id")
    request_id = fields.get("request_id")
    base_version_id = fields.get("base_version_id")
    reason = fields.get("reason")
    command = {
        "action": action,
        "transaction_id": str(transaction_id) if transaction_id else None,
        "request_id": str(request_id) if request_id else None,
        "base_version_id": str(base_version_id) if base_version_id else None,
        "expected_revision": fields.get("expected_revision"),
        "data": fields.get("data"),
        "reason": reason.strip() if reason is not None else None,
    }
    refund = fields.get("refund")
    if refund is not None:
        command.update(purpose="REFUND", refund_metadata=refund_data(refund))
    kind = fields.get("kind", ChangeKind.CORRECTION)
    if kind == ChangeKind.VOID:
        command["kind"] = kind.value
    return command


class PostgresChanges:
    def __init__(self, dsn, auth):
        self._dsn, self._auth = dsn, auth

    @staticmethod
    def _context(connection, auth, caller: SessionAuth, ledger_id: UUID, *, writable: bool = False):
        ledger, actor = active_ledger_context(
            connection, auth, caller, ledger_id, writable=writable
        )
        return _Context(
            connection,
            ledger,
            actor,
            ChangeRepository(connection),
            VersionRepository(connection),
        )

    @staticmethod
    def _transaction(connection, ledger_id, transaction_id, *, for_update: bool = False):
        lock = " FOR UPDATE" if for_update else ""
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                f"SELECT * FROM transactions WHERE id=%s AND ledger_id=%s{lock}",
                (transaction_id, ledger_id),
            )
            row = cursor.fetchone()
        if row is None:
            raise LedgerUnavailable("收支不存在或不可访问")
        return row

    @staticmethod
    def _visible(actor, change, transaction):
        return (
            change.status == ChangeStatus.APPROVED
            or actor.id in (change.applicant_id, transaction["created_by_membership_id"])
            or bool(actor.roles & {MembershipRole.ADMIN, MembershipRole.REVIEWER})
        )

    @staticmethod
    def _authorize_create(ledger: Ledger, actor: Membership, transaction: dict, *, refund: bool):
        if refund:
            ledger.require_admin(actor.user_id)
        else:
            ledger.require_correction_applicant(
                actor.user_id, transaction["created_by_membership_id"]
            )

    @staticmethod
    def _authorize_change(
        context: _Context,
        action: str,
        change: ChangeRequest,
        base: TransactionVersion,
        *,
        refund: bool = False,
    ) -> None:
        ledger, actor = context.ledger, context.actor
        if action in ("EDIT", "WITHDRAW"):
            if actor.id != change.applicant_id:
                raise PermissionError("只有申请人可编辑或撤回")
            if action == "EDIT" and (refund or change.refund_metadata is not None):
                ledger.require_admin(actor.user_id)
        else:
            ledger.require_correction_reviewer(
                actor.user_id, change.applicant_id, base.entered_by_membership_id
            )

    @staticmethod
    def _current(transaction, base):
        if (
            transaction["current_version_id"] != base.id
            or base.status != TransactionStatus.APPROVED
        ):
            raise ChangeConflict("依据版本已不再生效，请读取当前版本后发起新申请")

    def _info(self, context: _Context, change, transaction, base=None):
        connection, ledger, actor = context.connection, context.ledger, context.actor
        base = base or context.versions.load(ledger.id, change.base_version_id)
        writable = ledger.status == LedgerStatus.ACTIVE
        current = transaction["current_version_id"] == base.id
        pending = writable and current and change.status == ChangeStatus.PENDING
        independent = MembershipRole.REVIEWER in actor.roles and actor.id not in (
            change.applicant_id,
            base.entered_by_membership_id,
        )
        left_ids = {m.id for m in ledger.memberships if m.status.value == "LEFT"}
        removed_relations = {r for r in change.removed_left_relations if r[0] in left_ids}
        if change.proposed:
            removed_relations |= {
                r
                for r in content_relations(base.content) - content_relations(change.proposed)
                if r[0] in left_ids
            }
        removed = [
            {"membership_id": str(mid), "role": role}
            for mid, role in sorted(removed_relations, key=lambda r: (str(r[0]), r[1]))
        ]
        return {
            **change_snapshot(change),
            "base_version": version_info(connection, ledger, actor, base),
            "current_version_id": transaction["current_version_id"],
            "removed_left_relations": removed,
            "can_edit": pending
            and change.kind == ChangeKind.CORRECTION
            and actor.id == change.applicant_id
            and (change.refund_metadata is None or MembershipRole.ADMIN in actor.roles),
            "can_withdraw": pending and actor.id == change.applicant_id,
            "can_approve": pending and independent,
            "can_reject": pending and independent,
        }

    def get(self, caller: SessionAuth, ledger_id: UUID, request_id: UUID):
        with read_connection(self._dsn) as connection:
            context = self._context(connection, self._auth, caller, ledger_id)
            change = context.repository.load(ledger_id, request_id)
            transaction = self._transaction(connection, ledger_id, change.transaction_id)
            if not self._visible(context.actor, change, transaction):
                raise LedgerUnavailable("申请不存在或不可访问")
            return self._info(context, change, transaction)

    def list(
        self,
        caller: SessionAuth,
        ledger_id: UUID,
        *,
        view: str = "all",
        transaction_id: UUID | None = None,
        page: Page | None = None,
    ):
        page = page or Page()
        with read_connection(self._dsn) as connection:
            context = self._context(connection, self._auth, caller, ledger_id)
            actor = context.actor
            privileged = bool(actor.roles & {MembershipRole.ADMIN, MembershipRole.REVIEWER})
            where = {
                "all": "TRUE",
                "mine": "r.applicant_id=%s",
                "pending": "r.status='PENDING' AND r.applicant_id<>%s",
            }[view]
            if view == "pending":
                actor.require_reviewer()
                where += " AND v.entered_by_membership_id<>%s"
            params = [ledger_id, actor.id, actor.id, privileged]
            if view in ("mine", "pending"):
                params.append(actor.id)
            if view == "pending":
                params.append(actor.id)
            if transaction_id is not None:
                where += " AND r.transaction_id=%s"
                params.append(transaction_id)
            rows = connection.execute(
                "SELECT r.id FROM change_requests r JOIN transactions t ON t.id=r.transaction_id "
                "JOIN transaction_versions v ON v.id=r.base_version_id WHERE r.ledger_id=%s "
                "AND (r.status='APPROVED' OR r.applicant_id=%s OR "
                "t.created_by_membership_id=%s OR %s) AND "
                + where
                + " ORDER BY r.created_at DESC,r.id DESC LIMIT %s OFFSET %s",
                (*params, page.limit + 1, page.offset),
            ).fetchall()
            changes = [context.repository.load(ledger_id, row[0]) for row in rows[: page.limit]]
            return {
                "items": [
                    self._info(
                        context,
                        change,
                        self._transaction(connection, ledger_id, change.transaction_id),
                    )
                    for change in changes
                ],
                "next_offset": page.offset + page.limit if len(rows) > page.limit else None,
            }

    def _replay(
        self, context: _Context, receipts: ReceiptStore, action: str, command: dict
    ) -> dict | None:
        receipt = receipts.find(command)
        if receipt is None:
            return None
        ledger, actor = context.ledger, context.actor
        change = context.repository.load(ledger.id, receipt["request_id"])
        transaction = self._transaction(context.connection, ledger.id, change.transaction_id)
        base = context.versions.load(ledger.id, change.base_version_id)
        if not self._visible(actor, change, transaction):
            raise LedgerUnavailable("申请不存在或不可访问")
        if action == "CREATE":
            self._authorize_create(
                ledger, actor, transaction, refund=change.refund_metadata is not None
            )
        else:
            self._authorize_change(context, action, change, base)
        return {
            **self._info(context, change, transaction, base),
            "operation_id": receipt["operation_id"],
        }

    @staticmethod
    def _load_target(
        context: _Context,
        request_id: UUID,
        action: str,
        expected_revision: int,
        *,
        refund: bool = False,
    ):
        ledger, actor = context.ledger, context.actor
        change = context.repository.load(ledger.id, request_id, for_update=True)
        transaction = PostgresChanges._transaction(
            context.connection, ledger.id, change.transaction_id, for_update=True
        )
        base = context.versions.load(ledger.id, change.base_version_id, for_update=True)
        if not PostgresChanges._visible(actor, change, transaction):
            raise LedgerUnavailable("申请不存在或不可访问")
        PostgresChanges._authorize_change(context, action, change, base, refund=refund)
        if change.row_revision != expected_revision:
            raise RevisionConflict("申请已变化，请刷新后重试")
        PostgresChanges._current(transaction, base)
        change.require_pending()
        return change, transaction, base

    def create(self, req: LedgerWrite, transaction_id: UUID, payload: dict) -> dict:
        proposed, reason, refund = _normalized_proposal(payload)
        kind = ChangeKind(payload["kind"])
        base_version_id = UUID(str(payload["base_version_id"]))
        expected_revision = payload["expected_revision"]
        command = _change_command(
            "CREATE",
            transaction_id=transaction_id,
            base_version_id=base_version_id,
            expected_revision=expected_revision,
            data=proposed,
            reason=reason,
            kind=kind,
            refund=refund,
        )
        with psycopg.connect(self._dsn) as connection:
            context = self._context(
                connection, self._auth, req.session, req.ledger_id, writable=True
            )
            receipts = ReceiptStore(
                connection, "change_request_commands", context.actor.user_id, req
            )
            replay = self._replay(context, receipts, "CREATE", command)
            if replay is not None:
                return replay
            ledger, actor = context.ledger, context.actor
            transaction = self._transaction(connection, ledger.id, transaction_id, for_update=True)
            self._authorize_create(ledger, actor, transaction, refund=refund is not None)
            try:
                base = context.versions.load(ledger.id, base_version_id, for_update=True)
            except PermissionError:
                raise LedgerUnavailable("依据版本不存在或不可访问") from None
            self._current(transaction, base)
            if base.row_revision != expected_revision:
                raise RevisionConflict("依据版本已变化，请刷新后重试")
            if connection.execute(
                "SELECT 1 FROM change_requests WHERE transaction_id=%s AND status='PENDING'",
                (transaction_id,),
            ).fetchone():
                raise ChangeConflict("此收支已有待处理更正或作废申请")
            if kind == ChangeKind.CORRECTION:
                proposed_content = transaction_content(ledger, proposed)
                removed = ledger.correction_removals(
                    base.content, base.content, proposed_content, ()
                )
            else:
                proposed_content, removed = None, frozenset()
            if refund is not None:
                refund.validate_adjustment(base.content, kind, proposed_content)
            attempt = connection.execute(
                "SELECT COALESCE(max(attempt_no),0)+1 FROM change_requests WHERE transaction_id=%s",
                (transaction_id,),
            ).fetchone()[0]
            change = ChangeRequest(
                uuid4(),
                ledger.id,
                transaction_id,
                base.id,
                actor.id,
                proposed_content,
                reason,
                datetime.now(UTC),
                attempt,
                removed_left_relations=removed,
                kind=kind,
                refund_metadata=refund,
            )
            context.repository.insert(change)
            operation_id = context.repository.audit(change, actor, "CREATE")
            receipts.save(command, change.id, operation_id)
            return {
                **self._info(context, change, transaction, base),
                "operation_id": operation_id,
            }

    def edit(self, req: LedgerWrite, request_id: UUID, payload: dict) -> dict:
        proposed, reason, refund = _normalized_proposal(payload)
        expected_revision = payload["expected_revision"]
        command = _change_command(
            "EDIT",
            request_id=request_id,
            expected_revision=expected_revision,
            data=proposed,
            reason=reason,
            refund=refund,
        )
        with psycopg.connect(self._dsn) as connection:
            context = self._context(
                connection, self._auth, req.session, req.ledger_id, writable=True
            )
            receipts = ReceiptStore(
                connection, "change_request_commands", context.actor.user_id, req
            )
            replay = self._replay(context, receipts, "EDIT", command)
            if replay is not None:
                return replay
            change, transaction, base = self._load_target(
                context, request_id, "EDIT", expected_revision, refund=refund is not None
            )
            if change.kind == ChangeKind.VOID:
                raise ValueError("作废申请如需修改原因，请撤回后新建申请")
            before = {"request": change_snapshot(change)}
            proposed_content = transaction_content(context.ledger, proposed)
            removed = context.ledger.correction_removals(
                base.content, change.proposed, proposed_content, change.removed_left_relations
            )
            if refund is not None:
                refund.validate_adjustment(base.content, change.kind, proposed_content)
            change = change.edit(context.actor.id, proposed_content, reason, removed, refund)
            context.repository.save(change, expected_revision)
            operation_id = context.repository.audit(change, context.actor, "EDIT", before)
            receipts.save(command, change.id, operation_id)
            return {
                **self._info(context, change, transaction, base),
                "operation_id": operation_id,
            }

    def approve(self, req: LedgerWrite, request_id: UUID, expected_revision: int) -> dict:
        command = _change_command(
            "APPROVE", request_id=request_id, expected_revision=expected_revision
        )
        with psycopg.connect(self._dsn) as connection:
            context = self._context(
                connection, self._auth, req.session, req.ledger_id, writable=True
            )
            receipts = ReceiptStore(
                connection, "change_request_commands", context.actor.user_id, req
            )
            replay = self._replay(context, receipts, "APPROVE", command)
            if replay is not None:
                return replay
            change, transaction, base = self._load_target(
                context, request_id, "APPROVE", expected_revision
            )
            change, before, after_extra = self._apply_approval(context, change, transaction, base)
            context.repository.save(change, expected_revision)
            operation_id = context.repository.audit(
                change, context.actor, "APPROVE", before, after_extra=after_extra
            )
            AccountingRepository(connection).reconcile(context.ledger, context.actor, operation_id)
            receipts.save(command, change.id, operation_id)
            return {
                **self._info(context, change, transaction, base),
                "operation_id": operation_id,
            }

    def _apply_approval(
        self,
        context: _Context,
        change: ChangeRequest,
        transaction: dict,
        base: TransactionVersion,
    ) -> tuple[ChangeRequest, dict, dict]:
        ledger, actor, connection = context.ledger, context.actor, context.connection
        applicant_user_id = next(
            m.user_id for m in ledger.memberships if m.id == change.applicant_id
        )
        if change.refund_metadata:
            ledger.require_admin(applicant_user_id)
            change.refund_metadata.validate_adjustment(base.content, change.kind, change.proposed)
        else:
            ledger.require_correction_applicant(
                applicant_user_id, transaction["created_by_membership_id"]
            )
        before_revision = base.row_revision
        before = {"request": change_snapshot(change), "base_version": audit_snapshot(base)}
        result = None
        if change.kind == ChangeKind.VOID:
            base.approve_void(change.reason)
            context.versions.save(base, before_revision)
        else:
            ledger.correction_removals(
                base.content,
                change.proposed,
                change.proposed,
                change.removed_left_relations,
            )
            base.supersede()
            context.versions.save(base, before_revision)
            result = TransactionVersion.approved_correction(
                uuid4(),
                change.applicant_id,
                change.proposed,
                ledger_id=ledger.id,
                reviewer_id=actor.id,
            )
            version_no = connection.execute(
                "SELECT version_no+1 FROM transaction_versions WHERE id=%s", (base.id,)
            ).fetchone()[0]
            context.versions.insert_correction(result, transaction["id"], version_no)
        next_id = result.id if result else None
        updated = connection.execute(
            "UPDATE transactions SET current_version_id=%s WHERE id=%s AND current_version_id=%s",
            (next_id, transaction["id"], base.id),
        )
        if updated.rowcount != 1:
            raise ChangeConflict("生效依据已变化")
        transaction["current_version_id"] = next_id
        decided = change.decide(actor.id, "APPROVE", datetime.now(UTC), result_version_id=next_id)
        after_extra = {"base_version": audit_snapshot(base)}
        if result is not None:
            after_extra["result_version"] = audit_snapshot(result)
        return decided, before, after_extra

    def reject(
        self, req: LedgerWrite, request_id: UUID, expected_revision: int, reason: str
    ) -> dict:
        clean_reason = required_reason(reason)
        command = _change_command(
            "REJECT",
            request_id=request_id,
            expected_revision=expected_revision,
            reason=clean_reason,
        )
        return self._decide(req, request_id, expected_revision, command, clean_reason)

    def withdraw(self, req: LedgerWrite, request_id: UUID, expected_revision: int) -> dict:
        command = _change_command(
            "WITHDRAW", request_id=request_id, expected_revision=expected_revision
        )
        return self._decide(req, request_id, expected_revision, command)

    def _decide(
        self,
        req: LedgerWrite,
        request_id: UUID,
        expected_revision: int,
        command: dict,
        reason: str | None = None,
    ) -> dict:
        action = command["action"]
        with psycopg.connect(self._dsn) as connection:
            context = self._context(
                connection, self._auth, req.session, req.ledger_id, writable=True
            )
            receipts = ReceiptStore(
                connection, "change_request_commands", context.actor.user_id, req
            )
            replay = self._replay(context, receipts, action, command)
            if replay is not None:
                return replay
            change, transaction, base = self._load_target(
                context, request_id, action, expected_revision
            )
            before = {"request": change_snapshot(change)}
            change = change.decide(context.actor.id, action, datetime.now(UTC), reason=reason)
            context.repository.save(change, expected_revision)
            operation_id = context.repository.audit(change, context.actor, action, before)
            receipts.save(command, change.id, operation_id)
            return {
                **self._info(context, change, transaction, base),
                "operation_id": operation_id,
            }
