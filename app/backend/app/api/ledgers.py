"""A small ledger API: create, list current memberships, and read private metadata."""

from dataclasses import asdict
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.session import auth_store, session_token, verify_csrf
from app.storage.ledgers import LedgerCreationConflict, LedgerUnavailable, PostgresLedgers

router = APIRouter(prefix="/api/ledgers", tags=["ledgers"])


class CreateLedgerInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    purpose: str = Field(default="", max_length=200)


class LedgerInfo(BaseModel):
    id: UUID
    name: str
    purpose: str
    currency: Literal["CNY"]
    status: str
    membership_id: UUID
    roles: list[str]


class LedgerCreated(LedgerInfo):
    operation_id: UUID


def _store(request: Request) -> PostgresLedgers:
    if request.app.state.ledgers is None:
        raise HTTPException(503, {"code": "DATABASE_NOT_CONFIGURED", "message": "数据库尚未配置"})
    return request.app.state.ledgers


@router.post("", response_model=LedgerCreated, status_code=201)
def create(
    body: CreateLedgerInput,
    request: Request,
    response: Response,
    idempotency_key: Annotated[UUID, Header(alias="Idempotency-Key")],
) -> LedgerCreated:
    verify_csrf(request, auth_store(request))
    try:
        ledger, operation_id = _store(request).create(
            session_token(request),
            idempotency_key,
            body.name,
            body.purpose,
        )
    except LedgerCreationConflict as error:
        raise HTTPException(409, {"code": "IDEMPOTENCY_CONFLICT", "message": str(error)}) from None
    except LedgerUnavailable:
        raise HTTPException(404, {"code": "NOT_FOUND", "message": "账本不存在或不可访问"}) from None
    except ValueError as error:
        raise HTTPException(422, {"code": "INVALID_LEDGER", "message": str(error)}) from None
    response.headers["Location"] = f"/api/ledgers/{ledger.id}"
    return LedgerCreated(**asdict(ledger), operation_id=operation_id)


@router.get("", response_model=list[LedgerInfo])
def list_ledgers(request: Request) -> list[LedgerInfo]:
    return [LedgerInfo(**asdict(item)) for item in _store(request).list(session_token(request))]


@router.get("/{ledger_id}", response_model=LedgerInfo)
def detail(ledger_id: UUID, request: Request) -> LedgerInfo:
    try:
        return LedgerInfo(**asdict(_store(request).get(session_token(request), ledger_id)))
    except LedgerUnavailable:
        raise HTTPException(404, {"code": "NOT_FOUND", "message": "账本不存在或不可访问"}) from None
