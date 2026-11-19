"""Local transaction-version behavior; ledger authorization is a separate boundary."""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from uuid import UUID
from zoneinfo import ZoneInfo

from app.domain.allocations import AllocationPlan
from app.domain.limits import MAX_NOTE_CHARS, required_reason


class TransactionType(StrEnum):
    EXPENSE = "EXPENSE"
    INCOME = "INCOME"


class TransactionStatus(StrEnum):
    DRAFT = "DRAFT"
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    WITHDRAWN = "WITHDRAWN"
    VOID = "VOID"
    SUPERSEDED = "SUPERSEDED"


def require_recordable_date(occurred_on: date) -> None:
    if occurred_on > datetime.now(ZoneInfo("Asia/Shanghai")).date():
        raise ValueError("发生日期不能晚于北京时间今天")


@dataclass(frozen=True, slots=True)
class TransactionContent:
    """Immutable content shared by expense and income version behavior."""

    type: TransactionType
    occurred_on: date
    category_id: UUID
    cash_actor_membership_id: UUID
    allocation_plan: AllocationPlan
    note: str = ""

    def __post_init__(self) -> None:
        if self.type not in (TransactionType.EXPENSE, TransactionType.INCOME):
            raise ValueError("收支类型必须为支出或收入")
        if len(self.note) > MAX_NOTE_CHARS:
            raise ValueError("说明最多200字，可留空")


def content_relations(content: TransactionContent) -> frozenset[tuple[UUID, str]]:
    return frozenset(
        {(content.cash_actor_membership_id, "CASH")}
        | {(share.member_id, "SHARE") for share in content.allocation_plan.shares}
    )


@dataclass(slots=True)
class TransactionVersion:
    """Encapsulate draft editing and first review, without storage or HTTP dependencies."""

    id: UUID
    entered_by_membership_id: UUID
    content: TransactionContent
    ledger_id: UUID
    status: TransactionStatus = TransactionStatus.DRAFT
    row_revision: int = 1
    reviewed_by_membership_id: UUID | None = None
    reason: str | None = None
    voided_from_status: TransactionStatus | None = None

    def __post_init__(self) -> None:
        if self.status not in TransactionStatus:
            raise ValueError("收支状态无效")
        if self.row_revision < 1:
            raise ValueError("修订号必须是正整数")
        if self.status == TransactionStatus.VOID:
            if self.voided_from_status not in (
                TransactionStatus.APPROVED,
                TransactionStatus.DRAFT,
                TransactionStatus.REJECTED,
                TransactionStatus.WITHDRAWN,
            ):
                raise ValueError("作废必须保留合法的原状态")
        elif self.voided_from_status is not None:
            raise ValueError("只有作废记录可以携带作废前状态")
        if (self.voided_from_status or self.status) in (
            TransactionStatus.APPROVED,
            TransactionStatus.SUPERSEDED,
            TransactionStatus.REJECTED,
        ):
            self._require_reviewer(self.reviewed_by_membership_id)
        elif self.reviewed_by_membership_id is not None:
            raise ValueError("未审核状态不能有审核人")
        if self.status in (
            TransactionStatus.REJECTED,
            TransactionStatus.WITHDRAWN,
            TransactionStatus.VOID,
        ):
            self.reason = required_reason(self.reason)
        elif self.reason is not None:
            raise ValueError("当前状态不能有驳回或撤回原因")

    def edit(self, actor_id: UUID, content: TransactionContent) -> None:
        self._require_owner(actor_id)
        self._require_editable()
        if content.type != self.content.type:
            raise ValueError("不能将已有支出改为收入或将收入改为支出")
        self.content = content
        self.row_revision += 1

    def submit(self, actor_id: UUID) -> None:
        self._require_owner(actor_id)
        self._require_editable()
        self._transition(TransactionStatus.PENDING)

    def withdraw(self, actor_id: UUID, reason: str) -> None:
        self._require_owner(actor_id)
        self._require_pending()
        self._transition(TransactionStatus.WITHDRAWN, reason=required_reason(reason))

    def approve(self, reviewer_id: UUID) -> None:
        self._require_reviewer(reviewer_id)
        self._require_pending()
        self._transition(TransactionStatus.APPROVED, reviewer_id=reviewer_id)

    def reject(self, reviewer_id: UUID, reason: str) -> None:
        self._require_reviewer(reviewer_id)
        self._require_pending()
        self._transition(
            TransactionStatus.REJECTED,
            reviewer_id=reviewer_id,
            reason=required_reason(reason),
        )

    def void(self, actor_id: UUID, reason: str, *, is_admin: bool = False) -> None:
        """The caller supplies current admin authority; clients cannot supply this flag."""
        if not is_admin:
            self._require_owner(actor_id)
        self._require_editable()
        clean_reason = required_reason(reason)
        self.voided_from_status = self.status
        self._transition(
            TransactionStatus.VOID,
            reviewer_id=self.reviewed_by_membership_id,
            reason=clean_reason,
        )

    def approve_void(self, reason: str) -> None:
        """Called only after independently approving a void change request."""
        if self.status != TransactionStatus.APPROVED:
            raise ValueError("只有生效已审核版本可以通过作废申请")
        clean_reason = required_reason(reason)
        self.voided_from_status = TransactionStatus.APPROVED
        self._transition(
            TransactionStatus.VOID,
            reviewer_id=self.reviewed_by_membership_id,
            reason=clean_reason,
        )

    def supersede(self) -> None:
        """The storage adapter replaces the effective pointer in the same transaction."""
        if self.status != TransactionStatus.APPROVED:
            raise ValueError("只有当前已审核版本可以被更正替代")
        self._transition(TransactionStatus.SUPERSEDED, reviewer_id=self.reviewed_by_membership_id)

    @classmethod
    def approved_correction(
        cls,
        id: UUID,
        applicant_id: UUID,
        content: TransactionContent,
        *,
        ledger_id: UUID,
        reviewer_id: UUID,
    ) -> "TransactionVersion":
        return cls(
            id,
            applicant_id,
            content,
            ledger_id=ledger_id,
            status=TransactionStatus.APPROVED,
            reviewed_by_membership_id=reviewer_id,
        )

    def _require_owner(self, actor_id: UUID) -> None:
        if actor_id != self.entered_by_membership_id:
            raise PermissionError("只有版本录入人可以执行此操作")

    def _require_reviewer(self, reviewer_id: UUID | None) -> None:
        if reviewer_id is None:
            raise ValueError("审核人必须使用成员身份ID")
        if reviewer_id == self.entered_by_membership_id:
            raise PermissionError("不能审核自己录入的版本")

    def _require_editable(self) -> None:
        if self.status not in (
            TransactionStatus.DRAFT,
            TransactionStatus.REJECTED,
            TransactionStatus.WITHDRAWN,
        ):
            raise ValueError("只有草稿、已驳回或已撤回版本可以编辑或提交")

    def _require_pending(self) -> None:
        if self.status != TransactionStatus.PENDING:
            raise ValueError("只能处理待审核版本")

    def _transition(
        self,
        status: TransactionStatus,
        *,
        reviewer_id: UUID | None = None,
        reason: str | None = None,
    ) -> None:
        self.status = status
        self.reviewed_by_membership_id = reviewer_id
        self.reason = reason
        self.row_revision += 1
