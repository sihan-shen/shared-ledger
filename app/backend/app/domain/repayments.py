"""Offline repayments and quota decisions, independent of HTTP and storage."""

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from app.domain.limits import MAX_REASON_CHARS


class SettlementConflict(ValueError):
    """Current balances or repayment state no longer permit the requested action."""


class RepaymentStatus(StrEnum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"


@dataclass(frozen=True, slots=True)
class Repayment:
    id: UUID
    ledger_id: UUID
    payer_id: UUID
    payee_id: UUID
    amount_cents: int
    created_at: datetime
    status: RepaymentStatus = RepaymentStatus.PENDING
    row_revision: int = 1
    handled_at: datetime | None = None
    handled_by: UUID | None = None
    reason: str | None = None
    cancellation_kind: str | None = None
    trigger_audit_id: UUID | None = None

    def __post_init__(self):
        self._require_parties()
        self._require_lifecycle()
        self._require_reason()

    def _require_parties(self):
        if self.payer_id == self.payee_id:
            raise ValueError("不能向自己还款")
        if type(self.amount_cents) is not int or self.amount_cents <= 0:
            raise ValueError("还款金额必须为正整数分")
        if type(self.row_revision) is not int or self.row_revision < 1:
            raise ValueError("修订号必须为正整数")

    def _require_lifecycle(self):
        if (
            not isinstance(self.status, RepaymentStatus)
            or not isinstance(self.created_at, datetime)
            or self.created_at.tzinfo is None
        ):
            raise ValueError("还款状态或时间无效")
        pending = self.status == RepaymentStatus.PENDING
        if pending != (self.handled_at is None and self.handled_by is None):
            raise ValueError("还款处理信息与状态不一致")
        if not pending and (self.handled_at is None or self.handled_by is None):
            raise ValueError("缺少还款处理信息")
        if not pending and (
            not isinstance(self.handled_by, UUID)
            or self.handled_at.tzinfo is None
            or self.handled_at < self.created_at
        ):
            raise ValueError("还款处理人或处理时间无效")
        if (
            self.status in (RepaymentStatus.CONFIRMED, RepaymentStatus.REJECTED)
            and self.handled_by != self.payee_id
        ):
            raise ValueError("确认或拒绝须由收款人本人办理")
        if self.cancellation_kind == "MANUAL" and self.handled_by != self.payer_id:
            raise ValueError("手动撤销须由付款人本人办理")
        cancelled = self.status == RepaymentStatus.CANCELLED
        if self.cancellation_kind not in (None, "MANUAL", "BALANCE_CHANGE") or cancelled != (
            self.cancellation_kind is not None
        ):
            raise ValueError("撤销类型与状态不一致")
        if (self.trigger_audit_id is not None) != (self.cancellation_kind == "BALANCE_CHANGE"):
            raise ValueError("自动撤销必须关联余额变更操作")

    def _require_reason(self):
        if self.status in (RepaymentStatus.REJECTED, RepaymentStatus.CANCELLED):
            if (
                not isinstance(self.reason, str)
                or not self.reason.strip()
                or len(self.reason) > MAX_REASON_CHARS
            ):
                raise ValueError("拒绝或撤销原因须为1至200字")
        elif self.reason is not None:
            raise ValueError("此状态不能携带拒绝或撤销原因")

    def authorize(self, actor_id: UUID, action: str):
        required = self.payee_id if action in ("CONFIRM", "REJECT") else self.payer_id
        if actor_id != required:
            raise PermissionError("此操作须由还款当事人本人办理")

    def handle(self, actor_id: UUID, action: str, now: datetime, reason: str | None = None):
        if action not in ("CONFIRM", "REJECT", "CANCEL"):
            raise ValueError("未知还款操作")
        self.authorize(actor_id, action)
        self.require_pending()
        return replace(
            self,
            status={
                "CONFIRM": RepaymentStatus.CONFIRMED,
                "REJECT": RepaymentStatus.REJECTED,
                "CANCEL": RepaymentStatus.CANCELLED,
            }[action],
            row_revision=self.row_revision + 1,
            handled_at=now,
            handled_by=actor_id,
            reason=reason.strip()
            if action == "REJECT" and reason
            else "付款人撤销"
            if action == "CANCEL"
            else None,
            cancellation_kind="MANUAL" if action == "CANCEL" else None,
        )

    def require_pending(self):
        if self.status != RepaymentStatus.PENDING:
            raise SettlementConflict("还款已处理，请刷新后查看")

    def auto_cancel(self, actor_id: UUID, now: datetime, trigger: UUID, reason: str):
        self.require_pending()
        return replace(
            self,
            status=RepaymentStatus.CANCELLED,
            row_revision=self.row_revision + 1,
            handled_at=now,
            handled_by=actor_id,
            reason=reason,
            cancellation_kind="BALANCE_CHANGE",
            trigger_audit_id=trigger,
        )


class Settlement:
    """One fixed snapshot: all invalid directions are selected before anything is released."""

    def __init__(self, balances: dict[UUID, int], repayments: tuple[Repayment, ...]):
        self.balances = dict(balances)
        self.pending = tuple(r for r in repayments if r.status == RepaymentStatus.PENDING)
        self.outgoing = dict.fromkeys(balances, 0)
        self.incoming = dict.fromkeys(balances, 0)
        for r in self.pending:
            self.outgoing[r.payer_id] += r.amount_cents
            self.incoming[r.payee_id] += r.amount_cents

    def quotas(self, member_id: UUID) -> tuple[int, int]:
        net = self.balances[member_id]
        return (max(0, -net - self.outgoing[member_id]), max(0, net - self.incoming[member_id]))

    def require_payment(
        self, payer: UUID, payee: UUID, amount: int, *, exclude: UUID | None = None
    ):
        if payer == payee or type(amount) is not int or amount <= 0:
            raise ValueError("还款双方须不同且金额为正整数分")
        if payer not in self.balances or payee not in self.balances:
            raise PermissionError("还款双方须属于本账本")
        # Add back this record only; all other reservations remain in force.
        own = next(
            (
                r.amount_cents
                for r in self.pending
                if r.id == exclude and r.payer_id == payer and r.payee_id == payee
            ),
            0,
        )
        available_pay = max(0, -self.balances[payer]) - self.outgoing[payer] + own
        available_receive = max(0, self.balances[payee]) - self.incoming[payee] + own
        if amount > available_pay or amount > available_receive:
            raise SettlementConflict("还款超过双方当前剩余额度，请刷新后重试")

    def invalid_pending(self) -> tuple[tuple[Repayment, str], ...]:
        bad_out = {m for m, total in self.outgoing.items() if total > max(0, -self.balances[m])}
        bad_in = {m for m, total in self.incoming.items() if total > max(0, self.balances[m])}
        return tuple(
            (
                r,
                "余额变更："
                + "；".join(
                    text
                    for invalid, text in (
                        (r.payer_id in bad_out, "付款方向失效或待付总额超限"),
                        (r.payee_id in bad_in, "收款方向失效或待收总额超限"),
                    )
                    if invalid
                ),
            )
            for r in self.pending
            if r.payer_id in bad_out or r.payee_id in bad_in
        )

    def suggestions(self) -> tuple[tuple[UUID, UUID, int], ...]:
        debtors = [[m, self.quotas(m)[0]] for m in self.balances if self.quotas(m)[0]]
        creditors = [[m, self.quotas(m)[1]] for m in self.balances if self.quotas(m)[1]]
        result = []
        i = j = 0
        while i < len(debtors) and j < len(creditors):
            amount = min(debtors[i][1], creditors[j][1])
            result.append((debtors[i][0], creditors[j][0], amount))
            debtors[i][1] -= amount
            creditors[j][1] -= amount
            i += debtors[i][1] == 0
            j += creditors[j][1] == 0
        return tuple(result)
