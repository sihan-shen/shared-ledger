"""End-to-end integration test across >= 8 backend modules with real PostgreSQL."""

import os
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.storage.auth import AccountOpening, PostgresAuth
from app.storage.schema import initialize_schema

DATABASE_URL = os.environ.get("DATABASE_URL")
ORIGIN = "http://127.0.0.1:5173"
HEADERS = {"Origin": ORIGIN}


def _truncate_all(dsn: str) -> None:
    with psycopg.connect(dsn) as conn:
        conn.execute(
            "TRUNCATE TABLE change_request_commands, change_requests, repayment_requests, "
            "repayments, transaction_requests, allocations, audit_logs, transactions, "
            "transaction_versions, invitations, membership_roles, membership_periods, "
            "memberships, categories, ledger_creation_requests, ledgers, "
            "account_audit_logs, auth_sessions, users CASCADE"
        )


@pytest.mark.skipif(not DATABASE_URL, reason="DATABASE_URL not configured")
def test_full_ledger_settlement_integration():
    assert DATABASE_URL is not None
    initialize_schema(DATABASE_URL)
    _truncate_all(DATABASE_URL)

    auth = PostgresAuth(DATABASE_URL)
    auth.provision_account(
        AccountOpening("alice_int", "Alice", "Alice", "local", "TempPass123!", "ci-test")
    )
    auth.provision_account(
        AccountOpening("bob_int", "Bob", "Bob", "local", "TempPass123!", "ci-test")
    )

    app = create_app(origin=ORIGIN)
    alice = TestClient(app)
    bob = TestClient(app)

    # 1. Login + mandatory temporary password change (auth + session)
    r = alice.post(
        "/api/auth/login",
        json={"account": "alice_int", "password": "TempPass123!"},
        headers=HEADERS,
    )
    assert r.status_code == 200
    alice_csrf = r.json()["csrf_token"]
    r = alice.post(
        "/api/auth/change-password",
        json={"current_password": "TempPass123!", "new_password": "AliceNewPass123!"},
        headers={**HEADERS, "X-CSRF-Token": alice_csrf},
    )
    assert r.status_code == 200
    alice_csrf = r.json()["csrf_token"]

    r = bob.post(
        "/api/auth/login",
        json={"account": "bob_int", "password": "TempPass123!"},
        headers=HEADERS,
    )
    assert r.status_code == 200
    bob_csrf = r.json()["csrf_token"]
    r = bob.post(
        "/api/auth/change-password",
        json={"current_password": "TempPass123!", "new_password": "BobNewPass123!"},
        headers={**HEADERS, "X-CSRF-Token": bob_csrf},
    )
    assert r.status_code == 200
    bob_csrf = r.json()["csrf_token"]

    # 2. Create ledger (api.ledgers + storage.ledgers + domain.ledgers)
    r = alice.post(
        "/api/ledgers",
        json={"name": "集成测试账本", "purpose": "Lab4端到端"},
        headers={**HEADERS, "X-CSRF-Token": alice_csrf, "Idempotency-Key": str(uuid4())},
    )
    assert r.status_code == 201
    ledger = r.json()
    ledger_id = ledger["id"]
    alice_mid = ledger["membership_id"]

    # 3. Invite Bob + accept + grant REVIEWER role (api/storage.members + domain.invitations)
    r = alice.post(
        f"/api/ledgers/{ledger_id}/invitations",
        headers={**HEADERS, "X-CSRF-Token": alice_csrf, "Idempotency-Key": str(uuid4())},
    )
    assert r.status_code == 201
    invite_token = r.json()["token"]
    r = bob.post(
        "/api/invitations/accept",
        json={"token": invite_token},
        headers={**HEADERS, "X-CSRF-Token": bob_csrf},
    )
    assert r.status_code == 200
    bob_mid = r.json()["membership_id"]

    r = alice.put(
        f"/api/ledgers/{ledger_id}/members/{bob_mid}/roles",
        json={"roles": ["MEMBER", "REVIEWER"], "expected_revision": 1},
        headers={**HEADERS, "X-CSRF-Token": alice_csrf},
    )
    assert r.status_code == 204

    cats = alice.get(f"/api/ledgers/{ledger_id}/categories").json()
    expense_cat = next(c["id"] for c in cats if c["type"] == "EXPENSE")

    # 4. Create expense draft 12000 cents (equal split 6000/6000) -> submit -> Bob approves
    r = alice.post(
        f"/api/ledgers/{ledger_id}/transactions",
        json={
            "type": "EXPENSE",
            "amount_cents": 12000,
            "occurred_on": "2026-12-01",
            "category_id": expense_cat,
            "cash_actor_membership_id": alice_mid,
            "note": "聚餐",
            "allocation_mode": "EQUAL",
            "shares": [{"membership_id": alice_mid}, {"membership_id": bob_mid}],
        },
        headers={**HEADERS, "X-CSRF-Token": alice_csrf, "Idempotency-Key": str(uuid4())},
    )
    assert r.status_code == 201
    v1_id = r.json()["id"]

    assert (
        alice.post(
            f"/api/ledgers/{ledger_id}/transactions/{v1_id}/submit",
            json={"expected_revision": 1},
            headers={**HEADERS, "X-CSRF-Token": alice_csrf, "Idempotency-Key": str(uuid4())},
        ).status_code
        == 200
    )

    assert (
        bob.post(
            f"/api/ledgers/{ledger_id}/transactions/{v1_id}/approve",
            json={"expected_revision": 2},
            headers={**HEADERS, "X-CSRF-Token": bob_csrf, "Idempotency-Key": str(uuid4())},
        ).status_code
        == 200
    )

    # 5. Correction + partial refund 12000 -> 10000 cents (api/storage/domain.changes)
    r = alice.post(
        f"/api/ledgers/{ledger_id}/transactions/{v1_id}/change-requests",
        json={
            "base_version_id": v1_id,
            "expected_revision": 3,
            "kind": "CORRECTION",
            "purpose": "REFUND",
            "reason": "商家退20元",
            "refund_metadata": {
                "amount_cents": 2000,
                "received_by_membership_id": alice_mid,
                "agreement": "原路退回付款人",
            },
            "proposed": {
                "type": "EXPENSE",
                "amount_cents": 10000,
                "occurred_on": "2026-12-01",
                "category_id": expense_cat,
                "cash_actor_membership_id": alice_mid,
                "note": "聚餐退款后",
                "allocation_mode": "EQUAL",
                "shares": [{"membership_id": alice_mid}, {"membership_id": bob_mid}],
            },
        },
        headers={**HEADERS, "X-CSRF-Token": alice_csrf, "Idempotency-Key": str(uuid4())},
    )
    assert r.status_code == 201
    cr_id = r.json()["id"]
    assert (
        bob.post(
            f"/api/ledgers/{ledger_id}/change-requests/{cr_id}/approve",
            json={"expected_revision": 1},
            headers={**HEADERS, "X-CSRF-Token": bob_csrf, "Idempotency-Key": str(uuid4())},
        ).status_code
        == 200
    )

    # 6. Check figures (api.transactions + storage.accounting + domain.accounting)
    figs = alice.get(f"/api/ledgers/{ledger_id}/figures").json()
    assert figs["expense_cents"] == 10000
    bal = {m["membership_id"]: m["balance_cents"] for m in figs["members"]}
    assert bal == {alice_mid: 5000, bob_mid: -5000}

    # 7. Bob registers 5000 cents repayment -> Alice confirms -> balances 0 (settlement)
    r = bob.post(
        f"/api/ledgers/{ledger_id}/repayments",
        json={"payee_id": alice_mid, "amount_cents": 5000},
        headers={**HEADERS, "X-CSRF-Token": bob_csrf, "Idempotency-Key": str(uuid4())},
    )
    assert r.status_code == 201
    rep_id = r.json()["id"]

    assert (
        alice.post(
            f"/api/ledgers/{ledger_id}/repayments/{rep_id}/confirm",
            json={"expected_revision": 1},
            headers={**HEADERS, "X-CSRF-Token": alice_csrf, "Idempotency-Key": str(uuid4())},
        ).status_code
        == 200
    )

    settlement = alice.get(f"/api/ledgers/{ledger_id}/settlement").json()
    final_bal = {m["id"]: m["balance_cents"] for m in settlement["members"]}
    assert final_bal == {alice_mid: 0, bob_mid: 0}
