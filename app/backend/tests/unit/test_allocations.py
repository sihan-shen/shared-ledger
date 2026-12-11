"""Unit tests for Allocation and AllocationPlan (boundary and branch coverage)."""

from uuid import uuid4

import pytest

from app.domain.allocations import Allocation, AllocationPlan
from app.domain.limits import MAX_TRANSACTION_CENTS


def test_allocation_valid_zero_and_positive():
    mid = uuid4()
    assert Allocation(mid, 0).amount_cents == 0
    assert Allocation(mid, 12345).amount_cents == 12345


def test_allocation_negative_rejected():
    with pytest.raises(ValueError, match="非负整数分"):
        Allocation(uuid4(), -1)


def test_allocation_plan_bounds():
    m1 = uuid4()
    plan_min = AllocationPlan(1, (Allocation(m1, 1),))
    assert plan_min.amount_cents == 1
    plan_max = AllocationPlan(MAX_TRANSACTION_CENTS, (Allocation(m1, MAX_TRANSACTION_CENTS),))
    assert plan_max.amount_cents == MAX_TRANSACTION_CENTS

    with pytest.raises(ValueError, match="1至9,999,999"):
        AllocationPlan(0, (Allocation(m1, 0),))
    with pytest.raises(ValueError, match="1至9,999,999"):
        AllocationPlan(MAX_TRANSACTION_CENTS + 1, (Allocation(m1, MAX_TRANSACTION_CENTS + 1),))


def test_allocation_plan_empty_duplicate_and_sum_mismatch():
    m1, m2 = uuid4(), uuid4()
    with pytest.raises(ValueError, match="至少一项有效分配"):
        AllocationPlan(100, ())
    with pytest.raises(ValueError, match="重复参与分配"):
        AllocationPlan(100, (Allocation(m1, 50), Allocation(m1, 50)))
    with pytest.raises(ValueError, match="必须等于收支金额"):
        AllocationPlan(100, (Allocation(m1, 40), Allocation(m2, 50)))


def test_allocation_plan_equally_exact_and_remainder_by_join_seq():
    m1, m2, m3 = uuid4(), uuid4(), uuid4()
    # Deliberately pass unsorted mapping to verify join_seq ordering determines remainder cents.
    plan = AllocationPlan.equally(1000, {m3: 3, m1: 1, m2: 2})
    amounts = {share.member_id: share.amount_cents for share in plan.shares}
    assert amounts == {m1: 334, m2: 333, m3: 333}
    assert sum(amounts.values()) == 1000

    even = AllocationPlan.equally(900, {m1: 1, m2: 2, m3: 3})
    assert [s.amount_cents for s in even.shares] == [300, 300, 300]


def test_allocation_plan_equally_invalid_inputs():
    m1, m2 = uuid4(), uuid4()
    with pytest.raises(ValueError, match="至少选择一位"):
        AllocationPlan.equally(100, {})
    with pytest.raises(ValueError, match="正整数"):
        AllocationPlan.equally(100, {m1: 0, m2: 2})
    with pytest.raises(ValueError, match="不能重复"):
        AllocationPlan.equally(100, {m1: 1, m2: 1})
