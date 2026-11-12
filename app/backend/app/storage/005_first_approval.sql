CREATE TABLE transactions (
    id uuid PRIMARY KEY,
    ledger_id uuid NOT NULL REFERENCES ledgers(id),
    created_at timestamptz,
    current_version_id uuid,
    current_version_status text NOT NULL DEFAULT 'APPROVED' CHECK(current_version_status='APPROVED'),
    first_approved_at timestamptz,
    UNIQUE(id,ledger_id)
);
INSERT INTO transactions(id,ledger_id,created_at)
    SELECT v.id,v.ledger_id,(SELECT min(a.created_at) FROM audit_logs a
        WHERE a.object_version_id=v.id AND a.action='CREATE_DRAFT') FROM transaction_versions v;
ALTER TABLE transaction_versions ADD COLUMN transaction_id uuid;
UPDATE transaction_versions SET transaction_id=id;
ALTER TABLE transaction_versions ALTER COLUMN transaction_id SET NOT NULL;
ALTER TABLE transaction_versions ADD COLUMN version_no integer NOT NULL DEFAULT 1 CHECK(version_no>0);
ALTER TABLE transaction_versions ADD CONSTRAINT versions_transaction_fk
    FOREIGN KEY(transaction_id,ledger_id) REFERENCES transactions(id,ledger_id);
ALTER TABLE transaction_versions ADD CONSTRAINT versions_number_unique UNIQUE(transaction_id,version_no);
ALTER TABLE transaction_versions ADD CONSTRAINT versions_effective_unique UNIQUE(id,transaction_id,ledger_id,status);
ALTER TABLE transaction_versions DROP CONSTRAINT transaction_versions_status_check;
ALTER TABLE transaction_versions ADD CONSTRAINT transaction_versions_status_check
    CHECK(status IN ('DRAFT','PENDING','APPROVED','WITHDRAWN','REJECTED'));
ALTER TABLE transaction_versions DROP CONSTRAINT transaction_versions_check1;
ALTER TABLE transaction_versions ADD CONSTRAINT versions_reviewer_state_check
    CHECK((status IN ('APPROVED','REJECTED')) = (reviewed_by_membership_id IS NOT NULL));
ALTER TABLE transactions ADD CONSTRAINT transactions_effective_fk
    FOREIGN KEY(current_version_id,id,ledger_id,current_version_status)
    REFERENCES transaction_versions(id,transaction_id,ledger_id,status) DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE transaction_requests (
    user_id uuid NOT NULL REFERENCES users(id),
    ledger_id uuid NOT NULL REFERENCES ledgers(id),
    key uuid NOT NULL,
    command jsonb NOT NULL,
    version_id uuid NOT NULL,
    operation_id uuid NOT NULL UNIQUE REFERENCES audit_logs(id),
    PRIMARY KEY(user_id,ledger_id,key),
    FOREIGN KEY(version_id,ledger_id) REFERENCES transaction_versions(id,ledger_id)
);
ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_action_check;
ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_action_check CHECK
    (action IN ('CREATE_DRAFT','EDIT','SUBMIT','WITHDRAW','APPROVE','REJECT','CREATE_LEDGER',
                'CREATE_INVITATION','REVOKE_INVITATION','JOIN','CHANGE_ROLES'));
ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_check;
ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_check CHECK
    ((action IN ('CREATE_DRAFT','EDIT','SUBMIT','WITHDRAW','APPROVE','REJECT')) = (object_version_id IS NOT NULL));
