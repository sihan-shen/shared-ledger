"""Unit tests for User, AuthService, Ledger, Invitation, TransactionVersion, and ChangeRequest."""

from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest

from app.application.auth import AuthenticationError, AuthService
from app.domain.accounts import User
from app.domain.allocations import Allocation, AllocationPlan
from app.domain.changes import (
    ChangeConflict,
    ChangeKind,
    ChangeRequest,
    ChangeStatus,
    RefundDetails,
)
from app.domain.invitations import Invitation, InvitationUnavailable
from app.domain.ledgers import Ledger, MembershipRole
from app.domain.transactions import (
    TransactionContent,
    TransactionStatus,
    TransactionType,
    TransactionVersion,
)


def test_user_lockout_and_password_change():
    auth = AuthService()
    encoded = auth.passwords.encode("InitPass123!")
    assert auth.passwords.verify("InitPass123!", encoded)
    assert not auth.passwords.verify("WrongPass123!", encoded)
    assert not auth.passwords.verify("InitPass123!", "bad-format")

    user = User(uuid4(), "alice", "Alice", encoded)
    t0 = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    for _ in range(4):
        user, ok = auth.login(user, "wrong", t0)
        assert not ok and user.locked_until is None
    user, ok = auth.login(user, "wrong", t0)
    assert not ok and user.failed_attempts == 5
    assert user.locked_until == t0 + timedelta(minutes=15)

    # Even with right password while locked, login stays denied and does not extend lock.
    same_user, ok = auth.login(user, "InitPass123!", t0 + timedelta(minutes=5))
    assert not ok and same_user.locked_until == user.locked_until

    # After 15 minutes, correct password succeeds and resets counters.
    user, ok = auth.login(user, "InitPass123!", t0 + timedelta(minutes=16))
    assert ok and user.failed_attempts == 0 and user.locked_until is None

    with pytest.raises(AuthenticationError):
        auth.change_password(user, "wrong-current", "NewPass123!")
    with pytest.raises(ValueError, match="不能与当前密码相同"):
        auth.change_password(user, "InitPass123!", "InitPass123!")
    changed = auth.change_password(user, "InitPass123!", "NewPass123!")
    assert not changed.must_change_password and changed.credential_revision == 2


def test_ledger_roles_and_invitation_lifecycle():
    admin_uid = uuid4()
    member_uid = uuid4()
    ledger = Ledger.create(admin_uid, "合租账本", "日常开销")
    admin_member = ledger.memberships[0]
    assert ledger.currency == "CNY"
    assert MembershipRole.ADMIN in admin_member.roles
    assert MembershipRole.REVIEWER not in admin_member.roles

    joined = ledger.join(member_uid)
    ledger = Ledger(
        ledger.id,
        ledger.status,
        ledger.memberships + (joined,),
        ledger.categories,
        ledger.name,
        ledger.purpose,
    )
    with pytest.raises(ValueError, match="最后一位管理员"):
        ledger.change_roles(admin_uid, admin_member.id, frozenset({MembershipRole.MEMBER}))

    updated_joined = ledger.change_roles(admin_uid, joined.id, frozenset({MembershipRole.REVIEWER}))
    assert MembershipRole.REVIEWER in updated_joined.roles

    now = datetime(2026, 12, 1, tzinfo=UTC)
    inv = Invitation(uuid4(), ledger.id, admin_member.id, now, now + timedelta(days=7))
    with pytest.raises(InvitationUnavailable, match="已过期"):
        inv.require_available(ledger, now + timedelta(days=8))
    used = inv.consume(uuid4(), ledger, now + timedelta(days=1))
    with pytest.raises(InvitationUnavailable, match="已使用"):
        used.revoke(now + timedelta(days=2))


def test_transaction_version_and_change_request_lifecycle():
    creator_uid, reviewer_uid = uuid4(), uuid4()
    ledger = Ledger.create(creator_uid, "旅行账本")
    creator = ledger.memberships[0]
    reviewer = ledger.join(reviewer_uid)
    reviewer = Ledger(
        ledger.id,
        ledger.status,
        ledger.memberships + (reviewer,),
        ledger.categories,
        ledger.name,
        ledger.purpose,
    ).change_roles(creator_uid, reviewer.id, frozenset({MembershipRole.REVIEWER}))
    cat_id = next(c.id for c in ledger.categories if c.type == TransactionType.EXPENSE)

    content = TransactionContent(
        TransactionType.EXPENSE,
        date(2026, 12, 1),
        cat_id,
        creator.id,
        AllocationPlan(12000, (Allocation(creator.id, 6000), Allocation(reviewer.id, 6000))),
        "车票",
    )
    tx = TransactionVersion(uuid4(), creator.id, content, ledger_id=ledger.id)
    tx.submit(creator.id)
    with pytest.raises(PermissionError, match="不能审核自己"):
        tx.approve(creator.id)
    tx.withdraw(creator.id, "填错了")
    tx.submit(creator.id)
    tx.approve(reviewer.id)
    assert tx.status == TransactionStatus.APPROVED

    proposed = TransactionContent(
        TransactionType.EXPENSE,
        date(2026, 12, 1),
        cat_id,
        creator.id,
        AllocationPlan(10000, (Allocation(creator.id, 5000), Allocation(reviewer.id, 5000))),
        "改价",
    )
    refund = RefundDetails(2000, creator.id, "协商退20元")
    refund.validate_adjustment(content, ChangeKind.CORRECTION, proposed)

    now = datetime(2026, 12, 2, tzinfo=UTC)
    req = ChangeRequest(
        uuid4(),
        ledger.id,
        tx.id,
        tx.id,
        creator.id,
        proposed,
        "退款调整",
        now,
        1,
        refund_metadata=refund,
    )
    with pytest.raises(PermissionError, match="不能审核自己的申请"):
        req.decide(creator.id, "APPROVE", now)
    approved_req = req.decide(reviewer.id, "APPROVE", now, result_version_id=uuid4())
    assert approved_req.status == ChangeStatus.APPROVED
    with pytest.raises(ChangeConflict):
        approved_req.require_pending()
