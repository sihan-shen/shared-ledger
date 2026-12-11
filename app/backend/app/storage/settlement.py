"""Authenticated offline settlement, serialized on writes, unlocked on reads."""

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID, uuid4

import psycopg

from app.domain.ledgers import LedgerStatus
from app.domain.repayments import Repayment, RepaymentStatus
from app.storage.accounting import AccountingRepository
from app.storage.repayment_repository import RepaymentRepository, repayment_snapshot
from app.storage.repository import (
    LedgerRepository,
    LedgerUnavailable,
    LedgerWrite,
    Page,
    ReceiptStore,
    RevisionConflict,
    SessionAuth,
    read_connection,
)


def _repayment_command(action: str, **fields) -> dict:
    repayment_id = fields.get("repayment_id")
    payee_id = fields.get("payee_id")
    reason = fields.get("reason")
    return {
        "action": action,
        "repayment_id": str(repayment_id) if repayment_id else None,
        "payee_id": str(payee_id) if payee_id else None,
        "amount_cents": fields.get("amount_cents"),
        "expected_revision": fields.get("expected_revision"),
        "reason": reason.strip() if reason is not None else None,
    }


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

    def _context(self, connection, caller: SessionAuth, ledger_id: UUID, *, writable: bool = False):
        principal = self._auth.session_in(
            connection, caller.token, lock_user=writable, csrf_token=caller.csrf_token
        )
        try:
            ledger = LedgerRepository(connection).load(ledger_id, for_update=writable)
        except PermissionError:
            raise LedgerUnavailable("账本不存在或不可访问") from None
        eligible = self._eligible(connection, ledger)
        actor = next(
            (m for m in ledger.memberships if m.user_id == principal.user_id and m.id in eligible),
            None,
        )
        if actor is None or ledger.status == LedgerStatus.DELETED:
            raise LedgerUnavailable("账本不存在或不可访问")
        if writable:
            ledger.require_open()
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
        pending = (
            ledger.status == LedgerStatus.ACTIVE and repayment.status == RepaymentStatus.PENDING
        )
        trigger = None
        if repayment.trigger_audit_id:
            row = connection.execute(
                "SELECT action,created_at FROM audit_logs WHERE id=%s AND ledger_id=%s",
                (repayment.trigger_audit_id, ledger.id),
            ).fetchone()
            if row is not None:
                trigger = {
                    "operation_id": repayment.trigger_audit_id,
                    "action": row[0],
                    "created_at": row[1],
                }
        return {
            **repayment_snapshot(repayment),
            "can_confirm": pending and actor.id == repayment.payee_id,
            "can_reject": pending and actor.id == repayment.payee_id,
            "can_cancel": pending and actor.id == repayment.payer_id,
            "trigger": trigger,
        }

    def summary(self, caller: SessionAuth, ledger_id: UUID):
        with read_connection(self._dsn) as connection:
            ledger, actor, eligible = self._context(connection, caller, ledger_id)
            repayments = RepaymentRepository(connection).list(ledger.id)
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
                        balance_cents=snapshot.balances[m.id],
                        pending_outgoing_cents=snapshot.outgoing[m.id],
                        pending_incoming_cents=snapshot.incoming[m.id],
                        available_pay_cents=pay,
                        available_receive_cents=receive,
                    )
                members.append(item)
            return {
                "ledger_id": ledger.id,
                "name": ledger.name,
                "status": ledger.status.value,
                "membership_id": actor.id,
                "scope": "LEDGER" if active else "OWN_HISTORY",
                "can_register": ledger.status == LedgerStatus.ACTIVE and own_pay > 0,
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
                    {"payer_id": p, "payee_id": q, "amount_cents": n}
                    for p, q, n in snapshot.suggestions()
                    if active and p in eligible and q in eligible
                ],
            }

    def list(self, caller: SessionAuth, ledger_id: UUID, view: str, page: Page):
        with read_connection(self._dsn) as connection:
            ledger, actor, _ = self._context(connection, caller, ledger_id)
            rows = [
                r
                for r in reversed(RepaymentRepository(connection).list(ledger.id))
                if self._visible(actor, r)
                and (view != "incoming" or r.payee_id == actor.id)
                and (view != "outgoing" or r.payer_id == actor.id)
                and (view != "pending" or r.status == RepaymentStatus.PENDING)
            ]
            end = page.offset + page.limit
            return {
                "items": [
                    self._info(connection, ledger, actor, r) for r in rows[page.offset : end]
                ],
                "next_offset": end if len(rows) > end else None,
            }

    def get(self, caller: SessionAuth, ledger_id: UUID, repayment_id: UUID):
        with read_connection(self._dsn) as connection:
            ledger, actor, _ = self._context(connection, caller, ledger_id)
            repayment = self._find(
                actor, RepaymentRepository(connection).list(ledger.id), repayment_id
            )
            return self._info(connection, ledger, actor, repayment)

    def create(self, req: LedgerWrite, payee_id: UUID, amount_cents: int):
        command = _repayment_command("CREATE", payee_id=payee_id, amount_cents=amount_cents)
        with psycopg.connect(self._dsn) as connection:
            ledger, actor, eligible = self._context(
                connection, req.session, req.ledger_id, writable=True
            )
            receipts = ReceiptStore(connection, "repayment_requests", actor.user_id, req)
            repository = RepaymentRepository(connection)
            repayments = repository.list(ledger.id, for_update=True)
            previous = receipts.find(command)
            if previous is not None:
                repayment = self._find(actor, repayments, previous["repayment_id"])
                repayment.authorize(actor.id, "CREATE")
                return {
                    **self._info(connection, ledger, actor, repayment),
                    "operation_id": previous["operation_id"],
                }
            if payee_id not in eligible:
                raise PermissionError("收款人须为本账本允许结算的成员")
            snapshot = AccountingRepository(connection).snapshot(
                ledger, repayments, for_update=True
            )
            snapshot.require_payment(actor.id, payee_id, amount_cents)
            repayment = Repayment(
                uuid4(), ledger.id, actor.id, payee_id, amount_cents, datetime.now(UTC)
            )
            repository.insert(repayment)
            operation_id = repository.append_audit(repayment, actor, "CREATE_REPAYMENT", None)
            receipts.save(command, repayment.id, operation_id)
            return {
                **self._info(connection, ledger, actor, repayment),
                "operation_id": operation_id,
            }

    def confirm(self, req: LedgerWrite, repayment_id: UUID, expected_revision: int):
        command = _repayment_command(
            "CONFIRM", repayment_id=repayment_id, expected_revision=expected_revision
        )

        def check_quota(
            connection,
            ledger,
            eligible: set[UUID],
            repayments: tuple[Repayment, ...],
            before: Repayment,
        ):
            if before.payer_id not in eligible or before.payee_id not in eligible:
                raise PermissionError("还款双方当前不具备结算资格")
            snapshot = AccountingRepository(connection).snapshot(
                ledger, repayments, for_update=True
            )
            snapshot.require_payment(
                before.payer_id, before.payee_id, before.amount_cents, exclude=before.id
            )

        return self._transition(
            req, repayment_id, expected_revision, command, before_check=check_quota
        )

    def reject(self, req: LedgerWrite, repayment_id: UUID, expected_revision: int, reason: str):
        command = _repayment_command(
            "REJECT",
            repayment_id=repayment_id,
            expected_revision=expected_revision,
            reason=reason,
        )
        return self._transition(req, repayment_id, expected_revision, command)

    def cancel(self, req: LedgerWrite, repayment_id: UUID, expected_revision: int):
        command = _repayment_command(
            "CANCEL", repayment_id=repayment_id, expected_revision=expected_revision
        )
        return self._transition(req, repayment_id, expected_revision, command)

    def _transition(
        self,
        req: LedgerWrite,
        repayment_id: UUID,
        expected_revision: int,
        command: dict,
        before_check: Callable[..., None] | None = None,
    ):
        action = command["action"]
        reason = command.get("reason")
        with psycopg.connect(self._dsn) as connection:
            ledger, actor, eligible = self._context(
                connection, req.session, req.ledger_id, writable=True
            )
            receipts = ReceiptStore(connection, "repayment_requests", actor.user_id, req)
            repository = RepaymentRepository(connection)
            repayments = repository.list(ledger.id, for_update=True)
            previous = receipts.find(command)
            if previous is not None:
                repayment = self._find(actor, repayments, previous["repayment_id"])
                repayment.authorize(actor.id, action)
                return {
                    **self._info(connection, ledger, actor, repayment),
                    "operation_id": previous["operation_id"],
                }
            before = self._find(actor, repayments, repayment_id)
            before.authorize(actor.id, action)
            if before.row_revision != expected_revision:
                raise RevisionConflict("还款已变化，请刷新后重试")
            before.require_pending()
            if before_check is not None:
                before_check(connection, ledger, eligible, repayments, before)
            repayment = before.handle(actor.id, action, datetime.now(UTC), reason)
            repository.save(repayment, expected_revision)
            operation_id = repository.append_audit(repayment, actor, action + "_REPAYMENT", before)
            if action == "CONFIRM":
                AccountingRepository(connection).reconcile(ledger, actor, operation_id)
            receipts.save(command, repayment.id, operation_id)
            return {
                **self._info(connection, ledger, actor, repayment),
                "operation_id": operation_id,
            }
