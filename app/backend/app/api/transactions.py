"""Expense/income entry, independent review and effective figures."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, ConfigDict, Field

from app.api.session import (
    PaginationQuery,
    ReadCaller,
    ReasonInput,
    RevisionInput,
    WriteCall,
    service_dep,
)
from app.domain.limits import MAX_NOTE_CHARS, MAX_TRANSACTION_CENTS
from app.storage.repository import Page
from app.storage.transactions import PostgresTransactions

router = APIRouter(prefix="/api/ledgers/{ledger_id}", tags=["transactions"])

Store = Annotated[PostgresTransactions, Depends(service_dep("transactions", "INVALID_TRANSACTION"))]


class ShareInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    membership_id: UUID
    amount_cents: int | None = Field(default=None, strict=True, ge=0)


class TransactionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["EXPENSE", "INCOME"] = "EXPENSE"
    amount_cents: int = Field(strict=True, ge=1, le=MAX_TRANSACTION_CENTS)
    occurred_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    category_id: UUID
    cash_actor_membership_id: UUID
    note: str = Field(default="", max_length=MAX_NOTE_CHARS)
    allocation_mode: Literal["EQUAL", "SPECIFIED"]
    shares: list[ShareInput] = Field(min_length=1)


class EditInput(TransactionInput, RevisionInput):
    pass


class TransactionQuery(PaginationQuery):
    view: Literal["approved", "mine", "pending", "all"] = "approved"


@router.post("/transactions", status_code=201)
def create(body: TransactionInput, req: WriteCall, service: Store):
    return service.create_draft(req, body.model_dump(mode="json"))


@router.patch("/transactions/{version_id}")
def edit(version_id: UUID, body: EditInput, req: WriteCall, service: Store):
    return service.edit(
        req,
        version_id,
        body.model_dump(mode="json", exclude={"expected_revision"}),
        body.expected_revision,
    )


@router.post("/transactions/{version_id}/submit")
def submit(version_id: UUID, body: RevisionInput, req: WriteCall, service: Store):
    return service.submit(req, version_id, body.expected_revision)


@router.post("/transactions/{version_id}/withdraw")
def withdraw(version_id: UUID, body: ReasonInput, req: WriteCall, service: Store):
    return service.withdraw(req, version_id, body.expected_revision, body.reason)


@router.post("/transactions/{version_id}/approve")
def approve(version_id: UUID, body: RevisionInput, req: WriteCall, service: Store):
    return service.approve(req, version_id, body.expected_revision)


@router.post("/transactions/{version_id}/reject")
def reject(version_id: UUID, body: ReasonInput, req: WriteCall, service: Store):
    return service.reject(req, version_id, body.expected_revision, body.reason)


@router.get("/transactions")
def listing(
    ledger_id: UUID,
    caller: ReadCaller,
    service: Store,
    query: Annotated[TransactionQuery, Query()],
):
    return service.list(caller, ledger_id, query.view, Page(query.offset, query.limit))


@router.get("/transactions/{version_id}")
def detail(ledger_id: UUID, version_id: UUID, caller: ReadCaller, service: Store):
    return service.get(caller, ledger_id, version_id)


@router.post("/transactions/{version_id}/void")
def void(version_id: UUID, body: ReasonInput, req: WriteCall, service: Store):
    return service.void(req, version_id, body.expected_revision, body.reason)


@router.get("/figures")
def figures(ledger_id: UUID, caller: ReadCaller, service: Store):
    return service.figures(caller, ledger_id)


@router.get("/transactions/{version_id}/versions")
def history(ledger_id: UUID, version_id: UUID, caller: ReadCaller, service: Store):
    return service.history(caller, ledger_id, version_id)
