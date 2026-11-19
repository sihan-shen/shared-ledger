"""HTTP adaptation for the member workflow; invitation secrets travel only in bodies."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.api.session import ReadCaller, WriteCall, WriteCaller, service_dep
from app.domain.invitations import InvitationUnavailable
from app.domain.ledgers import MembershipRole
from app.domain.limits import MAX_ROLES_PER_MEMBER, TOKEN_CHARS
from app.storage.members import PostgresMembers

router = APIRouter(prefix="/api", tags=["members"])

Store = Annotated[
    PostgresMembers,
    Depends(
        service_dep(
            "members",
            "INVALID_MEMBERSHIP",
            conflict_types=(InvitationUnavailable,),
            revision_code="CONFLICT",
            conflict_code="CONFLICT",
        )
    ),
]


class RolesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    roles: list[MembershipRole] = Field(min_length=1, max_length=MAX_ROLES_PER_MEMBER)
    expected_revision: int = Field(strict=True, ge=1)


class InvitationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: SecretStr = Field(min_length=TOKEN_CHARS, max_length=TOKEN_CHARS, repr=False)


@router.get("/ledgers/{ledger_id}/members")
def members(ledger_id: UUID, caller: ReadCaller, service: Store):
    return service.members(caller, ledger_id)


@router.get("/ledgers/{ledger_id}/categories")
def categories(ledger_id: UUID, caller: ReadCaller, service: Store):
    return service.categories(caller, ledger_id)


@router.put(
    "/ledgers/{ledger_id}/members/{member_id}/roles", status_code=204, response_class=Response
)
def roles(
    ledger_id: UUID,
    member_id: UUID,
    body: RolesInput,
    caller: WriteCaller,
    service: Store,
):
    service.change_roles(
        caller, ledger_id, member_id, body.expected_revision, frozenset(body.roles)
    )


@router.get("/ledgers/{ledger_id}/invitations")
def invitations(ledger_id: UUID, caller: ReadCaller, service: Store):
    return service.invitations(caller, ledger_id)


@router.post("/ledgers/{ledger_id}/invitations", status_code=201)
def create(req: WriteCall, service: Store):
    return service.create_invitation(req)


@router.post(
    "/ledgers/{ledger_id}/invitations/{invitation_id}/revoke",
    status_code=204,
    response_class=Response,
)
def revoke(ledger_id: UUID, invitation_id: UUID, caller: WriteCaller, service: Store):
    service.revoke(caller, ledger_id, invitation_id)


@router.post("/invitations/inspect")
def inspect(body: InvitationInput, caller: WriteCaller, service: Store):
    return service.inspect(caller, body.token.get_secret_value())


@router.post("/invitations/accept")
def accept(body: InvitationInput, caller: WriteCaller, service: Store):
    return service.accept(caller, body.token.get_secret_value())
