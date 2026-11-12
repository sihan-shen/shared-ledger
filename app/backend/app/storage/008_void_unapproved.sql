ALTER TABLE transaction_versions ADD COLUMN voided_from_status text;
ALTER TABLE transaction_versions DROP CONSTRAINT transaction_versions_status_check;
ALTER TABLE transaction_versions ADD CONSTRAINT transaction_versions_status_check
    CHECK(status IN ('DRAFT','PENDING','APPROVED','WITHDRAWN','REJECTED','VOID'));
ALTER TABLE transaction_versions ADD CONSTRAINT versions_void_origin_check CHECK
    ((status='VOID' AND voided_from_status IS NOT NULL AND
      voided_from_status IN ('DRAFT','WITHDRAWN','REJECTED'))
     OR (status<>'VOID' AND voided_from_status IS NULL));
ALTER TABLE transaction_versions DROP CONSTRAINT versions_reviewer_state_check;
ALTER TABLE transaction_versions ADD CONSTRAINT versions_reviewer_state_check CHECK
    ((COALESCE(voided_from_status,status) IN ('APPROVED','REJECTED')) =
     (reviewed_by_membership_id IS NOT NULL));
ALTER TABLE transaction_versions DROP CONSTRAINT transaction_versions_check2;
ALTER TABLE transaction_versions ADD CONSTRAINT versions_reason_state_check
    CHECK((status IN ('WITHDRAWN','REJECTED','VOID')) = (reason IS NOT NULL));
ALTER TABLE transaction_versions ADD CONSTRAINT versions_void_reason_check
    CHECK(status<>'VOID' OR char_length(reason)<=200);

ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_action_check;
ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_action_check CHECK
    (action IN ('CREATE_DRAFT','EDIT','SUBMIT','WITHDRAW','APPROVE','REJECT','VOID','CREATE_LEDGER',
                'CREATE_INVITATION','REVOKE_INVITATION','JOIN','CHANGE_ROLES',
                'CREATE_REPAYMENT','CONFIRM_REPAYMENT','REJECT_REPAYMENT',
                'CANCEL_REPAYMENT','AUTO_CANCEL_REPAYMENT'));
ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_check;
ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_check CHECK
    (((action IN ('CREATE_DRAFT','EDIT','SUBMIT','WITHDRAW','APPROVE','REJECT','VOID')) =
       (object_version_id IS NOT NULL))
     AND ((action IN ('CREATE_REPAYMENT','CONFIRM_REPAYMENT','REJECT_REPAYMENT',
                     'CANCEL_REPAYMENT','AUTO_CANCEL_REPAYMENT')) =
          (object_repayment_id IS NOT NULL)));
