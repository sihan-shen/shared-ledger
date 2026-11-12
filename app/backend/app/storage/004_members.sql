ALTER TABLE memberships ADD COLUMN row_revision integer NOT NULL DEFAULT 1 CHECK (row_revision > 0);

CREATE TABLE membership_periods (
    id uuid PRIMARY KEY,
    membership_id uuid NOT NULL REFERENCES memberships(id),
    joined_at timestamptz,
    left_at timestamptz,
    CHECK (joined_at IS NULL OR left_at IS NULL OR left_at >= joined_at)
);
CREATE UNIQUE INDEX membership_periods_open ON membership_periods(membership_id) WHERE left_at IS NULL;
-- Preserve unknown legacy dates. Only the recorded creator's first join has a known time.
INSERT INTO membership_periods (id,membership_id,joined_at)
    SELECT m.id,m.id,CASE WHEN m.join_seq=1 AND m.user_id=l.created_by THEN l.created_at END
    FROM memberships m JOIN ledgers l ON l.id=m.ledger_id WHERE m.status='ACTIVE';

CREATE TABLE invitations (
    id uuid PRIMARY KEY,
    ledger_id uuid NOT NULL REFERENCES ledgers(id),
    created_by uuid NOT NULL,
    request_key uuid NOT NULL,
    token_digest bytea NOT NULL UNIQUE CHECK (octet_length(token_digest)=32),
    created_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    used_by uuid REFERENCES users(id),
    used_at timestamptz,
    revoked_at timestamptz,
    UNIQUE (ledger_id,created_by,request_key),
    FOREIGN KEY (created_by,ledger_id) REFERENCES memberships(id,ledger_id),
    CHECK (expires_at = created_at + INTERVAL '168 hours'),
    CHECK ((used_by IS NULL) = (used_at IS NULL)),
    CHECK (used_at IS NULL OR revoked_at IS NULL)
);
ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_action_check;
ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_action_check CHECK
    (action IN ('CREATE_DRAFT','EDIT','SUBMIT','WITHDRAW','REJECT','CREATE_LEDGER',
                'CREATE_INVITATION','REVOKE_INVITATION','JOIN','CHANGE_ROLES'));
ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_target_check;
ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_check CHECK
    ((action IN ('CREATE_DRAFT','EDIT','SUBMIT','WITHDRAW','REJECT')) = (object_version_id IS NOT NULL));
