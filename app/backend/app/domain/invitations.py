"""An invitation owns its lifetime and terminal states, independent of HTTP and SQL."""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID

from app.domain.ledgers import Ledger, MembershipRole


class InvitationUnavailable(ValueError):
    """The presented invitation cannot admit a member."""


@dataclass(frozen=True, slots=True)
class Invitation:
    id: UUID
    ledger_id: UUID
    created_by: UUID
    created_at: datetime
    expires_at: datetime
    used_by: UUID | None = None
    used_at: datetime | None = None
    revoked_at: datetime | None = None

    def __post_init__(self) -> None:
        if any(not isinstance(value, UUID) for value in (self.id, self.ledger_id, self.created_by)):
            raise ValueError("邀请及其归属必须使用有效ID")
        if any(
            value.tzinfo is None or value.utcoffset() is None
            for value in (self.created_at, self.expires_at)
        ) or self.expires_at - self.created_at != timedelta(days=7):
            raise ValueError("邀请有效期必须为七天")
        if (self.used_by is None) != (self.used_at is None):
            raise ValueError("邀请使用人和使用时间必须同时记录")
        if self.used_at is not None and self.revoked_at is not None:
            raise ValueError("已使用邀请不能再次撤销")

    def require_available(self, ledger: Ledger, now: datetime) -> None:
        if self.revoked_at is not None:
            raise InvitationUnavailable("邀请已撤销")
        if self.used_by is not None:
            raise InvitationUnavailable("邀请已使用")
        if now >= self.expires_at:
            raise InvitationUnavailable("邀请已过期")
        try:
            ledger.require_open()
            creator = ledger.require_member(self.created_by)
            if ledger.id != self.ledger_id or MembershipRole.ADMIN not in creator.roles:
                raise PermissionError
        except PermissionError:
            raise InvitationUnavailable("账本或邀请人已不可用") from None

    def consume(self, user_id: UUID, ledger: Ledger, now: datetime) -> "Invitation":
        self.require_available(ledger, now)
        return replace(self, used_by=user_id, used_at=now)

    def revoke(self, now: datetime) -> "Invitation":
        if self.used_by is not None:
            raise InvitationUnavailable("邀请已使用")
        return self if self.revoked_at is not None else replace(self, revoked_at=now)
