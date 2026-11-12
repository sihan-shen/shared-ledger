"""Figures derived exclusively from effective, approved versions; all amounts are cents."""

from dataclasses import dataclass
from uuid import UUID

from app.domain.repayments import Repayment, RepaymentStatus
from app.domain.transactions import TransactionStatus, TransactionType, TransactionVersion


@dataclass(frozen=True, slots=True)
class MemberFigures:
    membership_id: UUID
    paid_expense_cents: int = 0
    expense_share_cents: int = 0
    received_income_cents: int = 0
    income_share_cents: int = 0
    confirmed_paid_cents: int = 0
    confirmed_received_cents: int = 0

    @property
    def balance_cents(self) -> int:
        return (
            self.paid_expense_cents
            - self.expense_share_cents
            + self.income_share_cents
            - self.received_income_cents
            + self.confirmed_paid_cents
            - self.confirmed_received_cents
        )


@dataclass(frozen=True, slots=True)
class LedgerFigures:
    expense_cents: int
    income_cents: int
    month: str
    month_expense_cents: int
    members: tuple[MemberFigures, ...]

    @classmethod
    def calculate(
        cls,
        member_ids: tuple[UUID, ...],
        versions: list[TransactionVersion],
        month: str,
        repayments: tuple[Repayment, ...] = (),
    ):
        amounts = {member_id: [0, 0, 0, 0, 0, 0] for member_id in member_ids}
        expense, income, month_expense = 0, 0, 0
        for version in versions:
            if version.status != TransactionStatus.APPROVED:
                raise ValueError("正式统计只能使用已审核生效版本")
            content = version.content
            amount = content.allocation_plan.amount_cents
            is_expense = content.type == TransactionType.EXPENSE
            if is_expense:
                expense += amount
                if content.occurred_on.strftime("%Y-%m") == month:
                    month_expense += amount
            else:
                income += amount
            amounts[content.cash_actor_membership_id][0 if is_expense else 2] += amount
            for share in content.allocation_plan.shares:
                amounts[share.member_id][1 if is_expense else 3] += share.amount_cents
        for repayment in repayments:
            if repayment.status == RepaymentStatus.CONFIRMED:
                amounts[repayment.payer_id][4] += repayment.amount_cents
                amounts[repayment.payee_id][5] += repayment.amount_cents
        members = tuple(MemberFigures(member_id, *values) for member_id, values in amounts.items())
        if sum(item.balance_cents for item in members) != 0:
            raise ValueError("成员余额合计必须为零")
        return cls(expense, income, month, month_expense, members)
