"""Expense shares and income distributions, calculated in integer cents."""

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

MAX_TRANSACTION_CENTS = 9_999_999


@dataclass(frozen=True, slots=True)
class Allocation:
    member_id: UUID
    amount_cents: int

    def __post_init__(self) -> None:
        if not isinstance(self.member_id, UUID):
            raise ValueError("分配成员必须使用成员身份ID")
        if type(self.amount_cents) is not int or self.amount_cents < 0:
            raise ValueError("分配金额必须是非负整数分")


@dataclass(frozen=True, slots=True)
class AllocationPlan:
    """An immutable, non-empty distribution whose shares equal its total."""

    amount_cents: int
    shares: tuple[Allocation, ...]

    def __post_init__(self) -> None:
        if (
            type(self.amount_cents) is not int
            or not 1 <= self.amount_cents <= MAX_TRANSACTION_CENTS
        ):
            raise ValueError("收支金额必须为1至9,999,999整数分")
        shares = tuple(self.shares)
        if not shares or any(not isinstance(share, Allocation) for share in shares):
            raise ValueError("必须提供至少一项有效分配")
        if len({share.member_id for share in shares}) != len(shares):
            raise ValueError("同一成员不能重复参与分配")
        if sum(share.amount_cents for share in shares) != self.amount_cents:
            raise ValueError("分配金额合计必须等于收支金额")
        object.__setattr__(self, "shares", shares)

    @classmethod
    def equally(
        cls, amount_cents: int, member_join_sequences: Mapping[UUID, int]
    ) -> "AllocationPlan":
        """The caller supplies verified members and their fixed first-join sequences."""
        if type(amount_cents) is not int or not 1 <= amount_cents <= MAX_TRANSACTION_CENTS:
            raise ValueError("收支金额必须为1至9,999,999整数分")
        if not member_join_sequences:
            raise ValueError("至少选择一位分配成员")
        sequences = tuple(member_join_sequences.values())
        if any(type(sequence) is not int or sequence < 1 for sequence in sequences):
            raise ValueError("首次加入顺序必须是正整数")
        if len(set(sequences)) != len(sequences):
            raise ValueError("成员的首次加入顺序不能重复")
        ordered = sorted(member_join_sequences, key=member_join_sequences.__getitem__)
        base, remainder = divmod(amount_cents, len(ordered))
        return cls(
            amount_cents,
            tuple(
                Allocation(member_id, base + (index < remainder))
                for index, member_id in enumerate(ordered)
            ),
        )
