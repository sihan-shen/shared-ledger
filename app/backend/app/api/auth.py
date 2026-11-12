"""The four authentication endpoints; account opening is a local maintenance command."""

from dataclasses import asdict
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.api.session import COOKIE_NAME, auth_store, require_origin, session_token, verify_csrf
from app.storage.auth import SESSION_LIFETIME, SessionPrincipal

router = APIRouter(prefix="/api/auth", tags=["authentication"])


class LoginInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    account: str = Field(min_length=1, max_length=64)
    password: SecretStr = Field(min_length=1, max_length=128, repr=False)


class PasswordInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_password: SecretStr = Field(min_length=1, max_length=128, repr=False)
    new_password: SecretStr = Field(min_length=8, max_length=128, repr=False)


class SessionInfo(BaseModel):
    user_id: UUID
    account: str
    display_name: str
    must_change_password: bool
    csrf_token: str
    expires_at: datetime


def _respond(
    request: Request,
    response: Response,
    token: str,
    principal: SessionPrincipal,
) -> SessionInfo:
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=int(SESSION_LIFETIME.total_seconds()),
        path="/api",
        httponly=True,
        samesite="lax",
        secure=request.app.state.app_origin.startswith("https://"),
    )
    return SessionInfo(**asdict(principal))


@router.post("/login", response_model=SessionInfo)
def login(body: LoginInput, request: Request, response: Response) -> SessionInfo:
    require_origin(request)
    token, principal = auth_store(request).login(body.account, body.password.get_secret_value())
    return _respond(request, response, token, principal)


@router.get("/session", response_model=SessionInfo)
def session(request: Request) -> SessionInfo:
    principal = auth_store(request).current_session(session_token(request), allow_restricted=True)
    return SessionInfo(**asdict(principal))


@router.post("/change-password", response_model=SessionInfo)
def change_password(body: PasswordInput, request: Request, response: Response) -> SessionInfo:
    store = auth_store(request)
    verify_csrf(request, store)
    try:
        token, principal = store.change_password(
            session_token(request),
            body.current_password.get_secret_value(),
            body.new_password.get_secret_value(),
        )
    except ValueError as error:
        raise HTTPException(422, {"code": "INVALID_PASSWORD", "message": str(error)}) from None
    return _respond(request, response, token, principal)


@router.post("/logout", status_code=204, response_class=Response)
def logout(request: Request, response: Response) -> None:
    store = auth_store(request)
    verify_csrf(request, store)
    store.logout(session_token(request))
    response.delete_cookie(
        COOKIE_NAME,
        path="/api",
        httponly=True,
        samesite="lax",
        secure=request.app.state.app_origin.startswith("https://"),
    )
