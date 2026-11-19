"""Business limits and shared text rules for domain objects and HTTP adapters."""

MAX_REASON_CHARS = 200
MAX_NOTE_CHARS = 200
MAX_NAME_CHARS = 100
MAX_PURPOSE_CHARS = 200
MAX_ACCOUNT_CHARS = 64
MAX_DISPLAY_NAME_CHARS = 80
MAX_LOGIN_FAILURES = 5
MIN_PASSWORD_CHARS = 8
MAX_PASSWORD_CHARS = 128
PASSWORD_SALT_HEX_CHARS = 32
PASSWORD_HASH_HEX_CHARS = 64
TOKEN_CHARS = 43
MIN_CORRECTION_VERSION = 2
MAX_TRANSACTION_CENTS = 9_999_999
MAX_ROLES_PER_MEMBER = 3


def required_reason(value: str | None) -> str:
    if value is None:
        raise ValueError("原因须为1至200字")
    trimmed = value.strip()
    if not trimmed or len(trimmed) > MAX_REASON_CHARS:
        raise ValueError("原因须为1至200字")
    return trimmed
