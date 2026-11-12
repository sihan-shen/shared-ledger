ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_scoped_unique UNIQUE(id,ledger_id);

CREATE TABLE repayments (
    id uuid PRIMARY KEY,
    ledger_id uuid NOT NULL REFERENCES ledgers(id),
    payer_id uuid NOT NULL,
    payee_id uuid NOT NULL,
    amount_cents bigint NOT NULL CHECK(amount_cents>0),
    created_at timestamptz NOT NULL,
    status text NOT NULL CHECK(status IN ('PENDING','CONFIRMED','REJECTED','CANCELLED')),
    row_revision integer NOT NULL CHECK(row_revision>0),
    handled_at timestamptz,
    handled_by uuid,
    reason text,
    cancellation_kind text CHECK(cancellation_kind IN ('MANUAL','BALANCE_CHANGE')),
    trigger_audit_id uuid,
    UNIQUE(id,ledger_id),
    FOREIGN KEY(payer_id,ledger_id) REFERENCES memberships(id,ledger_id),
    FOREIGN KEY(payee_id,ledger_id) REFERENCES memberships(id,ledger_id),
    FOREIGN KEY(handled_by,ledger_id) REFERENCES memberships(id,ledger_id),
    FOREIGN KEY(trigger_audit_id,ledger_id) REFERENCES audit_logs(id,ledger_id),
    CHECK(payer_id<>payee_id),
    CHECK((status='PENDING' AND handled_at IS NULL AND handled_by IS NULL)
       OR (status<>'PENDING' AND handled_at IS NOT NULL AND handled_by IS NOT NULL)),
    CHECK(handled_at IS NULL OR handled_at>=created_at),
    CHECK(status NOT IN ('CONFIRMED','REJECTED') OR handled_by=payee_id),
    CHECK(COALESCE(cancellation_kind,'')<>'MANUAL' OR handled_by=payer_id),
    CHECK((status='CANCELLED') = (cancellation_kind IS NOT NULL)),
    CHECK((COALESCE(cancellation_kind,'')='BALANCE_CHANGE') = (trigger_audit_id IS NOT NULL)),
    CHECK((status IN ('REJECTED','CANCELLED') AND reason IS NOT NULL AND length(trim(reason)) BETWEEN 1 AND 200)
       OR (status IN ('PENDING','CONFIRMED') AND reason IS NULL))
);
CREATE INDEX repayments_ledger_order ON repayments(ledger_id,created_at,id);

ALTER TABLE audit_logs ADD COLUMN object_repayment_id uuid;
ALTER TABLE audit_logs ADD COLUMN trigger_audit_id uuid;
ALTER TABLE audit_logs ADD CONSTRAINT audit_repayment_fk
    FOREIGN KEY(object_repayment_id,ledger_id) REFERENCES repayments(id,ledger_id);
ALTER TABLE audit_logs ADD CONSTRAINT audit_trigger_fk
    FOREIGN KEY(trigger_audit_id,ledger_id) REFERENCES audit_logs(id,ledger_id);
ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_action_check;
ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_action_check CHECK
    (action IN ('CREATE_DRAFT','EDIT','SUBMIT','WITHDRAW','APPROVE','REJECT','CREATE_LEDGER',
                'CREATE_INVITATION','REVOKE_INVITATION','JOIN','CHANGE_ROLES',
                'CREATE_REPAYMENT','CONFIRM_REPAYMENT','REJECT_REPAYMENT',
                'CANCEL_REPAYMENT','AUTO_CANCEL_REPAYMENT'));
ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_check;
ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_check CHECK
    (((action IN ('CREATE_DRAFT','EDIT','SUBMIT','WITHDRAW','APPROVE','REJECT')) = (object_version_id IS NOT NULL))
    AND ((action IN ('CREATE_REPAYMENT','CONFIRM_REPAYMENT','REJECT_REPAYMENT','CANCEL_REPAYMENT','AUTO_CANCEL_REPAYMENT'))
         = (object_repayment_id IS NOT NULL)));
ALTER TABLE audit_logs ADD CONSTRAINT audit_auto_trigger_check CHECK
    ((action='AUTO_CANCEL_REPAYMENT') = (trigger_audit_id IS NOT NULL));

CREATE TABLE repayment_requests (
    user_id uuid NOT NULL REFERENCES users(id),
    ledger_id uuid NOT NULL REFERENCES ledgers(id),
    key uuid NOT NULL,
    command jsonb NOT NULL,
    repayment_id uuid NOT NULL,
    operation_id uuid NOT NULL UNIQUE,
    PRIMARY KEY(user_id,ledger_id,key),
    FOREIGN KEY(repayment_id,ledger_id) REFERENCES repayments(id,ledger_id),
    FOREIGN KEY(operation_id,ledger_id) REFERENCES audit_logs(id,ledger_id)
);
