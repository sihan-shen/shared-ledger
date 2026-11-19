"""Correction requests use existing transaction input, session and idempotency contracts."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field, model_validator

from app.api.session import (
    PaginationQuery,
    ReadCaller,
    ReasonInput,
    RevisionInput,
    WriteCall,
    service_dep,
)
from app.api.transactions import TransactionInput
from app.domain.changes import ChangeConflict
from app.domain.limits import MAX_REASON_CHARS, MAX_TRANSACTION_CENTS
from app.storage.changes import PostgresChanges
from app.storage.repository import Page

router = APIRouter(prefix="/api/ledgers/{ledger_id}", tags=["corrections"])

Store = Annotated[
    PostgresChanges,
    Depends(service_dep("changes", "INVALID_CORRECTION", conflict_types=(ChangeConflict,))),
]


class RefundInput(BaseModel):
    model_config = RevisionInput.model_config
    amount_cents: int = Field(strict=True, ge=1, le=MAX_TRANSACTION_CENTS)
    received_by_membership_id: UUID
    agreement: str = Field(min_length=1, max_length=MAX_REASON_CHARS)


class PurposeInput(RevisionInput):
    reason: str = Field(min_length=1, max_length=MAX_REASON_CHARS)
    purpose: Literal["GENERAL", "REFUND"] = "GENERAL"
    refund_metadata: RefundInput | None = None

    @model_validator(mode="after")
    def refund_matches_purpose(self):
        if (self.purpose == "REFUND") != (self.refund_metadata is not None):
            raise ValueError("退款用途必须填写完整资料，普通申请不能附退款资料")
        return self


class ProposalInput(PurposeInput):
    proposed: TransactionInput


class CreateInput(PurposeInput):
    base_version_id: UUID
    kind: Literal["CORRECTION", "VOID"] = "CORRECTION"
    proposed: TransactionInput | None = None

    @model_validator(mode="after")
    def proposal_matches_kind(self):
        if (self.kind == "CORRECTION") != (self.proposed is not None):
            raise ValueError("更正须完整提案，作废不能附修改内容")
        return self


class ChangeQuery(PaginationQuery):
    view: Literal["all", "mine", "pending"] = "all"
    transaction_id: UUID | None = None


@router.post("/transactions/{transaction_id}/change-requests", status_code=201)
def create(transaction_id: UUID, body: CreateInput, req: WriteCall, service: Store):
    return service.create(req, transaction_id, body.model_dump(mode="json"))


@router.patch("/change-requests/{request_id}")
def edit(request_id: UUID, body: ProposalInput, req: WriteCall, service: Store):
    return service.edit(req, request_id, body.model_dump(mode="json"))


@router.post("/change-requests/{request_id}/approve")
def approve(request_id: UUID, body: RevisionInput, req: WriteCall, service: Store):
    return service.approve(req, request_id, body.expected_revision)


@router.post("/change-requests/{request_id}/reject")
def reject(request_id: UUID, body: ReasonInput, req: WriteCall, service: Store):
    return service.reject(req, request_id, body.expected_revision, body.reason)


@router.post("/change-requests/{request_id}/withdraw")
def withdraw(request_id: UUID, body: RevisionInput, req: WriteCall, service: Store):
    return service.withdraw(req, request_id, body.expected_revision)


@router.get("/change-requests/{request_id}")
def detail(ledger_id: UUID, request_id: UUID, caller: ReadCaller, service: Store):
    return service.get(caller, ledger_id, request_id)


@router.get("/change-requests")
def listing(
    ledger_id: UUID,
    caller: ReadCaller,
    service: Store,
    query: Annotated[ChangeQuery, Query()],
):
    return service.list(
        caller,
        ledger_id,
        view=query.view,
        transaction_id=query.transaction_id,
        page=Page(query.offset, query.limit),
    )
