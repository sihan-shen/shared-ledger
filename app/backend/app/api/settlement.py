"""Offline repayment endpoints; only the actual parties may change a repayment."""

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
from app.domain.repayments import SettlementConflict
from app.storage.repository import Page
from app.storage.settlement import PostgresSettlement

router = APIRouter(prefix="/api/ledgers/{ledger_id}", tags=["settlement"])

Store = Annotated[
    PostgresSettlement,
    Depends(service_dep("settlement", "INVALID_REPAYMENT", conflict_types=(SettlementConflict,))),
]


class RepaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payee_id: UUID
    amount_cents: int = Field(strict=True, gt=0, le=9_999_999_999)


class RepaymentQuery(PaginationQuery):
    view: Literal["all", "incoming", "outgoing", "pending"] = "all"


@router.get("/settlement")
def summary(ledger_id: UUID, caller: ReadCaller, service: Store):
    return service.summary(caller, ledger_id)


@router.get("/repayments")
def listing(
    ledger_id: UUID,
    caller: ReadCaller,
    service: Store,
    query: Annotated[RepaymentQuery, Query()],
):
    return service.list(caller, ledger_id, query.view, Page(query.offset, query.limit))


@router.get("/repayments/{repayment_id}")
def detail(ledger_id: UUID, repayment_id: UUID, caller: ReadCaller, service: Store):
    return service.get(caller, ledger_id, repayment_id)


@router.post("/repayments", status_code=201)
def create(body: RepaymentInput, req: WriteCall, service: Store):
    return service.create(req, body.payee_id, body.amount_cents)


@router.post("/repayments/{repayment_id}/confirm")
def confirm(repayment_id: UUID, body: RevisionInput, req: WriteCall, service: Store):
    return service.confirm(req, repayment_id, body.expected_revision)


@router.post("/repayments/{repayment_id}/reject")
def reject(repayment_id: UUID, body: ReasonInput, req: WriteCall, service: Store):
    return service.reject(req, repayment_id, body.expected_revision, body.reason)


@router.post("/repayments/{repayment_id}/cancel")
def cancel(repayment_id: UUID, body: RevisionInput, req: WriteCall, service: Store):
    return service.cancel(req, repayment_id, body.expected_revision)
