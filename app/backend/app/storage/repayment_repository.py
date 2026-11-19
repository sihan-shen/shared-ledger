"""Repayment persistence on the caller's ledger transaction."""

from dataclasses import asdict
from datetime import datetime
from uuid import UUID, uuid4

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.domain.repayments import Repayment, RepaymentStatus
from app.storage.repository import RevisionConflict


def repayment_snapshot(repayment: Repayment) -> dict:
    return {
        key: value.isoformat()
        if isinstance(value, datetime)
        else str(value)
        if isinstance(value, UUID)
        else value
        for key, value in asdict(repayment).items()
    }


class RepaymentRepository:
    def __init__(self, connection):
        self.connection = connection

    def list(self, ledger_id: UUID, *, for_update: bool = False) -> tuple[Repayment, ...]:
        lock = " FOR UPDATE" if for_update else ""
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                f"SELECT * FROM repayments WHERE ledger_id=%s ORDER BY created_at,id{lock}",
                (ledger_id,),
            )
            return tuple(
                Repayment(**{**row, "status": RepaymentStatus(row["status"])}) for row in cursor
            )

    def insert(self, repayment: Repayment):
        self.connection.execute(
            "INSERT INTO repayments "
            "(id,ledger_id,payer_id,payee_id,amount_cents,created_at,status,row_revision) "
            "VALUES (%(id)s,%(ledger_id)s,%(payer_id)s,%(payee_id)s,"
            "%(amount_cents)s,%(created_at)s,%(status)s,%(row_revision)s)",
            asdict(repayment),
        )

    def save(self, repayment: Repayment, expected_revision: int):
        result = self.connection.execute(
            "UPDATE repayments SET "
            "status=%(status)s,row_revision=%(row_revision)s,handled_at=%(handled_at)s,"
            "handled_by=%(handled_by)s,reason=%(reason)s,"
            "cancellation_kind=%(cancellation_kind)s,trigger_audit_id=%(trigger_audit_id)s "
            "WHERE id=%(id)s AND ledger_id=%(ledger_id)s AND row_revision=%(expected_revision)s",
            {**asdict(repayment), "expected_revision": expected_revision},
        )
        if result.rowcount != 1:
            raise RevisionConflict("还款已变化，请刷新后重试")

    def append_audit(
        self, repayment: Repayment, actor, action: str, before: Repayment | None
    ) -> UUID:
        operation_id = uuid4()
        self.connection.execute(
            "INSERT INTO audit_logs "
            "(id,ledger_id,actor_user_id,actor_membership_id,action,object_repayment_id,"
            "before_json,after_json,created_at,trigger_audit_id) VALUES "
            "(%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp(),%s)",
            (
                operation_id,
                repayment.ledger_id,
                actor.user_id,
                actor.id,
                action,
                repayment.id,
                Jsonb(repayment_snapshot(before)) if before else None,
                Jsonb(repayment_snapshot(repayment)),
                repayment.trigger_audit_id,
            ),
        )
        return operation_id
