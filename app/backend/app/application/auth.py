"""Password derivation and authentication decisions, without HTTP or database dependencies."""

import hashlib
import hmac
import secrets
from datetime import datetime

from app.domain.accounts import User
from app.domain.limits import (
    MAX_PASSWORD_CHARS,
    MIN_PASSWORD_CHARS,
    PASSWORD_HASH_HEX_CHARS,
    PASSWORD_SALT_HEX_CHARS,
)


class AuthenticationError(PermissionError):
    """Credentials or the current session cannot authenticate a user."""


class PasswordChangeRequired(PermissionError):
    """A temporary credential has not yet been replaced."""


class PasswordHasher:
    def encode(self, password: str) -> str:
        if (
            not isinstance(password, str)
            or not MIN_PASSWORD_CHARS <= len(password) <= MAX_PASSWORD_CHARS
        ):
            raise ValueError("密码须为8至128字")
        salt = secrets.token_bytes(16)
        return f"scrypt-v1${salt.hex()}${self._derive(password, salt).hex()}"

    def verify(self, password: str, encoded: str) -> bool:
        if not isinstance(password, str) or len(password) > MAX_PASSWORD_CHARS:
            return False
        try:
            algorithm, salt_hex, derived_hex = encoded.split("$")
            if (
                algorithm != "scrypt-v1"
                or len(salt_hex) != PASSWORD_SALT_HEX_CHARS
                or len(derived_hex) != PASSWORD_HASH_HEX_CHARS
            ):
                return False
            salt, expected = bytes.fromhex(salt_hex), bytes.fromhex(derived_hex)
        except (ValueError, AttributeError):
            return False
        return hmac.compare_digest(self._derive(password, salt), expected)

    @staticmethod
    def _derive(password: str, salt: bytes) -> bytes:
        return hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=2**17,
            r=8,
            p=1,
            maxmem=256 * 1024 * 1024,
            dklen=32,
        )


class AuthService:
    def __init__(self) -> None:
        self.passwords = PasswordHasher()
        self._dummy = self.passwords.encode(secrets.token_urlsafe(24))

    def login(self, user: User | None, password: str, now: datetime) -> tuple[User | None, bool]:
        matches = self.passwords.verify(password, user.password_hash if user else self._dummy)
        return user.login_result(matches, now) if user else (None, False)

    def change_password(self, user: User, current_password: str, new_password: str) -> User:
        if not self.passwords.verify(current_password, user.password_hash):
            raise AuthenticationError("凭据无效")
        if self.passwords.verify(new_password, user.password_hash):
            raise ValueError("新密码不能与当前密码相同")
        return user.change_password(self.passwords.encode(new_password))
