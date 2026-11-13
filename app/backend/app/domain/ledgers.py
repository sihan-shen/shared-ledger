"""Current ledger facts and the rules needed by first-entry commands."""

from dataclasses import dataclass, replace
from enum import StrEnum
from uuid import UUID, uuid4

from app.domain.transactions import (
    TransactionContent,
    TransactionStatus,
    TransactionType,
    TransactionVersion,
)


class LedgerStatus(StrEnum):
    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"
    DELETED = "DELETED"


class MembershipStatus(StrEnum):
    ACTIVE = "ACTIVE"
    LEFT = "LEFT"


class MembershipRole(StrEnum):
    MEMBER = "MEMBER"
    ADMIN = "ADMIN"
    REVIEWER = "REVIEWER"


@dataclass(frozen=True, slots=True)
class Membership:
    id: UUID
    ledger_id: UUID
    user_id: UUID
    join_seq: int
    status: MembershipStatus
    roles: frozenset[MembershipRole]
    row_revision: int = 1

    def __post_init__(self) -> None:
        if any(not isinstance(value, UUID) for value in (self.id, self.ledger_id, self.user_id)):
            raise ValueError("成员、账本和账号必须使用有效ID")
        if type(self.join_seq) is not int or self.join_seq < 1:
            raise ValueError("首次加入序号必须是正整数")
        if type(self.row_revision) is not int or self.row_revision < 1:
            raise ValueError("成员修订号必须是正整数")
        roles = frozenset(self.roles)
        if not isinstance(self.status, MembershipStatus) or any(
            not isinstance(role, MembershipRole) for role in roles
        ):
            raise ValueError("成员状态或角色无效")
        if self.status == MembershipStatus.ACTIVE and not roles:
            raise ValueError("在册成员必须有角色")
        if self.status == MembershipStatus.LEFT and roles:
            raise ValueError("退出成员不能保留有效角色")
        object.__setattr__(self, "roles", roles)

    def require_reviewer(self) -> None:
        if self.status != MembershipStatus.ACTIVE or MembershipRole.REVIEWER not in self.roles:
            raise PermissionError("当前成员没有审核权限")


@dataclass(frozen=True, slots=True)
class Category:
    id: UUID
    ledger_id: UUID
    type: TransactionType
    enabled: bool = True
    name: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.id, UUID) or not isinstance(self.ledger_id, UUID):
            raise ValueError("分类和账本必须使用有效ID")
        if not isinstance(self.type, TransactionType) or type(self.enabled) is not bool:
            raise ValueError("分类类型或启用状态无效")
        if self.name is not None and (
            not isinstance(self.name, str) or not self.name.strip() or len(self.name) > 100
        ):
            raise ValueError("分类名称须为1至100字")


