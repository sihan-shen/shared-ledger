ALTER TABLE transactions ADD COLUMN created_by_membership_id uuid;
UPDATE transactions t SET created_by_membership_id=v.entered_by_membership_id
    FROM transaction_versions v WHERE v.transaction_id=t.id AND v.version_no=1;
ALTER TABLE transactions ALTER COLUMN created_by_membership_id SET NOT NULL;
ALTER TABLE transactions ADD CONSTRAINT transactions_creator_fk
    FOREIGN KEY(created_by_membership_id,ledger_id) REFERENCES memberships(id,ledger_id);
ALTER TABLE transaction_versions ADD COLUMN created_at timestamptz;
UPDATE transaction_versions v SET created_at=t.created_at FROM transactions t
    WHERE t.id=v.transaction_id;
ALTER TABLE transaction_versions ADD CONSTRAINT versions_identity_unique
    UNIQUE(id,transaction_id,ledger_id);
ALTER TABLE transaction_versions DROP CONSTRAINT transaction_versions_status_check;
ALTER TABLE transaction_versions ADD CONSTRAINT transaction_versions_status_check
    CHECK(status IN ('DRAFT','PENDING','APPROVED','WITHDRAWN','REJECTED','VOID','SUPERSEDED'));
ALTER TABLE transaction_versions DROP CONSTRAINT versions_reviewer_state_check;
ALTER TABLE transaction_versions ADD CONSTRAINT versions_reviewer_state_check CHECK
    ((COALESCE(voided_from_status,status) IN ('APPROVED','REJECTED','SUPERSEDED')) =
     (reviewed_by_membership_id IS NOT NULL));
CREATE UNIQUE INDEX versions_one_approved ON transaction_versions(transaction_id)
    WHERE status='APPROVED';

CREATE TABLE change_requests (
    id uuid PRIMARY KEY,
    ledger_id uuid NOT NULL REFERENCES ledgers(id),
    transaction_id uuid NOT NULL,
    base_version_id uuid NOT NULL,
    applicant_id uuid NOT NULL,
    proposed jsonb NOT NULL CHECK(jsonb_typeof(proposed)='object'),
    reason text NOT NULL CHECK(char_length(btrim(reason)) BETWEEN 1 AND 200),
    created_at timestamptz NOT NULL,
    attempt_no integer NOT NULL CHECK(attempt_no>0),
    status text NOT NULL CHECK(status IN ('PENDING','APPROVED','REJECTED','WITHDRAWN')),
    row_revision integer NOT NULL CHECK(row_revision>0),
    removed_left_relations jsonb NOT NULL CHECK(jsonb_typeof(removed_left_relations)='array'),
    handled_by uuid,
    handled_at timestamptz,
    decision_reason text,
    result_version_id uuid UNIQUE,
    UNIQUE(id,ledger_id),
    UNIQUE(transaction_id,attempt_no),
    FOREIGN KEY(transaction_id,ledger_id) REFERENCES transactions(id,ledger_id),
    FOREIGN KEY(base_version_id,transaction_id,ledger_id)
        REFERENCES transaction_versions(id,transaction_id,ledger_id),
    FOREIGN KEY(result_version_id,transaction_id,ledger_id)
        REFERENCES transaction_versions(id,transaction_id,ledger_id),
    FOREIGN KEY(applicant_id,ledger_id) REFERENCES memberships(id,ledger_id),
    FOREIGN KEY(handled_by,ledger_id) REFERENCES memberships(id,ledger_id),
    CHECK(result_version_id IS DISTINCT FROM base_version_id),
    CHECK((status='PENDING' AND handled_by IS NULL AND handled_at IS NULL)
       OR (status<>'PENDING' AND handled_by IS NOT NULL AND handled_at IS NOT NULL)),
    CHECK(handled_at IS NULL OR handled_at>=created_at),
    CHECK((status='APPROVED')=(result_version_id IS NOT NULL)),
    CHECK((status IN ('REJECTED','WITHDRAWN') AND decision_reason IS NOT NULL
           AND char_length(btrim(decision_reason)) BETWEEN 1 AND 200)
       OR (status IN ('PENDING','APPROVED') AND decision_reason IS NULL)),
    CHECK(status<>'WITHDRAWN' OR handled_by=applicant_id),
    CHECK(status NOT IN ('APPROVED','REJECTED') OR handled_by<>applicant_id)
);
CREATE UNIQUE INDEX change_requests_one_pending ON change_requests(transaction_id)
    WHERE status='PENDING';
CREATE INDEX change_requests_ledger_order ON change_requests(ledger_id,created_at,id);

ALTER TABLE audit_logs ADD COLUMN object_change_request_id uuid;
ALTER TABLE audit_logs ADD CONSTRAINT audit_change_fk
    FOREIGN KEY(object_change_request_id,ledger_id) REFERENCES change_requests(id,ledger_id);
ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_action_check;
ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_action_check CHECK
    (action IN ('CREATE_DRAFT','EDIT','SUBMIT','WITHDRAW','APPROVE','REJECT','VOID','CREATE_LEDGER',
                'CREATE_INVITATION','REVOKE_INVITATION','JOIN','CHANGE_ROLES',
                'CREATE_REPAYMENT','CONFIRM_REPAYMENT','REJECT_REPAYMENT',
                'CANCEL_REPAYMENT','AUTO_CANCEL_REPAYMENT',
                'CREATE_CHANGE','EDIT_CHANGE','APPROVE_CHANGE','REJECT_CHANGE','WITHDRAW_CHANGE'));
ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_check;
ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_check CHECK
    (((action IN ('CREATE_DRAFT','EDIT','SUBMIT','WITHDRAW','APPROVE','REJECT','VOID','APPROVE_CHANGE'))
        = (object_version_id IS NOT NULL))
     AND ((action IN ('CREATE_REPAYMENT','CONFIRM_REPAYMENT','REJECT_REPAYMENT',
                     'CANCEL_REPAYMENT','AUTO_CANCEL_REPAYMENT')) = (object_repayment_id IS NOT NULL))
     AND ((action IN ('CREATE_CHANGE','EDIT_CHANGE','APPROVE_CHANGE','REJECT_CHANGE','WITHDRAW_CHANGE'))
        = (object_change_request_id IS NOT NULL)));

CREATE TABLE change_request_commands (
    user_id uuid NOT NULL REFERENCES users(id),
    ledger_id uuid NOT NULL REFERENCES ledgers(id),
    key uuid NOT NULL,
    command jsonb NOT NULL,
    request_id uuid NOT NULL,
    operation_id uuid NOT NULL UNIQUE,
    PRIMARY KEY(user_id,ledger_id,key),
    FOREIGN KEY(request_id,ledger_id) REFERENCES change_requests(id,ledger_id),
    FOREIGN KEY(operation_id,ledger_id) REFERENCES audit_logs(id,ledger_id)
);
