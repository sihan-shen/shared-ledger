CREATE TABLE ledgers (
    id uuid PRIMARY KEY,
    status text NOT NULL CHECK (status IN ('ACTIVE', 'ARCHIVED', 'DELETED'))
);

CREATE TABLE memberships (
    id uuid PRIMARY KEY,
    ledger_id uuid NOT NULL REFERENCES ledgers(id),
    user_id uuid NOT NULL,
    join_seq integer NOT NULL CHECK (join_seq > 0),
    status text NOT NULL CHECK (status IN ('ACTIVE', 'LEFT')),
    UNIQUE (id, ledger_id),
    UNIQUE (ledger_id, user_id),
    UNIQUE (ledger_id, join_seq)
);

CREATE TABLE membership_roles (
    membership_id uuid NOT NULL REFERENCES memberships(id),
    role text NOT NULL CHECK (role IN ('MEMBER', 'ADMIN', 'REVIEWER')),
    PRIMARY KEY (membership_id, role)
);

CREATE TABLE categories (
    id uuid PRIMARY KEY,
    ledger_id uuid NOT NULL REFERENCES ledgers(id),
    type text NOT NULL CHECK (type IN ('EXPENSE', 'INCOME')),
    enabled boolean NOT NULL DEFAULT true,
    UNIQUE (id, ledger_id)
);

-- Only first-entry commands are persisted in this batch. Full approval follows later.
CREATE TABLE transaction_versions (
    id uuid PRIMARY KEY,
    ledger_id uuid NOT NULL REFERENCES ledgers(id),
    entered_by_membership_id uuid NOT NULL,
    type text NOT NULL CHECK (type IN ('EXPENSE', 'INCOME')),
    amount_cents integer NOT NULL CHECK (amount_cents BETWEEN 1 AND 9999999),
    occurred_on date NOT NULL,
    category_id uuid NOT NULL,
    cash_actor_membership_id uuid NOT NULL,
    note text NOT NULL CHECK (char_length(note) <= 200),
    status text NOT NULL CHECK (status IN ('DRAFT', 'PENDING', 'WITHDRAWN', 'REJECTED')),
    row_revision integer NOT NULL CHECK (row_revision > 0),
    reviewed_by_membership_id uuid,
    reason text,
    UNIQUE (id, ledger_id),
    FOREIGN KEY (entered_by_membership_id, ledger_id) REFERENCES memberships(id, ledger_id),
    FOREIGN KEY (cash_actor_membership_id, ledger_id) REFERENCES memberships(id, ledger_id),
    FOREIGN KEY (reviewed_by_membership_id, ledger_id) REFERENCES memberships(id, ledger_id),
    FOREIGN KEY (category_id, ledger_id) REFERENCES categories(id, ledger_id),
    CHECK (reviewed_by_membership_id IS DISTINCT FROM entered_by_membership_id),
    CHECK ((status = 'REJECTED') = (reviewed_by_membership_id IS NOT NULL)),
    CHECK ((status IN ('WITHDRAWN', 'REJECTED')) = (reason IS NOT NULL)),
    CHECK (reason IS NULL OR length(btrim(reason)) > 0)
);

CREATE TABLE allocations (
    version_id uuid NOT NULL,
    ledger_id uuid NOT NULL,
    membership_id uuid NOT NULL,
    amount_cents integer NOT NULL CHECK (amount_cents >= 0),
    position integer NOT NULL CHECK (position >= 0),
    PRIMARY KEY (version_id, membership_id),
    UNIQUE (version_id, position),
    FOREIGN KEY (version_id, ledger_id) REFERENCES transaction_versions(id, ledger_id),
    FOREIGN KEY (membership_id, ledger_id) REFERENCES memberships(id, ledger_id)
);

CREATE TABLE audit_logs (
    id uuid PRIMARY KEY,
    ledger_id uuid NOT NULL REFERENCES ledgers(id),
    actor_user_id uuid NOT NULL,
    actor_membership_id uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('CREATE_DRAFT', 'EDIT', 'SUBMIT', 'WITHDRAW', 'REJECT')),
    object_version_id uuid NOT NULL,
    before_json jsonb,
    after_json jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (actor_membership_id, ledger_id) REFERENCES memberships(id, ledger_id),
    FOREIGN KEY (object_version_id, ledger_id) REFERENCES transaction_versions(id, ledger_id)
);

CREATE INDEX transaction_versions_ledger_idx ON transaction_versions (ledger_id, id);
CREATE INDEX audit_logs_version_idx ON audit_logs (object_version_id, created_at);
