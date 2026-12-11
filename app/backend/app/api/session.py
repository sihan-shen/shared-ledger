"""Cookie, origin, CSRF, service dependency, and shared pagination/revision schemas."""

from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from app.application.auth import AuthenticationError, CsrfError, PasswordChangeRequired
from app.domain.limits import MAX_REASON_CHARS
from app.storage.auth import PostgresAuth
from app.storage.repository import (
    LedgerUnavailable,
    LedgerWrite,
    RequestKeyConflict,
    RevisionConflict,
    SessionAuth,
)

COOKIE_NAME = "ledger_session"

IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]


class RevisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(strict=True, ge=1, le=2_147_483_647)


class ReasonInput(RevisionInput):
    reason: str = Field(min_length=1, max_length=MAX_REASON_CHARS)


class PaginationQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    offset: int = Field(default=0, ge=0, le=2_147_483_647)
    limit: int = Field(default=50, ge=1, le=100)


def auth_store(request: Request) -> PostgresAuth:
    store = request.app.state.auth
    if store is None:
        raise HTTPException(503, {"code": "AUTH_NOT_CONFIGURED", "message": "认证数据库尚未配置"})
    return store


def require_origin(request: Request) -> None:
    if request.headers.get("origin") != request.app.state.app_origin:
        raise HTTPException(403, {"code": "INVALID_ORIGIN", "message": "请求来源无效"})


def session_token(request: Request) -> str:
    return request.cookies.get(COOKIE_NAME, "")


def csrf_token(request: Request) -> str:
    return request.headers.get("x-csrf-token", "")


def read_caller(request: Request) -> SessionAuth:
    return SessionAuth(session_token(request))


def write_caller(request: Request) -> SessionAuth:
    require_origin(request)
    return SessionAuth(session_token(request), csrf_token(request))


def ledger_write(ledger_id: UUID, request: Request, key: IdempotencyKey) -> LedgerWrite:
    return LedgerWrite(write_caller(request), ledger_id, key)


ReadCaller = Annotated[SessionAuth, Depends(read_caller)]
WriteCaller = Annotated[SessionAuth, Depends(write_caller)]
WriteCall = Annotated[LedgerWrite, Depends(ledger_write)]


def service_dep(
    attr: str,
    invalid_code: str,
    *,
    conflict_types: tuple[type[Exception], ...] = (),
    revision_code: str = "REVISION_CONFLICT",
    conflict_code: str = "STATE_CONFLICT",
):
    def dependency(request: Request):
        service = getattr(request.app.state, attr)
        if service is None:
            raise HTTPException(
                503, {"code": "DATABASE_NOT_CONFIGURED", "message": "数据库尚未配置"}
            )
        try:
            yield service
        except (AuthenticationError, PasswordChangeRequired, CsrfError):
            raise
        except LedgerUnavailable as error:
            raise HTTPException(404, {"code": "NOT_FOUND", "message": str(error)}) from None
        except RequestKeyConflict as error:
            raise HTTPException(
                409, {"code": "IDEMPOTENCY_CONFLICT", "message": str(error)}
            ) from None
        except RevisionConflict as error:
            raise HTTPException(409, {"code": revision_code, "message": str(error)}) from None
        except conflict_types as error:
            raise HTTPException(409, {"code": conflict_code, "message": str(error)}) from None
        except PermissionError as error:
            raise HTTPException(403, {"code": "FORBIDDEN", "message": str(error)}) from None
        except ValueError as error:
            raise HTTPException(422, {"code": invalid_code, "message": str(error)}) from None

    return dependency
