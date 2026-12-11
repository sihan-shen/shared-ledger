"""Unit tests for LedgerFigures, Repayment lifecycle, and Settlement quotas."""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from app.domain.accounting import LedgerFigures
from app.domain.allocations import Allocation, AllocationPlan
from app.domain.repayments import Repayment, RepaymentStatus, Settlement, SettlementConflict
from app.domain.transactions import (
    TransactionContent,
    TransactionStatus,
    TransactionType,
    TransactionVersion,
)


def _approved_version(
    ledger_id,
    creator,
    cash_actor,
    shares,
    *,
    tx_type=TransactionType.EXPENSE,
    occurred=date(2026, 12, 1),
):
    total = sum(amount for _, amount in shares)
    plan = AllocationPlan(total, tuple(Allocation(mid, amount) for mid, amount in shares))
    content = TransactionContent(tx_type, occurred, uuid4(), cash_actor, plan, "note")
    return TransactionVersion(
        uuid4(),
        creator,
        content,
        ledger_id=ledger_id,
        status=TransactionStatus.APPROVED,
        reviewed_by_membership_id=uuid4(),
    )


def test_ledger_figures_expense_income_month_and_repayment():
    ledger_id = uuid4()
    m1, m2, m3 = uuid4(), uuid4(), uuid4()
    reviewer_creator = m3

    v1 = _approved_version(
        ledger_id,
        reviewer_creator,
        m1,
        [(m1, 4000), (m2, 4000), (m3, 4000)],
        tx_type=TransactionType.EXPENSE,
        occurred=date(2026, 12, 5),
    )
    v2 = _approved_version(
        ledger_id,
        reviewer_creator,
        m2,
        [(m1, 3000), (m2, 3000)],
        tx_type=TransactionType.EXPENSE,
        occurred=date(2026, 11, 20),
    )
    v3 = _approved_version(
        ledger_id,
        reviewer_creator,
        m1,
        [(m1, 1000), (m2, 1000)],
        tx_type=TransactionType.INCOME,
        occurred=date(2026, 12, 6),
    )
    now = datetime(2026, 12, 10, tzinfo=UTC)
    repay_confirmed = Repayment(
        uuid4(),
        ledger_id,
        m3,
        m1,
        1500,
        now,
        status=RepaymentStatus.CONFIRMED,
        row_revision=2,
        handled_at=now + timedelta(minutes=5),
        handled_by=m1,
    )
    repay_pending = Repayment(uuid4(), ledger_id, m2, m1, 500, now)

    figures = LedgerFigures.calculate(
        (m1, m2, m3), [v1, v2, v3], "2026-12", (repay_confirmed, repay_pending)
    )
    assert figures.expense_cents == 18000
    assert figures.income_cents == 2000
    assert figures.month_expense_cents == 12000
    balances = {item.membership_id: item.balance_cents for item in figures.members}
    # m1: +12000 - 4000 - 3000 + 1000 - 2000 - 1500 = +2500
    # m2: +6000 - 4000 - 3000 + 1000 = 0
    # m3: -4000 + 1500 = -2500
    assert balances == {m1: 2500, m2: 0, m3: -2500}
    assert sum(balances.values()) == 0


def test_ledger_figures_rejects_unapproved_version():
    ledger_id = uuid4()
    m1, m2 = uuid4(), uuid4()
    content = TransactionContent(
        TransactionType.EXPENSE,
        date(2026, 12, 1),
        uuid4(),
        m1,
        AllocationPlan(100, (Allocation(m1, 50), Allocation(m2, 50))),
    )
    draft = TransactionVersion(uuid4(), m1, content, ledger_id=ledger_id)
    with pytest.raises(ValueError, match="已审核生效版本"):
        LedgerFigures.calculate((m1, m2), [draft], "2026-12")


def test_repayment_lifecycle_and_validation():
    ledger_id, payer, payee, outsider = uuid4(), uuid4(), uuid4(), uuid4()
    now = datetime(2026, 12, 1, tzinfo=UTC)

    with pytest.raises(ValueError, match="不能向自己"):
        Repayment(uuid4(), ledger_id, payer, payer, 100, now)
    with pytest.raises(ValueError, match="正整数分"):
        Repayment(uuid4(), ledger_id, payer, payee, 0, now)
    with pytest.raises(ValueError, match="修订号"):
        Repayment(uuid4(), ledger_id, payer, payee, 100, now, row_revision=0)

    r = Repayment(uuid4(), ledger_id, payer, payee, 500, now)
    with pytest.raises(PermissionError, match="当事人"):
        r.handle(outsider, "CONFIRM", now)
    with pytest.raises(PermissionError, match="当事人"):
        r.handle(payer, "CONFIRM", now)
    with pytest.raises(ValueError, match="未知还款操作"):
        r.handle(payee, "DELETE", now)

    confirmed = r.handle(payee, "CONFIRM", now + timedelta(minutes=1))
    assert confirmed.status == RepaymentStatus.CONFIRMED
    assert confirmed.row_revision == 2
    with pytest.raises(SettlementConflict, match="已处理"):
        confirmed.handle(payer, "CANCEL", now + timedelta(minutes=2))

    rejected = r.handle(payee, "REJECT", now + timedelta(minutes=1), reason="金额不对")
    assert rejected.status == RepaymentStatus.REJECTED
    assert rejected.reason == "金额不对"

    cancelled = r.handle(payer, "CANCEL", now + timedelta(minutes=1))
    assert cancelled.status == RepaymentStatus.CANCELLED
    assert cancelled.cancellation_kind == "MANUAL"


def test_settlement_quotas_reconciliation_and_suggestions():
    ledger_id = uuid4()
    a, b, c = uuid4(), uuid4(), uuid4()
    now = datetime(2026, 12, 1, tzinfo=UTC)
    p1 = Repayment(uuid4(), ledger_id, b, a, 2000, now)
    p2 = Repayment(uuid4(), ledger_id, c, a, 1000, now)
    s = Settlement({a: 5000, b: -3000, c: -2000}, (p1, p2))

    assert s.quotas(a) == (0, 2000)
    assert s.quotas(b) == (1000, 0)
    assert s.quotas(c) == (1000, 0)

    s.require_payment(b, a, 1000)
    s.require_payment(b, a, 2500, exclude=p1.id)
    with pytest.raises(SettlementConflict, match="剩余额度"):
        s.require_payment(b, a, 1500)
    with pytest.raises(PermissionError, match="属于本账本"):
        s.require_payment(b, uuid4(), 100)

    # Suggestions settle remaining 1000 from b->a and 1000 from c->a
    assert s.suggestions() == ((b, a, 1000), (c, a, 1000))

    # When a's receivable drops below pending incoming (3000 > 1500), invalid_pending detects it
    changed = Settlement({a: 1500, b: -500, c: -1000}, (p1, p2))
    invalid = changed.invalid_pending()
    assert len(invalid) == 2
    auto_cancelled = invalid[0][0].auto_cancel(a, now + timedelta(hours=1), uuid4(), invalid[0][1])
    assert auto_cancelled.status == RepaymentStatus.CANCELLED
    assert auto_cancelled.cancellation_kind == "BALANCE_CHANGE"
