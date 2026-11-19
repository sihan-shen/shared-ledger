"""Persistent accounts and opaque sessions; no client-supplied identity is trusted."""

import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row

from app.application.auth import (
    AuthenticationError,
    AuthService,
    CsrfError,
    PasswordChangeRequired,
)
from app.domain.accounts import User
from app.storage.repository import SessionAuth, read_connection, token_digest

SESSION_LIFETIME = timedelta(hours=8)


@dataclass(frozen=True, slots=True)
class SessionPrincipal:
    user_id: UUID
    account: str
    display_name: str
    must_change_password: bool
    csrf_token: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class AccountOpening:
    account: str
    display_name: str
    owner_label: str
    delivery_channel: str
    temporary_password: str
    operator: str


def _user(row: dict) -> User:
    return User(
        **{
            key: row[key]
            for key in (
                "id",
                "account",
                "display_name",
                "password_hash",
                "must_change_password",
                "active",
                "failed_attempts",
                "locked_until",
                "credential_revision",
            )
        }
    )


class PostgresAuth:
    def __init__(self, dsn: str) -> None:
        self._dsn = dsn
        self._rules = AuthService()

    def provision_account(self, opening: AccountOpening) -> UUID:
        """Local maintenance only: the operator verifies the member list and delivers privately."""
        if (
            not opening.owner_label.strip()
            or not opening.delivery_channel.strip()
            or not opening.operator.strip()
        ):
            raise ValueError("须记录领用人、本人交付渠道及开通操作人")
        user = User(
            uuid4(),
            opening.account,
            opening.display_name,
            self._rules.passwords.encode(opening.temporary_password),
        )
        with psycopg.connect(self._dsn) as connection:
            connection.execute(
                "INSERT INTO users (id, account, display_name, owner_label, delivery_channel, "
                "password_hash) VALUES (%s,%s,%s,%s,%s,%s)",
                (
                    user.id,
                    user.account,
                    user.display_name,
                    opening.owner_label,
                    opening.delivery_channel,
                    user.password_hash,
                ),
            )
            self._audit(connection, user.id, "OPEN", opening.operator)
        return user.id

    def login(self, account: str, password: str) -> tuple[str, SessionPrincipal]:
        with psycopg.connect(self._dsn) as connection:
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute("SELECT * FROM users WHERE account=%s FOR UPDATE", (account,))
                row = cursor.fetchone()
            user, accepted = self._rules.login(
                _user(row) if row else None, password, datetime.now(UTC)
            )
            if user is not None:
                connection.execute(
                    "UPDATE users SET failed_attempts=%s, locked_until=%s WHERE id=%s",
                    (user.failed_attempts, user.locked_until, user.id),
                )
            self._audit(
                connection, user.id if user else None, "LOGIN" if accepted else "LOGIN_FAILED"
            )
            issued = self._issue(connection, user) if accepted else None
        # Failures must commit their counter and suspension before returning an error.
        if issued is None:
            raise AuthenticationError("账号或凭据无效，请核对后重试或稍后再试")
        return issued

    def current_session(self, token: str, *, allow_restricted: bool = False) -> SessionPrincipal:
        with read_connection(self._dsn) as connection:
            return self.session_in(connection, token, allow_restricted=allow_restricted)

    def session_in(
        self,
        connection: Connection,
        token: str,
        *,
        allow_restricted: bool = False,
        lock_user: bool = False,
        csrf_token: str | None = None,
    ) -> SessionPrincipal:
        """Resolve identity and CSRF inside the caller's transaction, before ledger locks."""
        user, principal = self._load_session(
            connection, token, lock_user=lock_user, csrf_token=csrf_token
        )
        if user.must_change_password and not allow_restricted:
            raise PasswordChangeRequired("请先修改临时密码")
        return principal

    def change_password(
        self,
        caller: SessionAuth,
        current_password: str,
        new_password: str,
    ) -> tuple[str, SessionPrincipal]:
        with psycopg.connect(self._dsn) as connection:
            user, _ = self._load_session(
                connection, caller.token, lock_user=True, csrf_token=caller.csrf_token
            )
            changed = self._rules.change_password(user, current_password, new_password)
            connection.execute(
                "UPDATE users SET password_hash=%s, must_change_password=false, "
                "credential_revision=%s, failed_attempts=0, locked_until=NULL WHERE id=%s",
                (changed.password_hash, changed.credential_revision, changed.id),
            )
            connection.execute("DELETE FROM auth_sessions WHERE user_id=%s", (user.id,))
            self._audit(connection, user.id, "PASSWORD_CHANGED")
            return self._issue(connection, changed)

    def logout(self, caller: SessionAuth) -> None:
        digest = token_digest(caller.token, error=AuthenticationError, message="会话无效")
        with psycopg.connect(self._dsn) as connection:
            user, _ = self._load_session(
                connection,
                caller.token,
                lock_user=True,
                csrf_token=caller.csrf_token,
                digest=digest,
            )
            connection.execute("DELETE FROM auth_sessions WHERE token_digest=%s", (digest,))
            self._audit(connection, user.id, "LOGOUT")

    @staticmethod
    def _issue(connection: Connection, user: User) -> tuple[str, SessionPrincipal]:
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        expires = datetime.now(UTC) + SESSION_LIFETIME
        digest = token_digest(token, error=AuthenticationError, message="会话无效")
        connection.execute(
            "INSERT INTO auth_sessions "
            "(token_digest,user_id,credential_revision,csrf_token,expires_at) "
            "VALUES (%s,%s,%s,%s,%s)",
            (digest, user.id, user.credential_revision, csrf, expires),
        )
        return token, SessionPrincipal(
            user.id,
            user.account,
            user.display_name,
            user.must_change_password,
            csrf,
            expires,
        )

    @staticmethod
    def _load_session(
        connection: Connection,
        token: str,
        *,
        lock_user: bool = False,
        csrf_token: str | None = None,
        digest: bytes | None = None,
    ) -> tuple[User, SessionPrincipal]:
        session_digest = digest or token_digest(
            token, error=AuthenticationError, message="会话无效"
        )
        if lock_user:
            owner = connection.execute(
                "SELECT user_id FROM auth_sessions WHERE token_digest=%s", (session_digest,)
            ).fetchone()
            if owner is None:
                raise AuthenticationError("会话无效")
            connection.execute("SELECT id FROM users WHERE id=%s FOR UPDATE", (owner[0],))
            # Use a fresh statement after the user lock: logout may have revoked the session
            # while this command was waiting. All session writers lock this same user first.
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                "SELECT u.*,s.credential_revision AS session_revision,s.csrf_token,s.expires_at "
                "FROM auth_sessions s JOIN users u ON u.id=s.user_id WHERE s.token_digest=%s",
                (session_digest,),
            )
            row = cursor.fetchone()
        if row is None:
            raise AuthenticationError("会话无效")
        user = _user(row)
        if (
            not user.active
            or row["expires_at"] <= datetime.now(UTC)
            or row["session_revision"] != user.credential_revision
        ):
            raise AuthenticationError("会话无效")
        if csrf_token is not None and not hmac.compare_digest(
            csrf_token.encode("utf-8"), row["csrf_token"].encode("utf-8")
        ):
            raise CsrfError("请求校验失败")
        return user, SessionPrincipal(
            user.id,
            user.account,
            user.display_name,
            user.must_change_password,
            row["csrf_token"],
            row["expires_at"],
        )

    @staticmethod
    def _audit(
        connection: Connection, user_id: UUID | None, action: str, operator: str | None = None
    ) -> None:
        connection.execute(
            "INSERT INTO account_audit_logs (id,user_id,action,operator) VALUES (%s,%s,%s,%s)",
            (uuid4(), user_id, action, operator),
        )
