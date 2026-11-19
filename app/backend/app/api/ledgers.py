"""A small ledger API: create, list current memberships, and read private metadata."""

from dataclasses import asdict
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field

from app.api.session import IdempotencyKey, ReadCaller, WriteCaller, service_dep
from app.domain.limits import MAX_NAME_CHARS, MAX_PURPOSE_CHARS
from app.storage.ledgers import PostgresLedgers

router = APIRouter(prefix="/api/ledgers", tags=["ledgers"])

Store = Annotated[PostgresLedgers, Depends(service_dep("ledgers", "INVALID_LEDGER"))]


class CreateLedgerInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=MAX_NAME_CHARS)
    purpose: str = Field(default="", max_length=MAX_PURPOSE_CHARS)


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


@router.post("", response_model=LedgerCreated, status_code=201)
def create(
    body: CreateLedgerInput,
    response: Response,
    caller: WriteCaller,
    idempotency_key: IdempotencyKey,
    service: Store,
) -> LedgerCreated:
    ledger, operation_id = service.create(caller, idempotency_key, body.name, body.purpose)
    response.headers["Location"] = f"/api/ledgers/{ledger.id}"
    return LedgerCreated(**asdict(ledger), operation_id=operation_id)


@router.get("", response_model=list[LedgerInfo])
def list_ledgers(caller: ReadCaller, service: Store) -> list[LedgerInfo]:
    return [LedgerInfo(**asdict(item)) for item in service.list(caller)]


@router.get("/{ledger_id}", response_model=LedgerInfo)
def detail(ledger_id: UUID, caller: ReadCaller, service: Store) -> LedgerInfo:
    return LedgerInfo(**asdict(service.get(caller, ledger_id)))
