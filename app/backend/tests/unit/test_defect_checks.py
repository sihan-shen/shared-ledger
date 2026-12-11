"""Regression checks for real defects discovered during Lab 4 static/formal analysis and fuzzing."""

from datetime import UTC, date, datetime
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.api.session import PaginationQuery, RevisionInput
from app.api.settlement import RepaymentInput
from app.domain.allocations import Allocation, AllocationPlan
from app.domain.changes import ChangeRequest
from app.domain.ledgers import Ledger
from app.domain.transactions import TransactionContent, TransactionType
from app.storage.repository import transaction_content


def test_specified_allocation_none_amount_raises_value_error_not_type_error():
    ledger = Ledger.create(uuid4(), "合租账本")
    member = ledger.memberships[0]
    cat_id = next(c.id for c in ledger.categories if c.type == TransactionType.EXPENSE)
    payload = {
        "type": "EXPENSE",
        "amount_cents": 1000,
        "occurred_on": "2026-12-01",
        "category_id": str(cat_id),
        "cash_actor_membership_id": str(member.id),
        "note": "",
        "allocation_mode": "SPECIFIED",
        "shares": [{"membership_id": str(member.id), "amount_cents": None}],
    }
    with pytest.raises(ValueError):
        transaction_content(ledger, payload)


def test_change_request_edit_none_proposed_raises_value_error_not_attribute_error():
    ledger_id, tx_id, base_id, applicant = uuid4(), uuid4(), uuid4(), uuid4()
    plan = AllocationPlan(1000, (Allocation(applicant, 1000),))
    content = TransactionContent(
        TransactionType.EXPENSE, date(2026, 12, 1), uuid4(), applicant, plan, ""
    )
    req = ChangeRequest(
        uuid4(),
        ledger_id,
        tx_id,
        base_id,
        applicant,
        content,
        "修正",
        datetime(2026, 12, 1, tzinfo=UTC),
        1,
    )
    with pytest.raises(ValueError):
        req.edit(applicant, None, "新原因", frozenset())


def test_repayment_and_revision_inputs_reject_sql_integer_overflow():
    with pytest.raises(ValidationError):
        RepaymentInput(payee_id=uuid4(), amount_cents=2**63)
    with pytest.raises(ValidationError):
        RevisionInput(expected_revision=2_147_483_648)
    with pytest.raises(ValidationError):
        PaginationQuery(offset=2_147_483_648, limit=50)


def test_allocation_rejects_boolean_as_cents():
    with pytest.raises(ValueError):
        Allocation(uuid4(), True)  # type: ignore[arg-type]
    with pytest.raises(ValueError):
        AllocationPlan.equally(True, {uuid4(): 1})  # type: ignore[arg-type]
