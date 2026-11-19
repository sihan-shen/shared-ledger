"""Authenticated ledger creation and private metadata queries."""

from dataclasses import dataclass
from uuid import UUID, uuid4

import psycopg
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.domain.ledgers import Ledger
from app.storage.auth import PostgresAuth
from app.storage.repository import (
    LedgerUnavailable,
    RequestKeyConflict,
    SessionAuth,
    read_connection,
)


class LedgerCreationConflict(RequestKeyConflict):
    """A creation key was reused with different normalized input."""


@dataclass(frozen=True, slots=True)
class LedgerSummary:
    id: UUID
    name: str
    purpose: str
    currency: str
    status: str
    membership_id: UUID
    roles: tuple[str, ...]


_SUMMARY_QUERY = """
    SELECT l.id,l.name,l.purpose,l.currency,l.status,m.id AS membership_id,
           ARRAY(SELECT role FROM membership_roles WHERE membership_id=m.id ORDER BY role) AS roles
    FROM ledgers l JOIN memberships m ON m.ledger_id=l.id
    WHERE m.user_id=%s AND m.status='ACTIVE' AND l.status<>'DELETED' AND l.name IS NOT NULL
"""


class PostgresLedgers:
    def __init__(self, dsn: str, auth: PostgresAuth) -> None:
        self._dsn, self._auth = dsn, auth

    def create(
        self,
        caller: SessionAuth,
        key: UUID,
        name: str,
        purpose: str = "",
    ) -> tuple[LedgerSummary, UUID]:
        with psycopg.connect(self._dsn) as connection:
            principal = self._auth.session_in(
                connection, caller.token, lock_user=True, csrf_token=caller.csrf_token
            )
            ledger = Ledger.create(principal.user_id, name, purpose)
            command = {"name": ledger.name, "purpose": ledger.purpose}
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    "SELECT command,ledger_id,operation_id FROM ledger_creation_requests "
                    "WHERE user_id=%s AND key=%s",
                    (principal.user_id, key),
                )
                previous = cursor.fetchone()
            if previous is not None:
                if previous["command"] != command:
                    raise LedgerCreationConflict("此创建请求键已用于不同内容")
                return self._detail(connection, principal.user_id, previous["ledger_id"]), previous[
                    "operation_id"
                ]
            creator = ledger.memberships[0]
            connection.execute(
                "INSERT INTO ledgers (id,status,name,purpose,currency,created_by,created_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,CURRENT_TIMESTAMP)",
                (
                    ledger.id,
                    ledger.status.value,
                    ledger.name,
                    ledger.purpose,
                    ledger.currency,
                    principal.user_id,
                ),
            )
            connection.execute(
                "INSERT INTO memberships (id,ledger_id,user_id,join_seq,status) "
                "VALUES (%s,%s,%s,%s,%s)",
                (creator.id, ledger.id, principal.user_id, creator.join_seq, creator.status.value),
            )
            with connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO membership_roles VALUES (%s,%s)",
                    [(creator.id, role.value) for role in creator.roles],
                )
                cursor.execute(
                    "INSERT INTO membership_periods (id,membership_id,joined_at) "
                    "VALUES (%s,%s,CURRENT_TIMESTAMP)",
                    (uuid4(), creator.id),
                )
                cursor.executemany(
                    "INSERT INTO categories (id,ledger_id,type,enabled,name) "
                    "VALUES (%s,%s,%s,%s,%s)",
                    [
                        (item.id, ledger.id, item.type.value, item.enabled, item.name)
                        for item in ledger.categories
                    ],
                )
            operation_id = uuid4()
            snapshot = {
                "id": str(ledger.id),
                "name": ledger.name,
                "purpose": ledger.purpose,
                "currency": ledger.currency,
                "status": ledger.status.value,
                "membership_id": str(creator.id),
                "roles": sorted(role.value for role in creator.roles),
                "categories": [
                    {"id": str(item.id), "name": item.name} for item in ledger.categories
                ],
            }
            connection.execute(
                "INSERT INTO audit_logs "
                "(id,ledger_id,actor_user_id,actor_membership_id,action,after_json) "
                "VALUES (%s,%s,%s,%s,'CREATE_LEDGER',%s)",
                (operation_id, ledger.id, principal.user_id, creator.id, Jsonb(snapshot)),
            )
            connection.execute(
                "INSERT INTO ledger_creation_requests (user_id,key,command,ledger_id,operation_id) "
                "VALUES (%s,%s,%s,%s,%s)",
                (principal.user_id, key, Jsonb(command), ledger.id, operation_id),
            )
            return self._detail(connection, principal.user_id, ledger.id), operation_id

    def list(self, caller: SessionAuth) -> list[LedgerSummary]:
        with read_connection(self._dsn) as connection:
            principal = self._auth.session_in(connection, caller.token)
            with connection.cursor(row_factory=dict_row) as cursor:
                cursor.execute(
                    _SUMMARY_QUERY + " ORDER BY l.created_at DESC NULLS LAST,l.id",
                    (principal.user_id,),
                )
                return [self._summary(row) for row in cursor]

    def get(self, caller: SessionAuth, ledger_id: UUID) -> LedgerSummary:
        with read_connection(self._dsn) as connection:
            principal = self._auth.session_in(connection, caller.token)
            return self._detail(connection, principal.user_id, ledger_id)

    @classmethod
    def _detail(cls, connection: Connection, user_id: UUID, ledger_id: UUID) -> LedgerSummary:
        with connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(_SUMMARY_QUERY + " AND l.id=%s", (user_id, ledger_id))
            row = cursor.fetchone()
        if row is None:
            raise LedgerUnavailable("账本不存在或不可访问")
        return cls._summary(row)

    @staticmethod
    def _summary(row: dict) -> LedgerSummary:
        row["roles"] = tuple(row["roles"])
        return LedgerSummary(**row)
