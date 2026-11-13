"""Offline repayment endpoints; only the actual parties may change a repayment."""

import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.session import ReadCall, WriteCall, auth_store, session_token, verify_csrf
from app.application.auth import AuthenticationError, PasswordChangeRequired
from app.domain.repayments import SettlementConflict
from app.storage.ledgers import LedgerUnavailable
from app.storage.repository import RequestKeyConflict, RevisionConflict
from app.storage.settlement import PostgresSettlement, RepaymentDraft

router = APIRouter(prefix="/api/ledgers/{ledger_id}", tags=["settlement"])


def store(request: Request):
    if request.app.state.settlement is None:
        raise HTTPException(503, {"code": "DATABASE_NOT_CONFIGURED", "message": "数据库尚未配置"})
    try:
        yield request.app.state.settlement
    except (AuthenticationError, PasswordChangeRequired):
        raise
    except LedgerUnavailable as error:
        raise HTTPException(404, {"code": "NOT_FOUND", "message": str(error)}) from None
    except RequestKeyConflict as error:
        raise HTTPException(409, {"code": "IDEMPOTENCY_CONFLICT", "message": str(error)}) from None
    except RevisionConflict as error:
        raise HTTPException(409, {"code": "REVISION_CONFLICT", "message": str(error)}) from None
    except SettlementConflict as error:
        raise HTTPException(409, {"code": "STATE_CONFLICT", "message": str(error)}) from None
    except PermissionError as error:
        raise HTTPException(403, {"code": "FORBIDDEN", "message": str(error)}) from None
    except ValueError as error:
        raise HTTPException(422, {"code": "INVALID_REPAYMENT", "message": str(error)}) from None


Store = Annotated[PostgresSettlement, Depends(store)]
Key = Annotated[UUID, Header(alias="Idempotency-Key")]


def read_call(request: Request, service: Store) -> ReadCall[PostgresSettlement]:
    return ReadCall(request, service)


def write_call(request: Request, service: Store, key: Key) -> WriteCall[PostgresSettlement]:
    return WriteCall(request, service, key)


Read = Annotated[ReadCall[PostgresSettlement], Depends(read_call)]
Write = Annotated[WriteCall[PostgresSettlement], Depends(write_call)]


class RepaymentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    payee_id: UUID
    amount_cents: int = Field(strict=True, gt=0)

    @field_validator("amount_cents", mode="before")
    @classmethod
    def exact_cents(cls, value):
        # Decimal integer strings preserve amounts beyond JavaScript's exact integer range.
        if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]*", value):
            return int(value)
        return value


class RevisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(strict=True, ge=1)


class RejectInput(RevisionInput):
    reason: str = Field(min_length=1, max_length=200)


class RepaymentQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    view: Literal["all", "incoming", "outgoing", "pending"] = "all"
    offset: int = Field(default=0, ge=0)
    limit: int = Field(default=50, ge=1, le=100)


def write(call: WriteCall[PostgresSettlement], ledger_id: UUID, draft: RepaymentDraft):
    verify_csrf(call.request, auth_store(call.request))
    return call.service.execute(session_token(call.request), ledger_id, call.key, draft)


@router.get("/settlement")
def summary(ledger_id: UUID, call: Read):
    return call.service.summary(session_token(call.request), ledger_id)


@router.get("/repayments")
def listing(
    ledger_id: UUID,
    call: Read,
    query: Annotated[RepaymentQuery, Query()],
):
    return call.service.list(
        session_token(call.request), ledger_id, query.view, query.offset, query.limit
    )


@router.get("/repayments/{repayment_id}")
def detail(ledger_id: UUID, repayment_id: UUID, call: Read):
    return call.service.get(session_token(call.request), ledger_id, repayment_id)


@router.post("/repayments", status_code=201)
def create(ledger_id: UUID, body: RepaymentInput, call: Write):
    return write(
        call,
        ledger_id,
        RepaymentDraft(
            action="CREATE",
            payee_id=body.payee_id,
            amount_cents=body.amount_cents,
        ),
    )


@router.post("/repayments/{repayment_id}/confirm")
def confirm(
    ledger_id: UUID,
    repayment_id: UUID,
    body: RevisionInput,
    call: Write,
):
    return write(
        call,
        ledger_id,
        RepaymentDraft(
            action="CONFIRM",
            repayment_id=repayment_id,
            expected_revision=body.expected_revision,
        ),
    )


@router.post("/repayments/{repayment_id}/reject")
def reject(
    ledger_id: UUID,
    repayment_id: UUID,
    body: RejectInput,
    call: Write,
):
    return write(
        call,
        ledger_id,
        RepaymentDraft(
            action="REJECT",
            repayment_id=repayment_id,
            expected_revision=body.expected_revision,
            reason=body.reason,
        ),
    )


@router.post("/repayments/{repayment_id}/cancel")
def cancel(
    ledger_id: UUID,
    repayment_id: UUID,
    body: RevisionInput,
    call: Write,
):
    return write(
        call,
        ledger_id,
        RepaymentDraft(
            action="CANCEL",
            repayment_id=repayment_id,
            expected_revision=body.expected_revision,
        ),
    )
