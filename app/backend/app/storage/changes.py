"""Correction commands coordinate real domain objects inside one locked ledger transaction."""

from datetime import UTC, datetime
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.domain.changes import (
    ChangeConflict,
    ChangeKind,
    ChangeRequest,
    ChangeStatus,
    relations,
    required_reason,
)
from app.domain.ledgers import MembershipRole
from app.domain.transactions import TransactionStatus, TransactionVersion
from app.storage.accounting import AccountingRepository
from app.storage.change_repository import (
    ChangeRepository,
    change_snapshot,
    refund_data,
    restore_refund,
)
from app.storage.ledgers import LedgerUnavailable
from app.storage.repository import (
    RequestKeyConflict,
    RevisionConflict,
    VersionRepository,
    active_ledger_context,
    audit_snapshot,
    transaction_content,
    version_info,
)


class PostgresChanges:
    def __init__(self, dsn, auth):
        self._dsn, self._auth = dsn, auth

    @staticmethod
    def _transaction(connection, ledger_id, transaction_id):
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                "SELECT * FROM transactions WHERE id=%s AND ledger_id=%s FOR UPDATE",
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
    def _authorize(ledger, actor, action, transaction, change=None, base=None, *, refund=False):
        refund = refund or (change is not None and change.refund_metadata is not None)
        if action == "CREATE":
            if refund:
                ledger.require_admin(actor.user_id)
            else:
                ledger.require_correction_applicant(
                    actor.user_id, transaction["created_by_membership_id"]
                )
        elif action in ("EDIT", "WITHDRAW"):
            if actor.id != change.applicant_id:
                raise PermissionError("只有申请人可编辑或撤回")
            if action == "EDIT" and refund:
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

    def _info(self, connection, ledger, actor, change, transaction, base=None):
        versions = VersionRepository(connection)
        base = base or versions.load_locked(ledger.id, change.base_version_id)
        writable = ledger.status.value == "ACTIVE"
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
                r for r in relations(base.content) - relations(change.proposed) if r[0] in left_ids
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

    def get(self, token, ledger_id, request_id):
        with psycopg.connect(self._dsn) as connection:
            ledger, actor = active_ledger_context(connection, self._auth, token, ledger_id)
            change = ChangeRepository(connection).load_locked(ledger_id, request_id)
            transaction = self._transaction(connection, ledger_id, change.transaction_id)
            if not self._visible(actor, change, transaction):
                raise LedgerUnavailable("申请不存在或不可访问")
            return self._info(connection, ledger, actor, change, transaction)

    def list(self, token, ledger_id, view, offset, limit, transaction_id=None):
        with psycopg.connect(self._dsn) as connection:
            ledger, actor = active_ledger_context(connection, self._auth, token, ledger_id)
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
                (*params, limit + 1, offset),
            ).fetchall()
            repository = ChangeRepository(connection)
            changes = [repository.load_locked(ledger_id, row[0]) for row in rows[:limit]]
            return {
                "items": [
                    self._info(
                        connection,
                        ledger,
                        actor,
                        change,
                        self._transaction(connection, ledger_id, change.transaction_id),
                    )
                    for change in changes
                ],
                "next_offset": offset + limit if len(rows) > limit else None,
            }

    def execute(
        self,
        token,
        ledger_id,
        key,
        action,
        *,
        transaction_id=None,
        request_id=None,
        base_version_id=None,
        expected_revision=None,
        data=None,
        reason=None,
        kind="CORRECTION",
        purpose="GENERAL",
        refund_metadata=None,
    ):
        if action not in ("CREATE", "EDIT", "APPROVE", "REJECT", "WITHDRAW"):
            raise ValueError("未知申请操作")
        kind = ChangeKind(kind)
        if purpose not in ("GENERAL", "REFUND") or (purpose == "REFUND") != (
            refund_metadata is not None
        ):
            raise ValueError("退款用途与资料必须一致")
        refund = restore_refund(refund_metadata)
        reason = reason.strip() if reason is not None else None
        if data is not None:
            data = {**data, "shares": sorted(data["shares"], key=lambda s: s["membership_id"])}
        command = {
            "action": action,
            "transaction_id": str(transaction_id) if transaction_id else None,
            "request_id": str(request_id) if request_id else None,
            "base_version_id": str(base_version_id) if base_version_id else None,
            "expected_revision": expected_revision,
            "data": data,
            "reason": reason,
        }
        if refund is not None:
            command.update(purpose="REFUND", refund_metadata=refund_data(refund))
        if kind == ChangeKind.VOID:
            command["kind"] = kind.value
        with psycopg.connect(self._dsn) as connection:
            ledger, actor = active_ledger_context(connection, self._auth, token, ledger_id)
            ledger.require_open()
            repository = ChangeRepository(connection)
            versions = VersionRepository(connection)
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    "SELECT * FROM change_request_commands WHERE user_id=%s "
                    "AND ledger_id=%s AND key=%s",
                    (actor.user_id, ledger_id, key),
                )
                receipt = cursor.fetchone()
            if receipt:
                if receipt["command"] != command:
                    raise RequestKeyConflict("此请求键已用于不同内容")
                change = repository.load_locked(ledger_id, receipt["request_id"])
                transaction = self._transaction(connection, ledger_id, change.transaction_id)
                base = versions.load_locked(ledger_id, change.base_version_id)
                if not self._visible(actor, change, transaction):
                    raise LedgerUnavailable("申请不存在或不可访问")
                self._authorize(ledger, actor, action, transaction, change, base)
                return {
                    **self._info(connection, ledger, actor, change, transaction, base),
                    "operation_id": receipt["operation_id"],
                }
            if action == "CREATE":
                transaction = self._transaction(connection, ledger_id, transaction_id)
                self._authorize(ledger, actor, action, transaction, refund=refund is not None)
                try:
                    base = versions.load_locked(ledger_id, base_version_id)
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
                    proposed = transaction_content(ledger, data, base.content)
                    removed = ledger.correction_removals(base.content, base.content, proposed, ())
                else:
                    if data is not None:
                        raise ValueError("作废申请不能修改原账内容")
                    proposed, removed = None, frozenset()
                if refund:
                    ledger.validate_refund(refund, base.content, kind, proposed)
                attempt = connection.execute(
                    "SELECT COALESCE(max(attempt_no),0)+1 FROM "
                    "change_requests WHERE transaction_id=%s",
                    (transaction_id,),
                ).fetchone()[0]
                change = ChangeRequest(
                    uuid4(),
                    ledger_id,
                    transaction_id,
                    base.id,
                    actor.id,
                    proposed,
                    required_reason(reason),
                    datetime.now(UTC),
                    attempt,
                    removed_left_relations=removed,
                    kind=kind,
                    refund_metadata=refund,
                )
                repository.insert(change)
                before, base_before, result = None, None, None
            else:
                change = repository.load_locked(ledger_id, request_id)
                transaction = self._transaction(connection, ledger_id, change.transaction_id)
                base = versions.load_locked(ledger_id, change.base_version_id)
                if not self._visible(actor, change, transaction):
                    raise LedgerUnavailable("申请不存在或不可访问")
                self._authorize(ledger, actor, action, transaction, change, base)
                if change.row_revision != expected_revision:
                    raise RevisionConflict("申请已变化，请刷新后重试")
                self._current(transaction, base)
                change.require_pending()
                before = {"request": change_snapshot(change)}
                base_before, result = None, None
                if action == "EDIT":
                    if change.kind == ChangeKind.VOID:
                        raise ValueError("作废申请如需修改原因，请撤回后新建申请")
                    proposed = transaction_content(ledger, data, base.content)
                    removed = ledger.correction_removals(
                        base.content, change.proposed, proposed, change.removed_left_relations
                    )
                    if refund:
                        ledger.validate_refund(refund, base.content, change.kind, proposed)
                    change = change.edit(actor.id, proposed, reason, removed, refund)
                elif action == "APPROVE":
                    applicant_user_id = next(
                        m.user_id for m in ledger.memberships if m.id == change.applicant_id
                    )
                    if change.refund_metadata:
                        ledger.require_admin(applicant_user_id)
                        ledger.validate_refund(
                            change.refund_metadata, base.content, change.kind, change.proposed
                        )
                    else:
                        ledger.require_correction_applicant(
                            applicant_user_id, transaction["created_by_membership_id"]
                        )
                    base_before = audit_snapshot(base)
                    if change.kind == ChangeKind.VOID:
                        base.approve_void(change.reason)
                        versions.save(base, base.row_revision - 1)
                    else:
                        ledger.correction_removals(
                            base.content,
                            change.proposed,
                            change.proposed,
                            change.removed_left_relations,
                        )
                        base.supersede()
                        versions.save(base, base.row_revision - 1)
                        result = TransactionVersion.approved_correction(
                            uuid4(),
                            change.applicant_id,
                            change.proposed,
                            ledger_id=ledger_id,
                            reviewer_id=actor.id,
                        )
                        version_no = connection.execute(
                            "SELECT version_no+1 FROM transaction_versions WHERE id=%s", (base.id,)
                        ).fetchone()[0]
                        versions.insert_correction(result, transaction["id"], version_no)
                    next_id = result.id if result else None
                    updated = connection.execute(
                        "UPDATE transactions SET current_version_id=%s "
                        "WHERE id=%s AND current_version_id=%s",
                        (next_id, transaction["id"], base.id),
                    )
                    if updated.rowcount != 1:
                        raise ChangeConflict("生效依据已变化")
                    transaction["current_version_id"] = next_id
                    change = change.decide(
                        actor.id, action, datetime.now(UTC), result_version_id=next_id
                    )
                else:
                    change = change.decide(actor.id, action, datetime.now(UTC), reason=reason)
                repository.save(change, expected_revision)
            if base_before is not None:
                before["base_version"] = base_before
            operation_id = repository.audit(
                change,
                actor,
                action,
                before,
                base_after=audit_snapshot(base) if base_before is not None else None,
                result=audit_snapshot(result) if result else None,
            )
            if action == "APPROVE":
                AccountingRepository(connection).reconcile(ledger, actor, operation_id)
            connection.execute(
                "INSERT INTO change_request_commands VALUES (%s,%s,%s,%s,%s,%s)",
                (actor.user_id, ledger_id, key, Jsonb(command), change.id, operation_id),
            )
            return {
                **self._info(connection, ledger, actor, change, transaction, base),
                "operation_id": operation_id,
            }
