"""Local transaction-version behavior; application authorization is a separate boundary."""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from uuid import UUID
from zoneinfo import ZoneInfo

from app.domain.allocations import AllocationPlan
from app.domain.limits import MAX_NOTE_CHARS, MAX_REASON_CHARS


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
        self.validate()

    def validate(self) -> None:
        if not isinstance(self.type, TransactionType):
            raise ValueError("收支类型必须为支出或收入")
        if type(self.occurred_on) is not date:
            raise ValueError("发生日期必须为有效日期")
        if not isinstance(self.category_id, UUID):
            raise ValueError("分类必须使用分类ID")
        if not isinstance(self.cash_actor_membership_id, UUID):
            raise ValueError("付款或收款人必须使用成员身份ID")
        if not isinstance(self.allocation_plan, AllocationPlan):
            raise ValueError("必须提供有效的分配方案")
        if not isinstance(self.note, str) or len(self.note) > MAX_NOTE_CHARS:
            raise ValueError("说明最多200字，可留空")


@dataclass(frozen=True, slots=True)
class TransactionState:
    status: TransactionStatus
    row_revision: int
    reviewed_by_membership_id: UUID | None = None
    reason: str | None = None
    voided_from_status: TransactionStatus | None = None


class TransactionVersion:
    """Encapsulate draft editing and first review, without storage or HTTP dependencies.

    Application services must verify current ledger/member/category permissions before
    invoking commands. These methods enforce only local ownership, independence and state.
    """

    def __init__(
        self,
        id: UUID,
        entered_by_membership_id: UUID,
        content: TransactionContent,
        *,
        ledger_id: UUID,
    ) -> None:
        if any(not isinstance(value, UUID) for value in (id, ledger_id, entered_by_membership_id)):
            raise ValueError("账本、版本和录入人必须使用有效ID")
        if not isinstance(content, TransactionContent):
            raise ValueError("必须提供有效收支内容")
        self._id = id
        self._ledger_id = ledger_id
        self._entered_by_membership_id = entered_by_membership_id
        self._content = content
        self._status = TransactionStatus.DRAFT
        self._row_revision = 1
        self._reviewed_by_membership_id: UUID | None = None
        self._reason: str | None = None
        self._voided_from_status: TransactionStatus | None = None

    @classmethod
    def restore(
        cls,
        id: UUID,
        entered_by_membership_id: UUID,
        content: TransactionContent,
        *,
        ledger_id: UUID,
        state: TransactionState,
    ) -> "TransactionVersion":
        """Reconstitute validated saved state without replaying business commands."""
        status = state.status
        row_revision = state.row_revision
        reviewed_by_membership_id = state.reviewed_by_membership_id
        reason = state.reason
        voided_from_status = state.voided_from_status
        if not isinstance(status, TransactionStatus):
            raise ValueError("收支状态无效")
        if type(row_revision) is not int or row_revision < 1:
            raise ValueError("修订号必须是正整数")
        version = cls(id, entered_by_membership_id, content, ledger_id=ledger_id)
        if status == TransactionStatus.VOID:
            if not isinstance(voided_from_status, TransactionStatus) or voided_from_status not in (
                TransactionStatus.APPROVED,
                TransactionStatus.DRAFT,
                TransactionStatus.REJECTED,
                TransactionStatus.WITHDRAWN,
            ):
                raise ValueError("作废必须保留合法的原状态")
        elif voided_from_status is not None:
            raise ValueError("只有作废记录可以携带作废前状态")
        if (voided_from_status or status) in (
            TransactionStatus.APPROVED,
            TransactionStatus.SUPERSEDED,
            TransactionStatus.REJECTED,
        ):
            version._require_reviewer(reviewed_by_membership_id)
        elif reviewed_by_membership_id is not None:
            raise ValueError("未审核状态不能有审核人")
        if status in (
            TransactionStatus.REJECTED,
            TransactionStatus.WITHDRAWN,
            TransactionStatus.VOID,
        ):
            reason = version._required_reason(reason)
            if status == TransactionStatus.VOID and len(reason) > MAX_REASON_CHARS:
                raise ValueError("作废原因最多200字")
        elif reason is not None:
            raise ValueError("当前状态不能有驳回或撤回原因")
        version._status = status
        version._row_revision = row_revision
        version._reviewed_by_membership_id = reviewed_by_membership_id
        version._reason = reason
        version._voided_from_status = voided_from_status
        return version

    @property
    def id(self) -> UUID:
        return self._id

    @property
    def ledger_id(self) -> UUID:
        return self._ledger_id

    @property
    def entered_by_membership_id(self) -> UUID:
        return self._entered_by_membership_id

    @property
    def content(self) -> TransactionContent:
        return self._content

    @property
    def status(self) -> TransactionStatus:
        return self._status

    @property
    def row_revision(self) -> int:
        return self._row_revision

    @property
    def reviewed_by_membership_id(self) -> UUID | None:
        return self._reviewed_by_membership_id

    @property
    def reason(self) -> str | None:
        return self._reason

    @property
    def voided_from_status(self) -> TransactionStatus | None:
        return self._voided_from_status

    def edit(self, actor_id: UUID, content: TransactionContent) -> None:
        self._require_owner(actor_id)
        self._require_editable()
        if not isinstance(content, TransactionContent):
            raise ValueError("必须提供有效收支内容")
        if content.type != self._content.type:
            raise ValueError("不能将已有支出改为收入或将收入改为支出")
        self._content = content
        self._row_revision += 1

    def submit(self, actor_id: UUID) -> None:
        self._require_owner(actor_id)
        self._require_editable()
        self._transition(TransactionStatus.PENDING)

    def withdraw(self, actor_id: UUID, reason: str) -> None:
        self._require_owner(actor_id)
        self._require_pending()
        self._transition(TransactionStatus.WITHDRAWN, reason=self._required_reason(reason))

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
            reason=self._required_reason(reason),
        )

    def void(self, actor_id: UUID, reason: str, *, is_admin: bool = False) -> None:
        """The application supplies current admin authority; clients cannot supply this flag."""
        if not isinstance(actor_id, UUID):
            raise ValueError("作废人必须使用成员身份ID")
        if is_admin is not True:
            self._require_owner(actor_id)
        self._require_editable()
        reason = self._required_reason(reason)
        if len(reason) > MAX_REASON_CHARS:
            raise ValueError("作废原因最多200字")
        self._voided_from_status = self._status
        self._transition(
            TransactionStatus.VOID, reviewer_id=self._reviewed_by_membership_id, reason=reason
        )

    def approve_void(self, reason: str) -> None:
        """Called only after the application independently approves a void request."""
        if self._status != TransactionStatus.APPROVED:
            raise ValueError("只有生效已审核版本可以通过作废申请")
        reason = self._required_reason(reason)
        if len(reason) > MAX_REASON_CHARS:
            raise ValueError("作废原因最多200字")
        self._voided_from_status = TransactionStatus.APPROVED
        self._transition(
            TransactionStatus.VOID, reviewer_id=self._reviewed_by_membership_id, reason=reason
        )

    def supersede(self) -> None:
        """The application replaces the effective pointer in the same transaction."""
        if self._status != TransactionStatus.APPROVED:
            raise ValueError("只有当前已审核版本可以被更正替代")
        self._transition(TransactionStatus.SUPERSEDED, reviewer_id=self._reviewed_by_membership_id)

    @classmethod
    def approved_correction(cls, id, applicant_id, content, *, ledger_id, reviewer_id):
        return cls.restore(
            id,
            applicant_id,
            content,
            ledger_id=ledger_id,
            state=TransactionState(
                TransactionStatus.APPROVED, 1, reviewed_by_membership_id=reviewer_id
            ),
        )

    def _require_owner(self, actor_id: UUID) -> None:
        if actor_id != self._entered_by_membership_id:
            raise PermissionError("只有版本录入人可以执行此操作")

    def _require_reviewer(self, reviewer_id: UUID) -> None:
        if not isinstance(reviewer_id, UUID):
            raise ValueError("审核人必须使用成员身份ID")
        if reviewer_id == self._entered_by_membership_id:
            raise PermissionError("不能审核自己录入的版本")

    def _require_editable(self) -> None:
        if self._status not in (
            TransactionStatus.DRAFT,
            TransactionStatus.REJECTED,
            TransactionStatus.WITHDRAWN,
        ):
            raise ValueError("只有草稿、已驳回或已撤回版本可以编辑或提交")

    def _require_pending(self) -> None:
        if self._status != TransactionStatus.PENDING:
            raise ValueError("只能处理待审核版本")

    @staticmethod
    def _required_reason(reason: str) -> str:
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("原因不能为空")
        return reason.strip()

    def _transition(
        self,
        status: TransactionStatus,
        *,
        reviewer_id: UUID | None = None,
        reason: str | None = None,
    ) -> None:
        self._status = status
        self._reviewed_by_membership_id = reviewer_id
        self._reason = reason
        self._row_revision += 1
