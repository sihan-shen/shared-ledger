"""SQL mapping for current ledger facts, saved versions and their audit records."""

from uuid import UUID, uuid4

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.domain.allocations import Allocation, AllocationPlan
from app.domain.ledgers import (
    Category,
    Ledger,
    LedgerStatus,
    Membership,
    MembershipRole,
    MembershipStatus,
)
from app.domain.transactions import (
    TransactionContent,
    TransactionStatus,
    TransactionType,
    TransactionVersion,
)


class RevisionConflict(ValueError):
    """The saved version changed since the caller last read it."""


class RequestKeyConflict(RevisionConflict):
    """A request key is already bound to different content."""


def version_record(version: TransactionVersion) -> dict:
    content = version.content
    return {
        "id": version.id,
        "ledger_id": version.ledger_id,
        "entered_by_membership_id": version.entered_by_membership_id,
        "type": content.type.value,
        "amount_cents": content.allocation_plan.amount_cents,
        "occurred_on": content.occurred_on,
        "category_id": content.category_id,
        "cash_actor_membership_id": content.cash_actor_membership_id,
        "note": content.note,
        "status": version.status.value,
        "row_revision": version.row_revision,
        "reviewed_by_membership_id": version.reviewed_by_membership_id,
        "reason": version.reason,
        "voided_from_status": version.voided_from_status.value
        if version.voided_from_status
        else None,
    }


def audit_snapshot(version: TransactionVersion) -> dict:
    record = version_record(version)
    # Explicit JSON values keep serialization inside the storage adapter.
    for key, value in record.items():
        if isinstance(value, UUID):
            record[key] = str(value)
    record["occurred_on"] = version.content.occurred_on.isoformat()
    record["allocations"] = [
        {"membership_id": str(share.member_id), "amount_cents": share.amount_cents}
        for share in version.content.allocation_plan.shares
    ]
    return record


class LedgerRepository:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    def load_locked(self, ledger_id: UUID) -> Ledger:
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute("SELECT * FROM ledgers WHERE id = %s FOR UPDATE", (ledger_id,))
            row = cursor.fetchone()
            if row is None:
                raise PermissionError("账本不存在或不可操作")
            cursor.execute(
                "SELECT * FROM memberships WHERE ledger_id = %s ORDER BY join_seq", (ledger_id,)
            )
            members = cursor.fetchall()
            cursor.execute(
                "SELECT r.membership_id, r.role FROM membership_roles r "
                "JOIN memberships m ON m.id = r.membership_id WHERE m.ledger_id = %s",
                (ledger_id,),
            )
            roles: dict[UUID, set[MembershipRole]] = {}
            for role in cursor.fetchall():
                roles.setdefault(role["membership_id"], set()).add(MembershipRole(role["role"]))
            cursor.execute("SELECT * FROM categories WHERE ledger_id = %s", (ledger_id,))
            categories = cursor.fetchall()
        return Ledger(
            row["id"],
            LedgerStatus(row["status"]),
            tuple(
                Membership(
                    member["id"],
                    ledger_id,
                    member["user_id"],
                    member["join_seq"],
                    MembershipStatus(member["status"]),
                    frozenset(roles.get(member["id"], ())),
                    member["row_revision"],
                )
                for member in members
            ),
            tuple(
                Category(
                    item["id"],
                    ledger_id,
                    TransactionType(item["type"]),
                    item["enabled"],
                    item["name"],
                )
                for item in categories
            ),
            row["name"],
            row["purpose"],
        )


