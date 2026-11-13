"""Immutable account state and login suspension rules."""

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from uuid import UUID

from app.domain.limits import MAX_ACCOUNT_CHARS, MAX_DISPLAY_NAME_CHARS, MAX_LOGIN_FAILURES


@dataclass(frozen=True, slots=True)
class User:
    id: UUID
    account: str
    display_name: str
    password_hash: str = field(repr=False)
    must_change_password: bool = True
    active: bool = True
    failed_attempts: int = 0
    locked_until: datetime | None = None
    credential_revision: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.id, UUID):
            raise ValueError("账号必须使用有效ID")
        if (
            not self.account.strip()
            or self.account != self.account.strip()
            or len(self.account) > MAX_ACCOUNT_CHARS
        ):
            raise ValueError("账号须为1至64字且首尾无空白")
        if not self.display_name.strip() or len(self.display_name) > MAX_DISPLAY_NAME_CHARS:
            raise ValueError("显示名称须为1至80字")
        if (
            type(self.failed_attempts) is not int
            or not 0 <= self.failed_attempts <= MAX_LOGIN_FAILURES
        ):
            raise ValueError("连续失败次数无效")
        if type(self.credential_revision) is not int or self.credential_revision < 1:
            raise ValueError("凭据修订号无效")

    def login_result(self, password_matches: bool, now: datetime) -> tuple["User", bool]:
        if not self.active or (self.locked_until is not None and now < self.locked_until):
            return self, False
        current = self
        if self.locked_until is not None:
            current = replace(self, failed_attempts=0, locked_until=None)
        if password_matches:
            return replace(current, failed_attempts=0, locked_until=None), True
        failures = current.failed_attempts + 1
        return replace(
            current,
            failed_attempts=failures,
            locked_until=now + timedelta(minutes=15) if failures == MAX_LOGIN_FAILURES else None,
        ), False

    def change_password(self, password_hash: str) -> "User":
        if not self.active:
            raise PermissionError("账号不可用")
        return replace(
            self,
            password_hash=password_hash,
            must_change_password=False,
            credential_revision=self.credential_revision + 1,
            failed_attempts=0,
            locked_until=None,
        )
