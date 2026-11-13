ALTER TABLE change_requests ADD COLUMN refund_metadata jsonb;
ALTER TABLE change_requests ADD CONSTRAINT change_refund_shape_check CHECK
    (refund_metadata IS NULL OR (
        jsonb_typeof(refund_metadata)='object'
        AND refund_metadata ?& ARRAY['amount_cents','received_by_membership_id','agreement']
        AND jsonb_typeof(refund_metadata->'amount_cents')='number'
        AND (refund_metadata->>'amount_cents') ~ '^[1-9][0-9]{0,6}$'
        AND (refund_metadata->>'amount_cents')::bigint BETWEEN 1 AND 9999999
        AND jsonb_typeof(refund_metadata->'received_by_membership_id')='string'
        AND (refund_metadata->>'received_by_membership_id') ~
            '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
        AND jsonb_typeof(refund_metadata->'agreement')='string'
        AND char_length(btrim(refund_metadata->>'agreement')) BETWEEN 1 AND 200
    ));
