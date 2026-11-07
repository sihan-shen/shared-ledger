CREATE TABLE users (
    id uuid PRIMARY KEY,
    account text NOT NULL UNIQUE CHECK (length(account) BETWEEN 1 AND 64 AND account = btrim(account)),
    display_name text NOT NULL CHECK (length(display_name) BETWEEN 1 AND 80),
    owner_label text NOT NULL CHECK (length(btrim(owner_label)) > 0),
    delivery_channel text NOT NULL CHECK (length(btrim(delivery_channel)) > 0),
    password_hash text NOT NULL,
    must_change_password boolean NOT NULL DEFAULT true,
    active boolean NOT NULL DEFAULT true,
    failed_attempts integer NOT NULL DEFAULT 0 CHECK (failed_attempts BETWEEN 0 AND 5),
    locked_until timestamptz,
    credential_revision integer NOT NULL DEFAULT 1 CHECK (credential_revision > 0),
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE auth_sessions (
    token_digest bytea PRIMARY KEY CHECK (octet_length(token_digest) = 32),
    user_id uuid NOT NULL REFERENCES users(id),
    credential_revision integer NOT NULL,
    csrf_token text NOT NULL,
    expires_at timestamptz NOT NULL
);

CREATE INDEX auth_sessions_user_idx ON auth_sessions(user_id);

CREATE TABLE account_audit_logs (
    id uuid PRIMARY KEY,
    user_id uuid REFERENCES users(id),
    action text NOT NULL CHECK (action IN ('OPEN', 'LOGIN', 'LOGIN_FAILED', 'PASSWORD_CHANGED', 'LOGOUT')),
    operator text,
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP
);
