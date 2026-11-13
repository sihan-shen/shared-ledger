ALTER TABLE change_requests ADD COLUMN kind text NOT NULL DEFAULT 'CORRECTION'
    CHECK(kind IN ('CORRECTION','VOID'));
ALTER TABLE change_requests ALTER COLUMN proposed DROP NOT NULL;
ALTER TABLE change_requests ADD CONSTRAINT change_proposal_kind_check CHECK
    ((kind='CORRECTION' AND proposed IS NOT NULL)
     OR (kind='VOID' AND proposed IS NULL AND removed_left_relations='[]'::jsonb));
ALTER TABLE change_requests DROP CONSTRAINT change_requests_check3;
ALTER TABLE change_requests ADD CONSTRAINT change_result_kind_check CHECK
    ((status='APPROVED' AND kind='CORRECTION') = (result_version_id IS NOT NULL));
-- The existing single-PENDING index covers corrections and voids together.

ALTER TABLE transaction_versions DROP CONSTRAINT versions_void_origin_check;
ALTER TABLE transaction_versions ADD CONSTRAINT versions_void_origin_check CHECK
    ((status='VOID' AND voided_from_status IS NOT NULL AND
      voided_from_status IN ('DRAFT','WITHDRAWN','REJECTED','APPROVED'))
     OR (status<>'VOID' AND voided_from_status IS NULL));
