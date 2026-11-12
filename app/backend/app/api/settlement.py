"""Offline repayment endpoints; only the actual parties may change a repayment."""

import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.api.session import auth_store, session_token, verify_csrf
from app.application.auth import AuthenticationError, PasswordChangeRequired
from app.domain.repayments import SettlementConflict
from app.storage.ledgers import LedgerUnavailable
from app.storage.repository import RequestKeyConflict, RevisionConflict
from app.storage.settlement import PostgresSettlement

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


def write(request, service, ledger_id, key, action, **kwargs):
    verify_csrf(request, auth_store(request))
    return service.execute(session_token(request), ledger_id, key, action, **kwargs)


@router.get("/settlement")
def summary(ledger_id: UUID, request: Request, service: Store):
    return service.summary(session_token(request), ledger_id)


@router.get("/repayments")
def listing(
    ledger_id: UUID,
    request: Request,
    service: Store,
    view: Literal["all", "incoming", "outgoing", "pending"] = "all",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    return service.list(session_token(request), ledger_id, view, offset, limit)


@router.get("/repayments/{repayment_id}")
def detail(ledger_id: UUID, repayment_id: UUID, request: Request, service: Store):
    return service.get(session_token(request), ledger_id, repayment_id)


@router.post("/repayments", status_code=201)
def create(ledger_id: UUID, body: RepaymentInput, request: Request, service: Store, key: Key):
    return write(request, service, ledger_id, key, "CREATE", **body.model_dump())


@router.post("/repayments/{repayment_id}/confirm")
def confirm(
    ledger_id: UUID,
    repayment_id: UUID,
    body: RevisionInput,
    request: Request,
    service: Store,
    key: Key,
):
    return write(
        request, service, ledger_id, key, "CONFIRM", repayment_id=repayment_id, **body.model_dump()
    )


@router.post("/repayments/{repayment_id}/reject")
def reject(
    ledger_id: UUID,
    repayment_id: UUID,
    body: RejectInput,
    request: Request,
    service: Store,
    key: Key,
):
    return write(
        request, service, ledger_id, key, "REJECT", repayment_id=repayment_id, **body.model_dump()
    )


@router.post("/repayments/{repayment_id}/cancel")
def cancel(
    ledger_id: UUID,
    repayment_id: UUID,
    body: RevisionInput,
    request: Request,
    service: Store,
    key: Key,
):
    return write(
        request, service, ledger_id, key, "CANCEL", repayment_id=repayment_id, **body.model_dump()
    )
