"""Authenticated offline settlement, serialized with every other ledger writer."""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.domain.repayments import Repayment, RepaymentStatus
from app.storage.accounting import AccountingRepository
from app.storage.ledgers import LedgerUnavailable
from app.storage.repayment_repository import RepaymentRepository, repayment_snapshot
from app.storage.repository import LedgerRepository, RequestKeyConflict, RevisionConflict


@dataclass(frozen=True, slots=True)
class RepaymentDraft:
    action: str
    repayment_id: UUID | None = None
    payee_id: UUID | None = None
    amount_cents: int | None = None
    expected_revision: int | None = None
    reason: str | None = None


class PostgresSettlement:
    def __init__(self, dsn, auth):
        self._dsn, self._auth = dsn, auth

    @staticmethod
    def _eligible(connection, ledger):
        closed = {
            row[0]
            for row in connection.execute(
                "SELECT p.membership_id FROM membership_periods p JOIN "
                "memberships m ON m.id=p.membership_id "
                "WHERE m.ledger_id=%s AND p.left_at IS NOT NULL",
                (ledger.id,),
            )
        }
        return {m.id for m in ledger.memberships if m.status.value == "ACTIVE" or m.id in closed}

    def _context(self, connection, token, ledger_id):
        principal = self._auth.session_in(connection, token, lock_user=True)
        try:
            ledger = LedgerRepository(connection).load_locked(ledger_id)
        except PermissionError:
            raise LedgerUnavailable("账本不存在或不可访问") from None
        eligible = self._eligible(connection, ledger)
        actor = next(
            (m for m in ledger.memberships if m.user_id == principal.user_id and m.id in eligible),
            None,
        )
        if actor is None or ledger.status.value == "DELETED":
            raise LedgerUnavailable("账本不存在或不可访问")
        return ledger, actor, eligible

    @staticmethod
    def _visible(actor, repayment):
        return actor.status.value == "ACTIVE" or actor.id in (
            repayment.payer_id,
            repayment.payee_id,
        )

    @staticmethod
    def _find(actor, repayments, repayment_id):
        value = next((r for r in repayments if r.id == repayment_id), None)
        if value is None or not PostgresSettlement._visible(actor, value):
            raise LedgerUnavailable("还款不存在或不可访问")
        return value

    @staticmethod
    def _info(connection, ledger, actor, repayment):
        pending = ledger.status.value == "ACTIVE" and repayment.status == RepaymentStatus.PENDING
        trigger = None
        if repayment.trigger_audit_id:
            row = connection.execute(
                "SELECT action,created_at FROM audit_logs WHERE id=%s AND ledger_id=%s",
                (repayment.trigger_audit_id, ledger.id),
            ).fetchone()
            trigger = {
                "operation_id": repayment.trigger_audit_id,
                "action": row[0],
                "created_at": row[1],
            }
        return {
            **repayment_snapshot(repayment),
            "amount_cents": str(repayment.amount_cents),
            "can_confirm": pending and actor.id == repayment.payee_id,
            "can_reject": pending and actor.id == repayment.payee_id,
            "can_cancel": pending and actor.id == repayment.payer_id,
            "trigger": trigger,
        }

    def summary(self, token, ledger_id):
        with psycopg.connect(self._dsn) as connection:
            ledger, actor, eligible = self._context(connection, token, ledger_id)
            repayments = RepaymentRepository(connection).list_locked(ledger.id)
            snapshot = AccountingRepository(connection).snapshot(ledger, repayments)
            names = dict(
                connection.execute(
                    "SELECT m.id,u.display_name FROM memberships m JOIN "
                    "users u ON u.id=m.user_id WHERE m.ledger_id=%s",
                    (ledger.id,),
                ).fetchall()
            )
            active = actor.status.value == "ACTIVE"
            own_pay, own_receive = snapshot.quotas(actor.id)
            # An exited member receives only their balance and necessary counterparty identities,
            # never other members' current balances or unrelated repayments.
            counterparties = {
                r.payee_id if r.payer_id == actor.id else r.payer_id
                for r in repayments
                if actor.id in (r.payer_id, r.payee_id)
            }
            if own_pay:
                counterparties.update(m for m in eligible if snapshot.quotas(m)[1] > 0)
            if own_receive:
                counterparties.update(m for m in eligible if snapshot.quotas(m)[0] > 0)
            members = []
            for m in ledger.memberships:
                if not active and m.id != actor.id and m.id not in counterparties:
                    continue
                item = {
                    "id": m.id,
                    "display_name": names[m.id],
                    "status": m.status.value,
                    "eligible": m.id in eligible,
                }
                if active or m.id == actor.id:
                    pay, receive = snapshot.quotas(m.id)
                    item.update(
                        balance_cents=str(snapshot.balances[m.id]),
                        pending_outgoing_cents=str(snapshot.outgoing[m.id]),
                        pending_incoming_cents=str(snapshot.incoming[m.id]),
                        available_pay_cents=str(pay),
                        available_receive_cents=str(receive),
                    )
                members.append(item)
            return {
                "ledger_id": ledger.id,
                "name": ledger.name,
                "status": ledger.status.value,
                "membership_id": actor.id,
                "scope": "LEDGER" if active else "OWN_HISTORY",
                "can_register": ledger.status.value == "ACTIVE" and own_pay > 0,
                "members": members,
                "payees": [
                    {"id": m.id, "display_name": names[m.id]}
                    for m in ledger.memberships
                    if m.id in eligible
                    and m.id != actor.id
                    and own_pay > 0
                    and snapshot.quotas(m.id)[1] > 0
                ],
                "suggestions": [
                    {"payer_id": p, "payee_id": q, "amount_cents": str(n)}
                    for p, q, n in snapshot.suggestions()
                    if active and p in eligible and q in eligible
                ],
            }

    def list(self, token, ledger_id, view="all", offset=0, limit=50):
        with psycopg.connect(self._dsn) as connection:
            ledger, actor, _ = self._context(connection, token, ledger_id)
            rows = [
                r
                for r in reversed(RepaymentRepository(connection).list_locked(ledger.id))
                if self._visible(actor, r)
                and (view != "incoming" or r.payee_id == actor.id)
                and (view != "outgoing" or r.payer_id == actor.id)
                and (view != "pending" or r.status == RepaymentStatus.PENDING)
            ]
            return {
                "items": [
                    self._info(connection, ledger, actor, r) for r in rows[offset : offset + limit]
                ],
                "next_offset": offset + limit if len(rows) > offset + limit else None,
            }

    def get(self, token, ledger_id, repayment_id):
        with psycopg.connect(self._dsn) as connection:
            ledger, actor, _ = self._context(connection, token, ledger_id)
            repayment = self._find(
                actor, RepaymentRepository(connection).list_locked(ledger.id), repayment_id
            )
            return self._info(connection, ledger, actor, repayment)

    def execute(
        self,
        token,
        ledger_id,
        key,
        draft: RepaymentDraft,
    ):
        action = draft.action
        repayment_id = draft.repayment_id
        payee_id = draft.payee_id
        amount_cents = draft.amount_cents
        expected_revision = draft.expected_revision
        reason = draft.reason
        if action not in ("CREATE", "CONFIRM", "REJECT", "CANCEL"):
            raise ValueError("未知还款操作")
        reason = reason.strip() if reason is not None else None
        command = {
            "action": action,
            "repayment_id": str(repayment_id) if repayment_id else None,
            "payee_id": str(payee_id) if payee_id else None,
            "amount_cents": amount_cents,
            "expected_revision": expected_revision,
            "reason": reason,
        }
        with psycopg.connect(self._dsn) as connection:
            ledger, actor, eligible = self._context(connection, token, ledger_id)
            ledger.require_open()
            repository = RepaymentRepository(connection)
            repayments = repository.list_locked(ledger.id)
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    "SELECT * FROM repayment_requests WHERE user_id=%s AND ledger_id=%s AND key=%s",
                    (actor.user_id, ledger.id, key),
                )
                previous = cursor.fetchone()
            if previous:
                if previous["command"] != command:
                    raise RequestKeyConflict("此请求键已用于不同内容")
                repayment = self._find(actor, repayments, previous["repayment_id"])
                repayment.authorize(actor.id, action)
                return {
                    **self._info(connection, ledger, actor, repayment),
                    "operation_id": previous["operation_id"],
                }
            snapshot = AccountingRepository(connection).snapshot(ledger, repayments)
            now = datetime.now(UTC)
            before = None
            if action == "CREATE":
                if payee_id not in eligible:
                    raise PermissionError("收款人须为本账本允许结算的成员")
                snapshot.require_payment(actor.id, payee_id, amount_cents)
                repayment = Repayment(uuid4(), ledger.id, actor.id, payee_id, amount_cents, now)
                repository.insert(repayment)
            else:
                before = self._find(actor, repayments, repayment_id)
                before.authorize(actor.id, action)
                if before.row_revision != expected_revision:
                    raise RevisionConflict("还款已变化，请刷新后重试")
                before.require_pending()
                if action == "CONFIRM":
                    if before.payer_id not in eligible or before.payee_id not in eligible:
                        raise PermissionError("还款双方当前不具备结算资格")
                    snapshot.require_payment(
                        before.payer_id, before.payee_id, before.amount_cents, exclude=before.id
                    )
                repayment = before.handle(actor.id, action, now, reason)
                repository.save(repayment, expected_revision)
            operation_id = repository.append_audit(repayment, actor, action + "_REPAYMENT", before)
            if action == "CONFIRM":
                AccountingRepository(connection).reconcile(ledger, actor, operation_id)
            connection.execute(
                "INSERT INTO repayment_requests VALUES (%s,%s,%s,%s,%s,%s)",
                (actor.user_id, ledger.id, key, Jsonb(command), repayment.id, operation_id),
            )
            return {
                **self._info(connection, ledger, actor, repayment),
                "operation_id": operation_id,
            }
