"""HTTP adaptation for the member workflow; invitation secrets travel only in bodies."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.api.session import auth_store, session_token, verify_csrf
from app.application.auth import AuthenticationError, PasswordChangeRequired
from app.domain.invitations import InvitationUnavailable
from app.domain.ledgers import MembershipRole
from app.storage.ledgers import LedgerUnavailable
from app.storage.members import PostgresMembers
from app.storage.repository import RevisionConflict

router = APIRouter(prefix="/api", tags=["members"])


def store(request: Request):
    if request.app.state.members is None:
        raise HTTPException(503, {"code": "DATABASE_NOT_CONFIGURED", "message": "数据库尚未配置"})
    try:
        yield request.app.state.members
    except (AuthenticationError, PasswordChangeRequired):
        raise
    except LedgerUnavailable as error:
        raise HTTPException(404, {"code": "NOT_FOUND", "message": str(error)}) from None
    except (RevisionConflict, InvitationUnavailable) as error:
        raise HTTPException(409, {"code": "CONFLICT", "message": str(error)}) from None
    except PermissionError as error:
        raise HTTPException(403, {"code": "FORBIDDEN", "message": str(error)}) from None
    except ValueError as error:
        raise HTTPException(422, {"code": "INVALID_MEMBERSHIP", "message": str(error)}) from None


Store = Annotated[PostgresMembers, Depends(store)]


class RolesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roles: list[MembershipRole] = Field(min_length=1, max_length=3)
    expected_revision: int = Field(strict=True, ge=1)


class InvitationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: SecretStr = Field(min_length=43, max_length=43, repr=False)


@router.get("/ledgers/{ledger_id}/members")
def members(ledger_id: UUID, request: Request, service: Store):
    return service.members(session_token(request), ledger_id)


@router.get("/ledgers/{ledger_id}/categories")
def categories(ledger_id: UUID, request: Request, service: Store):
    return service.categories(session_token(request), ledger_id)


@router.put(
    "/ledgers/{ledger_id}/members/{member_id}/roles", status_code=204, response_class=Response
)
def roles(ledger_id: UUID, member_id: UUID, body: RolesInput, request: Request, service: Store):
    verify_csrf(request, auth_store(request))
    service.change_roles(
        session_token(request), ledger_id, member_id, body.expected_revision, frozenset(body.roles)
    )


@router.get("/ledgers/{ledger_id}/invitations")
def invitations(ledger_id: UUID, request: Request, service: Store):
    return service.invitations(session_token(request), ledger_id)


@router.post("/ledgers/{ledger_id}/invitations", status_code=201)
def create(
    ledger_id: UUID,
    request: Request,
    service: Store,
    key: Annotated[UUID, Header(alias="Idempotency-Key")],
):
    verify_csrf(request, auth_store(request))
    return service.create_invitation(session_token(request), ledger_id, key)


@router.post(
    "/ledgers/{ledger_id}/invitations/{invitation_id}/revoke",
    status_code=204,
    response_class=Response,
)
def revoke(ledger_id: UUID, invitation_id: UUID, request: Request, service: Store):
    verify_csrf(request, auth_store(request))
    service.revoke(session_token(request), ledger_id, invitation_id)


@router.post("/invitations/inspect")
def inspect(body: InvitationInput, request: Request, service: Store):
    verify_csrf(request, auth_store(request))
    return service.inspect(session_token(request), body.token.get_secret_value())


@router.post("/invitations/accept")
def accept(body: InvitationInput, request: Request, service: Store):
    verify_csrf(request, auth_store(request))
    return service.accept(session_token(request), body.token.get_secret_value())
