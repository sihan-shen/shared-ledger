"""SQL mapping for current ledger facts, saved versions and their audit records."""

from datetime import date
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
from app.domain.limits import MIN_CORRECTION_VERSION
from app.domain.transactions import (
    TransactionContent,
    TransactionState,
    TransactionStatus,
    TransactionType,
    TransactionVersion,
    require_recordable_date,
)


class RevisionConflict(ValueError):
    """The saved version changed since the caller last read it."""


class RequestKeyConflict(RevisionConflict):
    """A request key is already bound to different content."""


def active_ledger_context(connection, auth, token, ledger_id):
    from app.storage.ledgers import LedgerUnavailable

    if auth is None:
        raise RuntimeError("认证未配置")
    principal = auth.session_in(connection, token, lock_user=True)
    try:
        ledger = LedgerRepository(connection).load_locked(ledger_id)
        actor = ledger.member_for_user(principal.user_id)
        if ledger.status.value == "DELETED":
            raise PermissionError
    except PermissionError:
        raise LedgerUnavailable("账本不存在或不可访问") from None
    return ledger, actor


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
            state=TransactionState(
                TransactionStatus(row["status"]),
                row["row_revision"],
                row["reviewed_by_membership_id"],
                row["reason"],
                TransactionStatus(row["voided_from_status"]) if row["voided_from_status"] else None,
            ),
        )

    def insert(self, version: TransactionVersion) -> None:
        if version.status != TransactionStatus.DRAFT or version.row_revision != 1:
            raise ValueError("只能新建初始草稿")
        self.connection.execute(
            "INSERT INTO transactions (id,ledger_id,created_at,created_by_membership_id) "
            "VALUES (%s,%s,clock_timestamp(),%s)",
            (version.id, version.ledger_id, version.entered_by_membership_id),
        )
        self._insert_version(version, version.id, 1)

    def insert_correction(self, version, transaction_id, version_no):
        if version.status != TransactionStatus.APPROVED or version_no < MIN_CORRECTION_VERSION:
            raise ValueError("更正必须生成下一已审核版本")
        self._insert_version(version, transaction_id, version_no)

    def _insert_version(self, version, transaction_id, version_no):
        self.connection.execute(
            "INSERT INTO transaction_versions "
            "(id,ledger_id,entered_by_membership_id,type,amount_cents,occurred_on,"
            "category_id,cash_actor_membership_id,note,status,row_revision,transaction_id,"
            "version_no,created_at,reviewed_by_membership_id) VALUES "
            "(%(id)s,%(ledger_id)s,%(entered_by_membership_id)s,%(type)s,%(amount_cents)s,"
            "%(occurred_on)s,%(category_id)s,%(cash_actor_membership_id)s,%(note)s,%(status)s,"
            "%(row_revision)s,%(transaction_id)s,%(version_no)s,clock_timestamp(),"
            "%(reviewed_by_membership_id)s)",
            {**version_record(version), "transaction_id": transaction_id, "version_no": version_no},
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


def transaction_content(ledger, data, base=None):
    shares = data["shares"]
    ids = [UUID(item["membership_id"]) for item in shares]
    if len(ids) != len(set(ids)):
        raise ValueError("同一承担人不能重复")
    if data["allocation_mode"] == "EQUAL":
        if any(item["amount_cents"] is not None for item in shares):
            raise ValueError("平均分摊不能指定个人金额")
        members = {m.id: m for m in ledger.memberships}
        if any(mid not in members for mid in ids):
            raise PermissionError("成员必须属于本账本")
        if base is None:
            for mid in ids:
                ledger.require_member(mid)
        plan = AllocationPlan.equally(
            data["amount_cents"], {mid: members[mid].join_seq for mid in ids}
        )
    else:
        plan = AllocationPlan(
            data["amount_cents"],
            tuple(
                Allocation(mid, item["amount_cents"]) for mid, item in zip(ids, shares, strict=True)
            ),
        )
    occurred_on = date.fromisoformat(data["occurred_on"])
    require_recordable_date(occurred_on)
    return TransactionContent(
        TransactionType(data.get("type", "EXPENSE")),
        occurred_on,
        UUID(data["category_id"]),
        UUID(data["cash_actor_membership_id"]),
        plan,
        data["note"],
    )


def version_info(connection, ledger, actor, version):
    row = connection.execute(
        "SELECT v.transaction_id,v.version_no,v.created_at,t.current_version_id, "
        "t.created_by_membership_id,t.created_at "
        "FROM transaction_versions v JOIN transactions t ON t.id=v.transaction_id "
        "WHERE v.id=%s",
        (version.id,),
    ).fetchone()
    pending_change = connection.execute(
        "SELECT id,applicant_id FROM change_requests WHERE transaction_id=%s AND status='PENDING'",
        (row[0],),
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
            "WHERE object_version_id=%s AND (action='VOID' OR "
            "(action='APPROVE_CHANGE' AND after_json->'request'->>'kind'='VOID')) "
            "ORDER BY created_at DESC LIMIT 1",
            (version.id,),
        ).fetchone()
    if version.reviewed_by_membership_id is not None:
        reviewed_at = connection.execute(
            "SELECT max(created_at) FROM audit_logs WHERE object_version_id=%s AND action=ANY(%s) "
            "AND (action<>'APPROVE_CHANGE' OR after_json->'request'->>'kind' "
            "IS DISTINCT FROM 'VOID')",
            (
                version.id,
                ["APPROVE", "APPROVE_CHANGE"]
                if (version.voided_from_status or version.status)
                in (TransactionStatus.APPROVED, TransactionStatus.SUPERSEDED)
                else ["REJECT"],
            ),
        ).fetchone()[0]
    can_request_change = (
        writable
        and not pending_change
        and row[3] == version.id
        and (actor.id == row[4] or MembershipRole.ADMIN in actor.roles)
    )
    return {
        **audit_snapshot(version),
        "transaction_id": row[0],
        "version_no": row[1],
        "created_at": row[2],
        "transaction_created_at": row[5],
        "created_by_membership_id": row[4],
        "current_version_id": row[3],
        "pending_change_request_id": pending_change[0]
        if pending_change
        and (
            actor.id in (pending_change[1], row[4])
            or actor.roles & {MembershipRole.ADMIN, MembershipRole.REVIEWER}
        )
        else None,
        "can_request_correction": can_request_change,
        "can_request_void": can_request_change,
        "can_request_refund": can_request_change
        and MembershipRole.ADMIN in actor.roles
        and version.content.type == TransactionType.EXPENSE,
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
