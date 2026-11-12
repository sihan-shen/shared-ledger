"""Expense/income entry, independent review and effective figures."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.session import auth_store, session_token, verify_csrf
from app.application.auth import AuthenticationError, PasswordChangeRequired
from app.storage.ledgers import LedgerUnavailable
from app.storage.repository import RequestKeyConflict, RevisionConflict
from app.storage.transactions import PostgresTransactions

router = APIRouter(prefix="/api/ledgers/{ledger_id}", tags=["transactions"])


def store(request: Request):
    if request.app.state.transactions is None:
        raise HTTPException(503, {"code": "DATABASE_NOT_CONFIGURED", "message": "数据库尚未配置"})
    try:
        yield request.app.state.transactions
    except (AuthenticationError, PasswordChangeRequired):
        raise
    except LedgerUnavailable as error:
        raise HTTPException(404, {"code": "NOT_FOUND", "message": str(error)}) from None
    except RequestKeyConflict as error:
        raise HTTPException(409, {"code": "IDEMPOTENCY_CONFLICT", "message": str(error)}) from None
    except RevisionConflict as error:
        raise HTTPException(409, {"code": "REVISION_CONFLICT", "message": str(error)}) from None
    except PermissionError as error:
        raise HTTPException(403, {"code": "FORBIDDEN", "message": str(error)}) from None
    except ValueError as error:
        raise HTTPException(422, {"code": "INVALID_TRANSACTION", "message": str(error)}) from None


Store = Annotated[PostgresTransactions, Depends(store)]
Key = Annotated[UUID, Header(alias="Idempotency-Key")]


class ShareInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    membership_id: UUID
    amount_cents: int | None = Field(default=None, strict=True, ge=0)


class TransactionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["EXPENSE", "INCOME"] = "EXPENSE"
    amount_cents: int = Field(strict=True, ge=1, le=9_999_999)
    occurred_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    category_id: UUID
    cash_actor_membership_id: UUID
    note: str = Field(default="", max_length=200)
    allocation_mode: Literal["EQUAL", "SPECIFIED"]
    shares: list[ShareInput] = Field(min_length=1)


class RevisionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(strict=True, ge=1)


class EditInput(TransactionInput, RevisionInput):
    pass


class ReasonInput(RevisionInput):
    reason: str = Field(min_length=1, max_length=200)


def write(request, service, ledger_id, key, action, **kwargs):
    verify_csrf(request, auth_store(request))
    return service.execute(session_token(request), ledger_id, key, action, **kwargs)


@router.post("/transactions", status_code=201)
def create(ledger_id: UUID, body: TransactionInput, request: Request, service: Store, key: Key):
    return write(
        request, service, ledger_id, key, "CREATE_DRAFT", data=body.model_dump(mode="json")
    )


@router.patch("/transactions/{version_id}")
def edit(
    ledger_id: UUID, version_id: UUID, body: EditInput, request: Request, service: Store, key: Key
):
    return write(
        request,
        service,
        ledger_id,
        key,
        "EDIT",
        version_id=version_id,
        data=body.model_dump(mode="json", exclude={"expected_revision"}),
        expected_revision=body.expected_revision,
    )


@router.post("/transactions/{version_id}/submit")
def submit(
    ledger_id: UUID,
    version_id: UUID,
    body: RevisionInput,
    request: Request,
    service: Store,
    key: Key,
):
    return write(
        request,
        service,
        ledger_id,
        key,
        "SUBMIT",
        version_id=version_id,
        expected_revision=body.expected_revision,
    )


@router.post("/transactions/{version_id}/withdraw")
def withdraw(
    ledger_id: UUID, version_id: UUID, body: ReasonInput, request: Request, service: Store, key: Key
):
    return write(
        request, service, ledger_id, key, "WITHDRAW", version_id=version_id, **body.model_dump()
    )


@router.post("/transactions/{version_id}/approve")
def approve(
    ledger_id: UUID,
    version_id: UUID,
    body: RevisionInput,
    request: Request,
    service: Store,
    key: Key,
):
    return write(
        request,
        service,
        ledger_id,
        key,
        "APPROVE",
        version_id=version_id,
        expected_revision=body.expected_revision,
    )


@router.post("/transactions/{version_id}/reject")
def reject(
    ledger_id: UUID, version_id: UUID, body: ReasonInput, request: Request, service: Store, key: Key
):
    return write(
        request, service, ledger_id, key, "REJECT", version_id=version_id, **body.model_dump()
    )


@router.get("/transactions")
def listing(
    ledger_id: UUID,
    request: Request,
    service: Store,
    view: Literal["approved", "mine", "pending", "all"] = "approved",
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
):
    return service.list(session_token(request), ledger_id, view, offset, limit)


@router.get("/transactions/{version_id}")
def detail(ledger_id: UUID, version_id: UUID, request: Request, service: Store):
    return service.get(session_token(request), ledger_id, version_id)


@router.post("/transactions/{version_id}/void")
def void(
    ledger_id: UUID, version_id: UUID, body: ReasonInput, request: Request, service: Store, key: Key
):
    return write(
        request, service, ledger_id, key, "VOID", version_id=version_id, **body.model_dump()
    )


@router.get("/figures")
def figures(ledger_id: UUID, request: Request, service: Store):
    return service.figures(session_token(request), ledger_id)


@router.get("/transactions/{version_id}/versions")
def history(ledger_id: UUID, version_id: UUID, request: Request, service: Store):
    return service.history(session_token(request), ledger_id, version_id)
