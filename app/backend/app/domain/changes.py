"""A correction attempt owns its proposal and lifecycle; effective versions stay separate."""

from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from app.domain.transactions import TransactionContent


class ChangeStatus(StrEnum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    WITHDRAWN = "WITHDRAWN"


class ChangeConflict(ValueError):
    """The current basis or another pending attempt prevents this operation."""


def required_reason(value):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > 200:
        raise ValueError("原因须为1至200字")
    return value.strip()


def relations(content):
    return frozenset(
        {(content.cash_actor_membership_id, "CASH")}
        | {(share.member_id, "SHARE") for share in content.allocation_plan.shares}
    )


@dataclass(frozen=True, slots=True)
class ChangeRequest:
    id: UUID
    ledger_id: UUID
    transaction_id: UUID
    base_version_id: UUID
    applicant_id: UUID
    proposed: TransactionContent
    reason: str
    created_at: datetime
    attempt_no: int
    status: ChangeStatus = ChangeStatus.PENDING
    row_revision: int = 1
    removed_left_relations: frozenset[tuple[UUID, str]] = frozenset()
    handled_by: UUID | None = None
    handled_at: datetime | None = None
    decision_reason: str | None = None
    result_version_id: UUID | None = None

    def __post_init__(self):
        if any(
            not isinstance(v, UUID)
            for v in (
                self.id,
                self.ledger_id,
                self.transaction_id,
                self.base_version_id,
                self.applicant_id,
            )
        ):
            raise ValueError("申请必须使用有效ID")
        if not isinstance(self.proposed, TransactionContent):
            raise ValueError("更正必须提供完整有效内容")
        required_reason(self.reason)
        if not isinstance(self.status, ChangeStatus) or self.created_at.tzinfo is None:
            raise ValueError("申请状态或时间无效")
        if any(type(n) is not int or n < 1 for n in (self.attempt_no, self.row_revision)):
            raise ValueError("申请次数和修订号必须为正整数")
        if any(
            not isinstance(mid, UUID) or role not in ("CASH", "SHARE")
            for mid, role in self.removed_left_relations
        ):
            raise ValueError("退出关系记录无效")
        pending = self.status == ChangeStatus.PENDING
        if pending:
            if any(
                v is not None
                for v in (
                    self.handled_by,
                    self.handled_at,
                    self.decision_reason,
                    self.result_version_id,
                )
            ):
                raise ValueError("待处理申请不能预填处理结果")
        elif (
            not isinstance(self.handled_by, UUID)
            or self.handled_at is None
            or self.handled_at.tzinfo is None
            or self.handled_at < self.created_at
        ):
            raise ValueError("申请处理信息无效")
        if (self.status == ChangeStatus.APPROVED) != (self.result_version_id is not None):
            raise ValueError("只有通过的申请可以关联新生效版本")
        if self.status in (ChangeStatus.REJECTED, ChangeStatus.WITHDRAWN):
            required_reason(self.decision_reason)
        elif self.decision_reason is not None:
            raise ValueError("此状态不能携带驳回或撤回原因")
        if self.status == ChangeStatus.WITHDRAWN and self.handled_by != self.applicant_id:
            raise ValueError("只有申请人可撤回")
        if (
            self.status in (ChangeStatus.APPROVED, ChangeStatus.REJECTED)
            and self.handled_by == self.applicant_id
        ):
            raise PermissionError("申请人不能处理自己的申请")
        object.__setattr__(self, "removed_left_relations", frozenset(self.removed_left_relations))

    def require_pending(self):
        if self.status != ChangeStatus.PENDING:
            raise ChangeConflict("此申请已终结；如需重提请发起新申请")

    def edit(self, actor_id, proposed, reason, removed_relations):
        if actor_id != self.applicant_id:
            raise PermissionError("只有申请人可编辑")
        self.require_pending()
        if proposed.type != self.proposed.type:
            raise ValueError("不能改变收支类型")
        return replace(
            self,
            proposed=proposed,
            reason=required_reason(reason),
            removed_left_relations=frozenset(removed_relations),
            row_revision=self.row_revision + 1,
        )

    def decide(self, actor_id, action, now, *, reason=None, result_version_id=None):
        self.require_pending()
        if action == "WITHDRAW":
            if actor_id != self.applicant_id:
                raise PermissionError("只有申请人可撤回")
            reason = "申请人撤回"
        elif action in ("APPROVE", "REJECT"):
            if actor_id == self.applicant_id:
                raise PermissionError("不能审核自己的申请")
            if action == "REJECT":
                reason = required_reason(reason)
        else:
            raise ValueError("未知申请操作")
        return replace(
            self,
            status=ChangeStatus(
                {"APPROVE": "APPROVED", "REJECT": "REJECTED", "WITHDRAW": "WITHDRAWN"}[action]
            ),
            handled_by=actor_id,
            handled_at=now,
            decision_reason=reason,
            result_version_id=result_version_id,
            row_revision=self.row_revision + 1,
        )