@dataclass(frozen=True, slots=True)
class Ledger:
    """An immutable snapshot loaded by trusted application code for each command."""

    id: UUID
    status: LedgerStatus
    memberships: tuple[Membership, ...]
    categories: tuple[Category, ...]
    name: str | None = None
    purpose: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.id, UUID) or not isinstance(self.status, LedgerStatus):
            raise ValueError("账本ID或状态无效")
        if self.name is not None and (
            not isinstance(self.name, str) or not self.name.strip() or len(self.name) > 100
        ):
            raise ValueError("账本名称须为1至100字")
        if not isinstance(self.purpose, str) or len(self.purpose) > 200:
            raise ValueError("账本用途最多200字，可留空")
        members, categories = tuple(self.memberships), tuple(self.categories)
        if any(
            not isinstance(member, Membership) or member.ledger_id != self.id for member in members
        ):
            raise ValueError("成员必须属于此账本")
        if any(
            not isinstance(category, Category) or category.ledger_id != self.id
            for category in categories
        ):
            raise ValueError("分类必须属于此账本")
        for values in (
            [member.id for member in members],
            [member.user_id for member in members],
            [member.join_seq for member in members],
            [category.id for category in categories],
            [category.name for category in categories if category.name is not None],
        ):
            if len(set(values)) != len(values):
                raise ValueError("账本内成员、账号、加入序号及分类分别不能重复")
        object.__setattr__(self, "memberships", members)
        object.__setattr__(self, "categories", categories)

    @classmethod
    def create(cls, creator_user_id: UUID, name: str, purpose: str = "") -> "Ledger":
        if not isinstance(name, str) or not isinstance(purpose, str):
            raise ValueError("名称和用途必须是文本")
        ledger_id = uuid4()
        creator = Membership(
            uuid4(),
            ledger_id,
            creator_user_id,
            1,
            MembershipStatus.ACTIVE,
            frozenset({MembershipRole.ADMIN}),
        )
        categories = tuple(
            Category(uuid4(), ledger_id, TransactionType.EXPENSE, name=label)
            for label in ("水电", "日用品", "餐饮", "其他")
        ) + (Category(uuid4(), ledger_id, TransactionType.INCOME, name="共同收入"),)
        return cls(
            ledger_id, LedgerStatus.ACTIVE, (creator,), categories, name.strip(), purpose.strip()
        )

    @property
    def currency(self) -> str:
        return "CNY"

    def require_open(self) -> None:
        if self.status != LedgerStatus.ACTIVE:
            raise PermissionError("仅使用中账本允许此操作")

    def require_member(self, membership_id: UUID) -> Membership:
        member = next((item for item in self.memberships if item.id == membership_id), None)
        if member is None or member.status != MembershipStatus.ACTIVE:
            raise PermissionError("必须是本账本的在册成员")
        return member

    def member_for_user(self, user_id: UUID) -> Membership:
        member = next((item for item in self.memberships if item.user_id == user_id), None)
        if member is None:
            raise PermissionError("账号没有本账本成员身份")
        return self.require_member(member.id)

    def require_admin(self, user_id: UUID) -> Membership:
        member = self.member_for_user(user_id)
        if MembershipRole.ADMIN not in member.roles:
            raise PermissionError("仅本账本管理员允许此操作")
        return member

    def can_view(self, actor: Membership, version: TransactionVersion) -> bool:
        if (
            actor.ledger_id != self.id
            or actor.status != MembershipStatus.ACTIVE
            or version.ledger_id != self.id
        ):
            return False
        return (
            (version.voided_from_status or version.status)
            in (TransactionStatus.APPROVED, TransactionStatus.SUPERSEDED)
            or actor.id == version.entered_by_membership_id
            or MembershipRole.ADMIN in actor.roles
            or (
                MembershipRole.REVIEWER in actor.roles
                and (version.voided_from_status or version.status) != TransactionStatus.DRAFT
            )
        )

    def join(self, user_id: UUID) -> Membership:
        self.require_open()
        previous = next((item for item in self.memberships if item.user_id == user_id), None)
        if previous is not None:
            if previous.status == MembershipStatus.ACTIVE:
                return previous
            return replace(
                previous,
                status=MembershipStatus.ACTIVE,
                roles=frozenset({MembershipRole.MEMBER}),
                row_revision=previous.row_revision + 1,
            )
        return Membership(
            uuid4(),
            self.id,
            user_id,
            max((item.join_seq for item in self.memberships), default=0) + 1,
            MembershipStatus.ACTIVE,
            frozenset({MembershipRole.MEMBER}),
        )

    def change_roles(
        self, actor_user_id: UUID, membership_id: UUID, roles: frozenset[MembershipRole]
    ) -> Membership:
        self.require_open()
        self.require_admin(actor_user_id)
        member = self.require_member(membership_id)
        updated = replace(member, roles=roles)
        for protected in (MembershipRole.ADMIN, MembershipRole.REVIEWER):
            if (
                protected in member.roles
                and protected not in updated.roles
                and not any(
                    item.id != member.id
                    and item.status == MembershipStatus.ACTIVE
                    and protected in item.roles
                    for item in self.memberships
                )
            ):
                raise ValueError("不能撤销最后一位管理员或审核员")
        return replace(updated, row_revision=member.row_revision + (updated.roles != member.roles))

    def validate_content(self, content: TransactionContent) -> None:
        if not isinstance(content, TransactionContent):
            raise ValueError("必须提供有效收支内容")
        content.validate()
        self.require_member(content.cash_actor_membership_id)
        for share in content.allocation_plan.shares:
            self.require_member(share.member_id)
        category = next((item for item in self.categories if item.id == content.category_id), None)
        if category is None or not category.enabled or category.type != content.type:
            raise ValueError("分类必须属于本账本、已启用且与收支类型一致")

    def validate_correction(self, content, base, removed_relations):
        content.validate()
        if content.type != base.type:
            raise ValueError("更正不能改变收入／支出类型")
        base_relations = {(base.cash_actor_membership_id, "CASH")} | {
            (s.member_id, "SHARE") for s in base.allocation_plan.shares
        }
        relations = {(content.cash_actor_membership_id, "CASH")} | {
            (s.member_id, "SHARE") for s in content.allocation_plan.shares
        }
        members = {m.id: m for m in self.memberships}
        for relation in relations:
            member = members.get(relation[0])
            if member is None:
                raise PermissionError("更正成员必须属于本账本")
            if member.status == MembershipStatus.LEFT and (
                relation not in base_relations or relation in removed_relations
            ):
                raise ValueError("不能新增或重新选择已移除的退出成员关系")
        category = next((c for c in self.categories if c.id == content.category_id), None)
        if (
            category is None
            or category.type != content.type
            or (not category.enabled and category.id != base.category_id)
        ):
            raise ValueError("更正只能保留原分类或选择同类型启用分类")

    def require_correction_applicant(self, user_id, creator_id):
        actor = self.member_for_user(user_id)
        if actor.id != creator_id and MembershipRole.ADMIN not in actor.roles:
            raise PermissionError("只有原收支创建者或管理员可发起更正或作废申请")
        return actor

    def require_correction_reviewer(self, user_id, applicant_id, base_entrant_id):
        actor = self.member_for_user(user_id)
        actor.require_reviewer()
        if actor.id in (applicant_id, base_entrant_id):
            raise PermissionError("审核人不能是申请人或依据版本录入人")
        return actor

    def correction_removals(self, base, previous, proposed, stored):
        from app.domain.changes import relations

        active = {m.id for m in self.memberships if m.status == MembershipStatus.ACTIVE}
        left = {m.id for m in self.memberships if m.status == MembershipStatus.LEFT}
        # Rejoining permits selection again. Removal while active becomes binding if
        # that member has since left; permissions are always based on current facts.
        removed = {r for r in stored if r[0] not in active}
        removed |= {r for r in relations(base) - relations(previous) if r[0] in left}
        self.validate_correction(proposed, base, removed)
        removed |= {r for r in relations(base) - relations(proposed) if r[0] in left}
        return frozenset(removed)

    def validate_refund(self, details, base, kind, proposed):
        details.validate_adjustment(base, kind, proposed)
        member = next(
            (m for m in self.memberships if m.id == details.received_by_membership_id), None
        )
        if member is None:
            raise PermissionError("实际退款收款人必须属于本账本")
        historical = {base.cash_actor_membership_id} | {
            s.member_id for s in base.allocation_plan.shares
        }
        if member.status == MembershipStatus.LEFT and member.id not in historical:
            raise ValueError("退出收款人必须是原账已有经手或分配成员")
