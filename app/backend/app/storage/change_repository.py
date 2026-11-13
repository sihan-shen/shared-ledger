"""Correction proposal mapping and audits on the caller's transaction."""

from dataclasses import dataclass
from datetime import date
from uuid import UUID, uuid4

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.domain.allocations import Allocation, AllocationPlan
from app.domain.changes import ChangeKind, ChangeRequest, ChangeStatus, RefundDetails
from app.domain.transactions import TransactionContent, TransactionType
from app.storage.ledgers import LedgerUnavailable
from app.storage.repository import RevisionConflict


@dataclass(frozen=True, slots=True)
class AuditSnapshots:
    before: dict | None = None
    base_after: dict | None = None
    result: dict | None = None


def content_data(content):
    return {
        "type": content.type.value,
        "amount_cents": content.allocation_plan.amount_cents,
        "occurred_on": content.occurred_on.isoformat(),
        "category_id": str(content.category_id),
        "cash_actor_membership_id": str(content.cash_actor_membership_id),
        "note": content.note,
        "allocation_mode": "SPECIFIED",
        "shares": [
            {"membership_id": str(s.member_id), "amount_cents": s.amount_cents}
            for s in content.allocation_plan.shares
        ],
    }


def restore_content(data):
    return TransactionContent(
        TransactionType(data["type"]),
        date.fromisoformat(data["occurred_on"]),
        UUID(data["category_id"]),
        UUID(data["cash_actor_membership_id"]),
        AllocationPlan(
            data["amount_cents"],
            tuple(Allocation(UUID(s["membership_id"]), s["amount_cents"]) for s in data["shares"]),
        ),
        data["note"],
    )


def refund_data(details):
    return (
        {
            "amount_cents": details.amount_cents,
            "received_by_membership_id": str(details.received_by_membership_id),
            "agreement": details.agreement,
        }
        if details
        else None
    )


def restore_refund(data):
    return (
        RefundDetails(
            data["amount_cents"], UUID(data["received_by_membership_id"]), data["agreement"]
        )
        if data is not None
        else None
    )


def change_snapshot(change):
    return {
        "id": str(change.id),
        "ledger_id": str(change.ledger_id),
        "transaction_id": str(change.transaction_id),
        "base_version_id": str(change.base_version_id),
        "applicant_id": str(change.applicant_id),
        "kind": change.kind.value,
        "purpose": "REFUND" if change.refund_metadata else "GENERAL",
        "refund_metadata": refund_data(change.refund_metadata),
        "proposed": content_data(change.proposed) if change.proposed else None,
        "reason": change.reason,
        "created_at": change.created_at.isoformat(),
        "attempt_no": change.attempt_no,
        "status": change.status.value,
        "row_revision": change.row_revision,
        "removed_left_relations": [
            {"membership_id": str(mid), "role": role}
            for mid, role in sorted(change.removed_left_relations, key=lambda r: (str(r[0]), r[1]))
        ],
        "handled_by": str(change.handled_by) if change.handled_by else None,
        "handled_at": change.handled_at.isoformat() if change.handled_at else None,
        "decision_reason": change.decision_reason,
        "result_version_id": str(change.result_version_id) if change.result_version_id else None,
    }


class ChangeRepository:
    def __init__(self, connection):
        self.connection = connection

    def load_locked(self, ledger_id, request_id):
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                "SELECT * FROM change_requests WHERE ledger_id=%s AND id=%s FOR UPDATE",
                (ledger_id, request_id),
            )
            row = cursor.fetchone()
        if row is None:
            raise LedgerUnavailable("申请不存在或不可访问")
        return ChangeRequest(
            **{
                **row,
                "proposed": restore_content(row["proposed"]) if row["proposed"] else None,
                "kind": ChangeKind(row["kind"]),
                "refund_metadata": restore_refund(row["refund_metadata"]),
                "status": ChangeStatus(row["status"]),
                "removed_left_relations": frozenset(
                    (UUID(r["membership_id"]), r["role"]) for r in row["removed_left_relations"]
                ),
            }
        )

    def insert(self, change):
        row = change_snapshot(change)
        row["proposed"], row["removed_left_relations"] = (
            Jsonb(row["proposed"]) if row["proposed"] is not None else None,
            Jsonb(row["removed_left_relations"]),
        )
        row["refund_metadata"] = Jsonb(row["refund_metadata"]) if row["refund_metadata"] else None
        self.connection.execute(
            "INSERT INTO change_requests (id,ledger_id,transaction_id,base_version_id,applicant_id,"
            "proposed,reason,created_at,attempt_no,status,row_revision,"
            "kind,removed_left_relations,refund_metadata) VALUES "
            "(%(id)s,%(ledger_id)s,%(transaction_id)s,%(base_version_id)s,%(applicant_id)s,"
            "%(proposed)s,%(reason)s,%(created_at)s,%(attempt_no)s,%(status)s,%(row_revision)s,"
            "%(kind)s,%(removed_left_relations)s,%(refund_metadata)s)",
            row,
        )

    def save(self, change, expected_revision):
        row = change_snapshot(change)
        row.update(
            proposed=Jsonb(row["proposed"]) if row["proposed"] is not None else None,
            removed_left_relations=Jsonb(row["removed_left_relations"]),
            refund_metadata=Jsonb(row["refund_metadata"]) if row["refund_metadata"] else None,
            expected_revision=expected_revision,
        )
        result = self.connection.execute(
            "UPDATE change_requests SET proposed=%(proposed)s,reason=%(reason)s,status=%(status)s,"
            "row_revision=%(row_revision)s,removed_left_relations=%(removed_left_relations)s,"
            "refund_metadata=%(refund_metadata)s,"
            "handled_by=%(handled_by)s,handled_at=%(handled_at)s,"
            "decision_reason=%(decision_reason)s,"
            "result_version_id=%(result_version_id)s WHERE id=%(id)s AND ledger_id=%(ledger_id)s "
            "AND row_revision=%(expected_revision)s",
            row,
        )
        if result.rowcount != 1:
            raise RevisionConflict("申请已变化，请刷新后重试")

    def audit(self, change, actor, action, snapshots: AuditSnapshots):
        before, base_after, result = snapshots.before, snapshots.base_after, snapshots.result
        operation_id = uuid4()
        after = {"request": change_snapshot(change)}
        if base_after is not None:
            after["base_version"] = base_after
        if result is not None:
            after["result_version"] = result
        self.connection.execute(
            "INSERT INTO audit_logs (id,ledger_id,actor_user_id,actor_membership_id,action,"
            "object_change_request_id,object_version_id,before_json,after_json,created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp())",
            (
                operation_id,
                change.ledger_id,
                actor.user_id,
                actor.id,
                action + "_CHANGE",
                change.id,
                (change.result_version_id or change.base_version_id)
                if action == "APPROVE"
                else None,
                Jsonb(before) if before else None,
                Jsonb(after),
            ),
        )
        return operation_id
