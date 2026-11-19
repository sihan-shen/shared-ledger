"""Composition root: wire FastAPI routes and exception handlers without coupling domain objects."""

import os
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.auth import router as auth_router
from app.api.changes import router as change_router
from app.api.ledgers import router as ledger_router
from app.api.members import router as member_router
from app.api.settlement import router as settlement_router
from app.api.transactions import router as transaction_router
from app.application.auth import AuthenticationError, CsrfError, PasswordChangeRequired
from app.storage.auth import PostgresAuth
from app.storage.changes import PostgresChanges
from app.storage.ledgers import PostgresLedgers
from app.storage.members import PostgresMembers
from app.storage.settlement import PostgresSettlement
from app.storage.transactions import PostgresTransactions


def create_app(*, origin: str | None = None) -> FastAPI:
    app = FastAPI(
        title="多人共享记账系统 API",
        version="0.1.0",
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    configured_origin = (origin or os.environ.get("APP_ORIGIN", "http://127.0.0.1:5173")).rstrip(
        "/"
    )
    parsed = urlsplit(configured_origin)
    if (
        parsed.scheme not in ("http", "https")
        or not parsed.netloc
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.username
    ):
        raise ValueError("APP_ORIGIN必须是完整的HTTP或HTTPS来源，不含路径或凭据")
    dsn = os.environ.get("DATABASE_URL")
    auth = PostgresAuth(dsn) if dsn else None
    app.state.app_origin = configured_origin
    app.state.auth = auth
    app.state.ledgers = PostgresLedgers(dsn, auth) if dsn and auth else None
    app.state.members = PostgresMembers(dsn, auth) if dsn and auth else None
    app.state.transactions = PostgresTransactions(dsn, auth) if dsn and auth else None
    app.state.settlement = PostgresSettlement(dsn, auth) if dsn and auth else None
    app.state.changes = PostgresChanges(dsn, auth) if dsn and auth else None
    app.include_router(auth_router)
    app.include_router(ledger_router)
    app.include_router(member_router)
    app.include_router(transaction_router)
    app.include_router(settlement_router)
    app.include_router(change_router)

    @app.exception_handler(AuthenticationError)
    async def authentication_error(_request: Request, _error: AuthenticationError) -> JSONResponse:
        return JSONResponse(
            {"code": "UNAUTHENTICATED", "message": "账号、凭据或会话无效，请核对后重试或稍后再试"},
            status_code=401,
        )

    @app.exception_handler(CsrfError)
    async def csrf_error(_request: Request, error: CsrfError) -> JSONResponse:
        return JSONResponse({"code": "INVALID_CSRF", "message": str(error)}, status_code=403)

    @app.exception_handler(PasswordChangeRequired)
    async def password_required(_request: Request, _error: PasswordChangeRequired) -> JSONResponse:
        return JSONResponse(
            {"code": "PASSWORD_CHANGE_REQUIRED", "message": "请先修改临时密码"},
            status_code=403,
        )

    @app.exception_handler(HTTPException)
    async def http_error(_request: Request, error: HTTPException) -> JSONResponse:
        detail = (
            error.detail
            if isinstance(error.detail, dict)
            else {"code": "HTTP_ERROR", "message": str(error.detail)}
        )
        return JSONResponse(detail, status_code=error.status_code, headers=error.headers)

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_request: Request, _error: RequestValidationError) -> JSONResponse:
        # Default validation responses can echo rejected passwords through their input field.
        return JSONResponse(
            {"code": "INVALID_INPUT", "message": "请求字段不符合要求"}, status_code=422
        )

    @app.middleware("http")
    async def private_cache_control(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith(("/api/auth/", "/api/ledgers", "/api/invitations/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/api/health")
    def health() -> dict[str, str]:
        """Process availability only; database setup is an explicit maintenance command."""
        return {"status": "ok"}

    return app


app = create_app()
