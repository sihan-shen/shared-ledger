"""First-entry rules, independent of persistence, authentication and accounting adapters."""

from collections.abc import Callable
from uuid import UUID

from app.domain.ledgers import Ledger, Membership, MembershipRole
from app.domain.transactions import TransactionContent, TransactionVersion


class TransactionService:
    """The loader and version objects come from trusted server code, never request payloads.

    user_id must be resolved by authentication before calling this service. Each command
    reloads ledger facts, so a previously granted role is not cached on this service.
    The storage adapter must put loading, mutation and saving in one transaction.
    """

    def __init__(self, load_ledger: Callable[[UUID], Ledger]) -> None:
        self._load_ledger = load_ledger

    def create_draft(
        self, ledger_id: UUID, version_id: UUID, user_id: UUID, content: TransactionContent
    ) -> TransactionVersion:
        ledger, actor = self._context(ledger_id, user_id)
        ledger.validate_content(content)
        return TransactionVersion(version_id, actor.id, content, ledger_id=ledger.id)

    def edit(self, version: TransactionVersion, user_id: UUID, content: TransactionContent) -> None:
        ledger, actor = self._context(version.ledger_id, user_id)
        ledger.validate_content(content)
        version.edit(actor.id, content)

    def submit(self, version: TransactionVersion, user_id: UUID) -> None:
        ledger, actor = self._context(version.ledger_id, user_id)
        ledger.validate_content(version.content)
        version.submit(actor.id)

    def withdraw(self, version: TransactionVersion, user_id: UUID, reason: str) -> None:
        _, actor = self._context(version.ledger_id, user_id)
        version.withdraw(actor.id, reason)

    def approve(self, version: TransactionVersion, user_id: UUID) -> None:
        ledger, actor = self._context(version.ledger_id, user_id)
        actor.require_reviewer()
        ledger.require_member(version.entered_by_membership_id)
        ledger.validate_content(version.content)
        version.approve(actor.id)

    def reject(self, version: TransactionVersion, user_id: UUID, reason: str) -> None:
        _, actor = self._context(version.ledger_id, user_id)
        actor.require_reviewer()
        version.reject(actor.id, reason)

    def void(self, version: TransactionVersion, user_id: UUID, reason: str) -> None:
        _, actor = self._context(version.ledger_id, user_id)
        version.void(actor.id, reason, is_admin=MembershipRole.ADMIN in actor.roles)

    def _context(self, ledger_id: UUID, user_id: UUID) -> tuple[Ledger, Membership]:
        if not isinstance(ledger_id, UUID) or not isinstance(user_id, UUID):
            raise ValueError("账本和账号必须使用有效ID")
        ledger = self._load_ledger(ledger_id)
        if ledger.id != ledger_id:
            raise PermissionError("加载的账本与目标账本不一致")
        ledger.require_open()
        return ledger, ledger.member_for_user(user_id)
