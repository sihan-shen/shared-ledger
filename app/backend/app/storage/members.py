"""Member and invitation commands, serialized by account -> ledger -> invitation locks."""

import hashlib
import secrets
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.domain.invitations import Invitation
from app.domain.ledgers import MembershipRole, MembershipStatus
from app.domain.limits import TOKEN_CHARS
from app.storage.auth import PostgresAuth
from app.storage.ledgers import LedgerUnavailable
from app.storage.repository import LedgerRepository, RevisionConflict


def invitation_info(invitation: Invitation) -> dict:
    result = asdict(invitation)
    result.pop("used_by")
    return result


def token_digest(token: str) -> bytes:
    if len(token) != TOKEN_CHARS or any(
        not (c.isascii() and (c.isalnum() or c in "-_")) for c in token
    ):
        raise LedgerUnavailable("邀请不存在或不可访问")
    return hashlib.sha256(token.encode("ascii")).digest()


class PostgresMembers:
    def __init__(self, dsn: str, auth: PostgresAuth) -> None:
        self._dsn, self._auth = dsn, auth

    def _ledger(self, connection, token, ledger_id, *, admin=False, writable=False):
        principal = self._auth.session_in(connection, token, lock_user=True)
        try:
            ledger = LedgerRepository(connection).load_locked(ledger_id)
            actor = ledger.member_for_user(principal.user_id)
            if ledger.status.value == "DELETED":
                raise PermissionError
        except PermissionError:
            raise LedgerUnavailable("账本不存在或不可访问") from None
        if writable:
            ledger.require_open()
        if admin:
            ledger.require_admin(principal.user_id)
        return ledger, actor

    def members(self, token: str, ledger_id: UUID) -> list[dict]:
        with psycopg.connect(self._dsn) as connection:
            ledger, _ = self._ledger(connection, token, ledger_id)
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    "SELECT m.id,u.display_name FROM memberships m "
                    "LEFT JOIN users u ON u.id=m.user_id "
                    "WHERE m.ledger_id=%s",
                    (ledger_id,),
                )
                names = {row["id"]: row["display_name"] for row in cursor}
            return [
                {
                    "id": member.id,
                    "display_name": names[member.id],
                    "status": member.status.value,
                    "join_seq": member.join_seq,
                    "roles": sorted(role.value for role in member.roles),
                    "row_revision": member.row_revision,
                }
                for member in ledger.memberships
            ]

    def categories(self, token: str, ledger_id: UUID) -> list[dict]:
        with psycopg.connect(self._dsn) as connection:
            ledger, _ = self._ledger(connection, token, ledger_id)
            return [
                asdict(item)
                for item in sorted(ledger.categories, key=lambda x: (x.name or "", x.id))
            ]

    def change_roles(
        self,
        token: str,
        ledger_id: UUID,
        member_id: UUID,
        expected_revision: int,
        roles: frozenset[MembershipRole],
    ) -> None:
        with psycopg.connect(self._dsn) as connection:
            ledger, actor = self._ledger(connection, token, ledger_id, admin=True, writable=True)
            previous = ledger.require_member(member_id)
            if previous.row_revision != expected_revision:
                raise RevisionConflict("成员权限已变化，请刷新后重试")
            updated = ledger.change_roles(actor.user_id, member_id, roles)
            if updated.roles == previous.roles:
                return
            connection.execute("DELETE FROM membership_roles WHERE membership_id=%s", (member_id,))
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO membership_roles VALUES (%s,%s)",
                    [(member_id, role.value) for role in updated.roles],
                )
            connection.execute(
                "UPDATE memberships SET row_revision=%s WHERE id=%s",
                (updated.row_revision, member_id),
            )
            revoked_ids = []
            if MembershipRole.ADMIN in previous.roles and MembershipRole.ADMIN not in updated.roles:
                revoked_ids = connection.execute(
                    "UPDATE invitations SET revoked_at=%s WHERE created_by=%s AND used_at IS NULL "
                    "AND revoked_at IS NULL RETURNING id",
                    (datetime.now(UTC), member_id),
                ).fetchall()
            self._audit(
                connection,
                actor,
                "CHANGE_ROLES",
                {
                    "membership_id": str(member_id),
                    "roles": sorted(r.value for r in updated.roles),
                    "row_revision": updated.row_revision,
                    "revoked_invitation_ids": [str(item[0]) for item in revoked_ids],
                },
                {
                    "roles": sorted(r.value for r in previous.roles),
                    "row_revision": previous.row_revision,
                },
            )

    def invitations(self, token: str, ledger_id: UUID) -> list[dict]:
        with psycopg.connect(self._dsn) as connection:
            self._ledger(connection, token, ledger_id, admin=True)
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    "SELECT * FROM invitations WHERE ledger_id=%s ORDER BY created_at DESC,id",
                    (ledger_id,),
                )
                return [invitation_info(self._restore(row)) for row in cursor]

    def create_invitation(self, token: str, ledger_id: UUID, key: UUID) -> dict:
        with psycopg.connect(self._dsn) as connection:
            ledger, actor = self._ledger(connection, token, ledger_id, admin=True, writable=True)
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    "SELECT * FROM invitations WHERE ledger_id=%s "
                    "AND created_by=%s AND request_key=%s",
                    (ledger_id, actor.id, key),
                )
                previous = cursor.fetchone()
            if previous is not None:
                # Plaintext is never saved. A lost first response can be reconciled and revoked.
                return {**invitation_info(self._restore(previous)), "token": None}
            raw = secrets.token_urlsafe(32)
            now = datetime.now(UTC)
            invitation = Invitation(uuid4(), ledger.id, actor.id, now, now + timedelta(days=7))
            connection.execute(
                "INSERT INTO invitations "
                "(id,ledger_id,created_by,request_key,token_digest,created_at,expires_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s)",
                (
                    invitation.id,
                    ledger.id,
                    actor.id,
                    key,
                    token_digest(raw),
                    now,
                    invitation.expires_at,
                ),
            )
            self._audit(
                connection, actor, "CREATE_INVITATION", {"invitation_id": str(invitation.id)}
            )
            return {**invitation_info(invitation), "token": raw}

    def revoke(self, token: str, ledger_id: UUID, invitation_id: UUID) -> None:
        with psycopg.connect(self._dsn) as connection:
            _, actor = self._ledger(connection, token, ledger_id, admin=True, writable=True)
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    "SELECT * FROM invitations WHERE id=%s AND ledger_id=%s FOR UPDATE",
                    (invitation_id, ledger_id),
                )
                row = cursor.fetchone()
            if row is None:
                raise LedgerUnavailable("邀请不存在或不可访问")
            previous = self._restore(row)
            invitation = previous.revoke(datetime.now(UTC))
            if invitation != previous:
                connection.execute(
                    "UPDATE invitations SET revoked_at=%s WHERE id=%s",
                    (invitation.revoked_at, invitation.id),
                )
                self._audit(
                    connection, actor, "REVOKE_INVITATION", {"invitation_id": str(invitation.id)}
                )

    def inspect(self, token: str, invitation_token: str) -> dict:
        with psycopg.connect(self._dsn) as connection:
            principal = self._auth.session_in(connection, token, lock_user=True)
            ledger, invitation = self._by_token(connection, invitation_token)
            member = next((m for m in ledger.memberships if m.user_id == principal.user_id), None)
            already = member is not None and member.status == MembershipStatus.ACTIVE
            if not (already and invitation.used_by == principal.user_id):
                invitation.require_available(ledger, datetime.now(UTC))
            else:
                ledger.require_open()
            inviter = connection.execute(
                "SELECT u.display_name FROM users u JOIN memberships m ON m.user_id=u.id "
                "WHERE m.id=%s",
                (invitation.created_by,),
            ).fetchone()
            return {
                "ledger_id": ledger.id,
                "name": ledger.name,
                "inviter": inviter[0] if inviter else None,
                "expires_at": invitation.expires_at,
                "already_member": already,
            }

    def accept(self, token: str, invitation_token: str) -> dict:
        with psycopg.connect(self._dsn) as connection:
            principal = self._auth.session_in(connection, token, lock_user=True)
            ledger, invitation = self._by_token(connection, invitation_token)
            existing = next((m for m in ledger.memberships if m.user_id == principal.user_id), None)
            if existing is not None and existing.status == MembershipStatus.ACTIVE:
                if invitation.used_by != principal.user_id:
                    invitation.require_available(ledger, datetime.now(UTC))
                else:
                    ledger.require_open()
                return {
                    "ledger_id": ledger.id,
                    "membership_id": existing.id,
                    "already_member": True,
                }
            now = datetime.now(UTC)
            invitation = invitation.consume(principal.user_id, ledger, now)
            member = ledger.join(principal.user_id)
            if existing is None:
                connection.execute(
                    "INSERT INTO memberships (id,ledger_id,user_id,join_seq,status,row_revision) "
                    "VALUES (%s,%s,%s,%s,'ACTIVE',%s)",
                    (member.id, ledger.id, member.user_id, member.join_seq, member.row_revision),
                )
            else:
                connection.execute(
                    "UPDATE memberships SET status='ACTIVE',row_revision=%s WHERE id=%s",
                    (member.row_revision, member.id),
                )
                connection.execute(
                    "DELETE FROM membership_roles WHERE membership_id=%s", (member.id,)
                )
            connection.execute("INSERT INTO membership_roles VALUES (%s,'MEMBER')", (member.id,))
            connection.execute(
                "INSERT INTO membership_periods (id,membership_id,joined_at) VALUES (%s,%s,%s)",
                (uuid4(), member.id, now),
            )
            connection.execute(
                "UPDATE invitations SET used_by=%s,used_at=%s WHERE id=%s",
                (invitation.used_by, invitation.used_at, invitation.id),
            )
            self._audit(
                connection,
                member,
                "JOIN",
                {
                    "invitation_id": str(invitation.id),
                    "membership_id": str(member.id),
                    "join_seq": member.join_seq,
                    "role": "MEMBER",
                },
            )
            return {"ledger_id": ledger.id, "membership_id": member.id, "already_member": False}

    def _by_token(self, connection, raw):
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                "SELECT ledger_id FROM invitations WHERE token_digest=%s", (token_digest(raw),)
            )
            row = cursor.fetchone()
            if row is None:
                raise LedgerUnavailable("邀请不存在或不可访问")
            ledger = LedgerRepository(connection).load_locked(row["ledger_id"])
            cursor.execute(
                "SELECT * FROM invitations WHERE token_digest=%s FOR UPDATE", (token_digest(raw),)
            )
            return ledger, self._restore(cursor.fetchone())

    @staticmethod
    def _restore(row) -> Invitation:
        return Invitation(**{key: row[key] for key in Invitation.__dataclass_fields__})

    @staticmethod
    def _audit(connection, actor, action, after, before=None):
        connection.execute(
            "INSERT INTO audit_logs "
            "(id,ledger_id,actor_user_id,actor_membership_id,action,before_json,after_json) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s)",
            (
                uuid4(),
                actor.ledger_id,
                actor.user_id,
                actor.id,
                action,
                Jsonb(before) if before is not None else None,
                Jsonb(after),
            ),
        )
