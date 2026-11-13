"""Correction requests use existing transaction input, session and idempotency contracts."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.api.session import ReadCall, WriteCall, auth_store, session_token, verify_csrf
from app.api.transactions import ReasonInput, RevisionInput, TransactionInput
from app.application.auth import AuthenticationError, PasswordChangeRequired
from app.domain.changes import ChangeConflict
from app.storage.changes import ChangeDraft, ChangeListQuery, PostgresChanges
from app.storage.ledgers import LedgerUnavailable
from app.storage.repository import RequestKeyConflict, RevisionConflict

router = APIRouter(prefix="/api/ledgers/{ledger_id}", tags=["corrections"])


def store(request: Request):
    if request.app.state.changes is None:
        raise HTTPException(503, {"code": "DATABASE_NOT_CONFIGURED", "message": "数据库尚未配置"})
    try:
        yield request.app.state.changes
    except (AuthenticationError, PasswordChangeRequired):
        raise
    except LedgerUnavailable as error:
        raise HTTPException(404, {"code": "NOT_FOUND", "message": str(error)}) from None
    except RequestKeyConflict as error:
        raise HTTPException(409, {"code": "IDEMPOTENCY_CONFLICT", "message": str(error)}) from None
    except RevisionConflict as error:
        raise HTTPException(409, {"code": "REVISION_CONFLICT", "message": str(error)}) from None
    except ChangeConflict as error:
        raise HTTPException(409, {"code": "STATE_CONFLICT", "message": str(error)}) from None
    except PermissionError as error:
        raise HTTPException(403, {"code": "FORBIDDEN", "message": str(error)}) from None
    except ValueError as error:
        raise HTTPException(422, {"code": "INVALID_CORRECTION", "message": str(error)}) from None


Store = Annotated[PostgresChanges, Depends(store)]
Key = Annotated[UUID, Header(alias="Idempotency-Key")]


def read_call(request: Request, service: Store) -> ReadCall[PostgresChanges]:
    return ReadCall(request, service)


def write_call(request: Request, service: Store, key: Key) -> WriteCall[PostgresChanges]:
    return WriteCall(request, service, key)


Read = Annotated[ReadCall[PostgresChanges], Depends(read_call)]
Write = Annotated[WriteCall[PostgresChanges], Depends(write_call)]


class RefundInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    amount_cents: int = Field(strict=True, ge=1, le=9_999_999)
    received_by_membership_id: UUID
    agreement: str = Field(min_length=1, max_length=200)


class PurposeInput(RevisionInput):
    reason: str = Field(min_length=1, max_length=200)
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


class ChangeQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    view: Literal["all", "mine", "pending"] = "all"
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)
    transaction_id: UUID | None = None


def write(call: WriteCall[PostgresChanges], ledger_id, action, body, **target):
    request = call.request
    verify_csrf(request, auth_store(request))
    data = body.model_dump(mode="json")
    if "base_version_id" in data:
        data["base_version_id"] = body.base_version_id
    if "proposed" in data:
        data["data"] = data.pop("proposed")
    return call.service.execute(
        session_token(request),
        ledger_id,
        call.key,
        ChangeDraft(action=action, **target, **data),
    )


@router.post("/transactions/{transaction_id}/change-requests", status_code=201)
def create(
    ledger_id: UUID,
    transaction_id: UUID,
    body: CreateInput,
    call: Write,
):
    return write(call, ledger_id, "CREATE", body, transaction_id=transaction_id)


@router.patch("/change-requests/{request_id}")
def edit(
    ledger_id: UUID,
    request_id: UUID,
    body: ProposalInput,
    call: Write,
):
    return write(call, ledger_id, "EDIT", body, request_id=request_id)


@router.post("/change-requests/{request_id}/approve")
def approve(
    ledger_id: UUID,
    request_id: UUID,
    body: RevisionInput,
    call: Write,
):
    return write(call, ledger_id, "APPROVE", body, request_id=request_id)


@router.post("/change-requests/{request_id}/reject")
def reject(ledger_id: UUID, request_id: UUID, body: ReasonInput, call: Write):
    return write(call, ledger_id, "REJECT", body, request_id=request_id)


@router.post("/change-requests/{request_id}/withdraw")
def withdraw(
    ledger_id: UUID,
    request_id: UUID,
    body: RevisionInput,
    call: Write,
):
    return write(call, ledger_id, "WITHDRAW", body, request_id=request_id)


@router.get("/change-requests/{request_id}")
def detail(ledger_id: UUID, request_id: UUID, call: Read):
    return call.service.get(session_token(call.request), ledger_id, request_id)


@router.get("/change-requests")
def listing(
    ledger_id: UUID,
    call: Read,
    query: Annotated[ChangeQuery, Query()],
):
    return call.service.list(
        session_token(call.request),
        ledger_id,
        ChangeListQuery(query.view, query.offset, query.limit, query.transaction_id),
    )