class VersionRepository:
    def __init__(self, connection: Connection) -> None:
        self.connection = connection

    def load_locked(self, ledger_id: UUID, version_id: UUID) -> TransactionVersion:
        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                "SELECT * FROM transaction_versions WHERE id = %s AND ledger_id = %s FOR UPDATE",
                (version_id, ledger_id),
            )
            row = cursor.fetchone()
            if row is None:
                raise PermissionError("收支版本不存在或不属于此账本")
            cursor.execute(
                "SELECT membership_id, amount_cents FROM allocations "
                "WHERE version_id = %s AND ledger_id = %s ORDER BY position",
                (version_id, ledger_id),
            )
            shares = tuple(
                Allocation(item["membership_id"], item["amount_cents"]) for item in cursor
            )
        content = TransactionContent(
            TransactionType(row["type"]),
            row["occurred_on"],
            row["category_id"],
            row["cash_actor_membership_id"],
            AllocationPlan(row["amount_cents"], shares),
            row["note"],
        )
        return TransactionVersion.restore(
            row["id"],
            row["entered_by_membership_id"],
            content,
            ledger_id=ledger_id,
            status=TransactionStatus(row["status"]),
            row_revision=row["row_revision"],
            reviewed_by_membership_id=row["reviewed_by_membership_id"],
            reason=row["reason"],
            voided_from_status=TransactionStatus(row["voided_from_status"])
            if row["voided_from_status"]
            else None,
        )

    def insert(self, version: TransactionVersion) -> None:
        if version.status != TransactionStatus.DRAFT or version.row_revision != 1:
            raise ValueError("只能新建初始草稿")
        self.connection.execute(
            "INSERT INTO transactions (id,ledger_id,created_at) VALUES (%s,%s,clock_timestamp())",
            (version.id, version.ledger_id),
        )
        self.connection.execute(
            "INSERT INTO transaction_versions "
            "(id, ledger_id, entered_by_membership_id, type, amount_cents, occurred_on, "
            "category_id, cash_actor_membership_id, note, status, row_revision, transaction_id) "
            "VALUES "
            "(%(id)s, %(ledger_id)s, %(entered_by_membership_id)s, %(type)s, %(amount_cents)s, "
            "%(occurred_on)s, %(category_id)s, %(cash_actor_membership_id)s, %(note)s, "
            "%(status)s, %(row_revision)s, %(id)s)",
            version_record(version),
        )
        self._write_allocations(version)

    def save(self, version: TransactionVersion, expected_revision: int) -> None:
        record = version_record(version)
        record["expected_revision"] = expected_revision
        result = self.connection.execute(
            "UPDATE transaction_versions SET type=%(type)s, amount_cents=%(amount_cents)s, "
            "occurred_on=%(occurred_on)s, category_id=%(category_id)s, "
            "cash_actor_membership_id=%(cash_actor_membership_id)s, note=%(note)s, "
            "status=%(status)s, row_revision=%(row_revision)s, "
            "reviewed_by_membership_id=%(reviewed_by_membership_id)s, reason=%(reason)s, "
            "voided_from_status=%(voided_from_status)s "
            "WHERE id=%(id)s AND ledger_id=%(ledger_id)s AND row_revision=%(expected_revision)s",
            record,
        )
        if result.rowcount != 1:
            raise RevisionConflict("版本已变化，请刷新后重试")
        self.connection.execute("DELETE FROM allocations WHERE version_id = %s", (version.id,))
        self._write_allocations(version)

    def _write_allocations(self, version: TransactionVersion) -> None:
        with self.connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO allocations "
                "(version_id, ledger_id, membership_id, amount_cents, position) "
                "VALUES (%s, %s, %s, %s, %s)",
                [
                    (version.id, version.ledger_id, share.member_id, share.amount_cents, position)
                    for position, share in enumerate(version.content.allocation_plan.shares)
                ],
            )

    def append_audit(
        self,
        version: TransactionVersion,
        user_id: UUID,
        membership_id: UUID,
        action: str,
        before: dict | None,
    ) -> UUID:
        operation_id = uuid4()
        self.connection.execute(
            "INSERT INTO audit_logs (id, ledger_id, actor_user_id, actor_membership_id, action, "
            "object_version_id, before_json, after_json, created_at) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,clock_timestamp())",
            (
                operation_id,
                version.ledger_id,
                user_id,
                membership_id,
                action,
                version.id,
                Jsonb(before) if before is not None else None,
                Jsonb(audit_snapshot(version)),
            ),
        )
        return operation_id
