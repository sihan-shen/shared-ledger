-- Earlier internal snapshots had no names. Keep those unknown values rather than inventing history.
ALTER TABLE ledgers ADD COLUMN name text CHECK (name IS NULL OR length(btrim(name)) BETWEEN 1 AND 100);
ALTER TABLE ledgers ADD COLUMN purpose text NOT NULL DEFAULT '' CHECK (length(purpose) <= 200);
ALTER TABLE ledgers ADD COLUMN currency text NOT NULL DEFAULT 'CNY' CHECK (currency = 'CNY');
ALTER TABLE ledgers ADD COLUMN created_by uuid REFERENCES users(id);
ALTER TABLE ledgers ADD COLUMN created_at timestamptz;
ALTER TABLE categories ADD COLUMN name text CHECK (name IS NULL OR length(btrim(name)) BETWEEN 1 AND 100);
ALTER TABLE categories ADD CONSTRAINT categories_ledger_name_unique UNIQUE (ledger_id, name);

CREATE TABLE ledger_creation_requests (
    user_id uuid NOT NULL REFERENCES users(id),
    key uuid NOT NULL,
    command jsonb NOT NULL,
    ledger_id uuid NOT NULL REFERENCES ledgers(id),
    operation_id uuid NOT NULL UNIQUE,
    PRIMARY KEY (user_id, key)
);

ALTER TABLE audit_logs ALTER COLUMN object_version_id DROP NOT NULL;
ALTER TABLE audit_logs DROP CONSTRAINT audit_logs_action_check;
ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_action_check
    CHECK (action IN ('CREATE_DRAFT', 'EDIT', 'SUBMIT', 'WITHDRAW', 'REJECT', 'CREATE_LEDGER'));
ALTER TABLE audit_logs ADD CONSTRAINT audit_logs_target_check
    CHECK ((action = 'CREATE_LEDGER') = (object_version_id IS NULL));
