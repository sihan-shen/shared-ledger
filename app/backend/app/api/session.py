"""Cookie, origin and CSRF adapters shared by HTTP modules."""

import hmac
from dataclasses import dataclass
from uuid import UUID

from fastapi import HTTPException, Request

from app.storage.auth import PostgresAuth

COOKIE_NAME = "ledger_session"


@dataclass(frozen=True, slots=True)
class ReadCall[ServiceT]:
    request: Request
    service: ServiceT


@dataclass(frozen=True, slots=True)
class WriteCall[ServiceT]:
    request: Request
    service: ServiceT
    key: UUID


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


def verify_csrf(request: Request, store: PostgresAuth) -> None:
    require_origin(request)
    principal = store.current_session(session_token(request), allow_restricted=True)
    supplied = request.headers.get("x-csrf-token", "")
    if not hmac.compare_digest(supplied.encode("utf-8"), principal.csrf_token.encode("utf-8")):
        raise HTTPException(403, {"code": "INVALID_CSRF", "message": "请求校验失败"})
