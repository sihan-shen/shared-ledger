"""Shared effective accounting and atomic invalid-pending reconciliation."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.domain.accounting import LedgerFigures
from app.domain.repayments import Settlement
from app.storage.repayment_repository import RepaymentRepository
from app.storage.repository import VersionRepository


class AccountingRepository:
    def __init__(self, connection):
        self.connection = connection

    def figures(self, ledger, repayments=None, *, for_update: bool = False):
        ids = self.connection.execute(
            "SELECT current_version_id FROM transactions WHERE ledger_id=%s "
            "AND current_version_id IS NOT NULL",
            (ledger.id,),
        ).fetchall()
        versions = VersionRepository(self.connection)
        if repayments is None:
            repayments = RepaymentRepository(self.connection).list(ledger.id, for_update=for_update)
        return LedgerFigures.calculate(
            tuple(m.id for m in ledger.memberships),
            [versions.load(ledger.id, row[0], for_update=for_update) for row in ids],
            datetime.now(ZoneInfo("Asia/Shanghai")).strftime("%Y-%m"),
            repayments,
        )

    def snapshot(self, ledger, repayments, *, for_update: bool = False):
        figures = self.figures(ledger, repayments, for_update=for_update)
        return Settlement({m.membership_id: m.balance_cents for m in figures.members}, repayments)

    def reconcile(self, ledger, actor, trigger_audit_id):
        repository = RepaymentRepository(self.connection)
        repayments = repository.list(ledger.id, for_update=True)
        invalid = self.snapshot(ledger, repayments, for_update=True).invalid_pending()
        now = datetime.now(UTC)
        for before, reason in invalid:
            after = before.auto_cancel(actor.id, now, trigger_audit_id, reason)
            repository.save(after, before.row_revision)
            repository.append_audit(after, actor, "AUTO_CANCEL_REPAYMENT", before)
