"""Tests for Stripe billing endpoints, HMAC signature verification, and webhook idempotency."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from src.dashboard.app import app
from src.dashboard.routers.auth import create_access_token
from src.dashboard.routers.billing import verify_stripe_signature
from src.db.database import create_user, get_db_connection, setup_db


@pytest.fixture
def client():
    setup_db().close()
    return TestClient(app)


def _make_user(prefix: str = "bill"):
    email = f"{prefix}_{uuid.uuid4().hex[:8]}@example.com"
    user = create_user(email, "password123", "Billing User", tier="free", is_verified=True)
    token = create_access_token({
        "sub": f"user_{user['id']}",
        "user_id": user["id"],
        "id": user["id"],
        "email": email,
        "role": "candidate",
    })
    return {"Authorization": f"Bearer {token}"}, user


def _sign(payload: bytes, secret: str, ts: int | None = None) -> str:
    t = int(time.time()) if ts is None else ts
    sig = hmac.new(secret.encode("utf-8"), f"{t}.".encode("utf-8") + payload, hashlib.sha256).hexdigest()
    return f"t={t},v1={sig}"


def _read_user(user_id: int) -> dict:
    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT tier, billing_customer_id, billing_subscription_id, billing_status, billing_current_period_end "
            "FROM users WHERE id = ?",
            (user_id,),
        )
        row = cur.fetchone()
    return {
        "tier": row[0],
        "customer_id": row[1],
        "subscription_id": row[2],
        "status": row[3],
        "period_end": row[4],
    }


def test_verify_stripe_signature_checks_hmac_and_replay_window():
    payload = b'{"id":"evt_1","type":"ping"}'
    secret = "whsec_test_123"
    valid = _sign(payload, secret)
    assert verify_stripe_signature(payload, valid, secret) is True
    assert verify_stripe_signature(payload, valid, "whsec_wrong") is False
    assert verify_stripe_signature(b'{"tampered":true}', valid, secret) is False
    stale = _sign(payload, secret, ts=int(time.time()) - 600)
    assert verify_stripe_signature(payload, stale, secret) is False
    # Multiple v1 signatures (rotation) should pass when one matches.
    rotated = f"{valid},v1=deadbeef"
    assert verify_stripe_signature(payload, rotated, secret) is True


def test_billing_requires_auth_and_handles_unconfigured(client, monkeypatch):
    monkeypatch.delenv("STRIPE_SECRET_KEY", raising=False)
    monkeypatch.delenv("STRIPE_PRO_PRICE_ID", raising=False)
    monkeypatch.delenv("STRIPE_WEBHOOK_SECRET", raising=False)

    assert client.get("/api/billing/status").status_code == 401
    assert client.post("/api/billing/checkout").status_code == 401
    assert client.post("/api/billing/portal").status_code == 401

    headers, _ = _make_user("unconf")
    st = client.get("/api/billing/status", headers=headers)
    assert st.status_code == 200
    assert st.json()["configured"] is False
    assert st.json()["is_pro"] is False

    co = client.post("/api/billing/checkout", headers=headers)
    assert co.status_code == 503

    wh = client.post("/api/billing/webhook", content=b"{}")
    assert wh.status_code == 503


def test_checkout_and_portal_create_sessions(client, monkeypatch):
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_fake")
    monkeypatch.setenv("STRIPE_PRO_PRICE_ID", "price_pro_monthly")
    monkeypatch.setenv("APP_BASE_URL", "https://saarathi.dev")
    headers, user = _make_user("checkout")

    with patch("src.dashboard.routers.billing._stripe_post", return_value={"id": "cs_123", "url": "https://checkout.stripe.com/pay/cs_123"}) as mock_post:
        res = client.post("/api/billing/checkout", headers=headers)
    assert res.status_code == 200
    assert res.json()["url"] == "https://checkout.stripe.com/pay/cs_123"
    endpoint, _, form = mock_post.call_args.args
    assert endpoint == "/checkout/sessions"
    assert form["client_reference_id"] == str(user["id"])
    assert form["success_url"] == "https://saarathi.dev/?billing=success"
    assert form["cancel_url"] == "https://saarathi.dev/?billing=cancelled"

    # Portal fails before customer exists.
    assert client.post("/api/billing/portal", headers=headers).status_code == 400


def test_webhook_lifecycle_and_idempotency(client, monkeypatch):
    secret = "whsec_lifecycle_test"
    monkeypatch.setenv("STRIPE_WEBHOOK_SECRET", secret)
    monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_fake")
    headers, user = _make_user("hook")

    def post_event(event_obj: dict):
        raw = json.dumps(event_obj).encode("utf-8")
        return client.post(
            "/api/billing/webhook",
            content=raw,
            headers={"Stripe-Signature": _sign(raw, secret), "Content-Type": "application/json"},
        )

    # Bad signature rejected
    bad = client.post("/api/billing/webhook", content=b"{}", headers={"Stripe-Signature": "t=1,v1=bad"})
    assert bad.status_code == 400

    # 1. checkout.session.completed -> PRO
    evt_id = f"evt_co_{uuid.uuid4().hex[:8]}"
    cust_id = f"cus_{uuid.uuid4().hex[:8]}"
    sub_id = f"sub_{uuid.uuid4().hex[:8]}"
    co_evt = {
        "id": evt_id,
        "type": "checkout.session.completed",
        "data": {"object": {"client_reference_id": str(user["id"]), "customer": cust_id, "subscription": sub_id}},
    }
    r1 = post_event(co_evt)
    assert r1.status_code == 200
    assert r1.json()["received"] is True
    assert _read_user(user["id"])["tier"] == "pro"
    assert _read_user(user["id"])["customer_id"] == cust_id

    # Duplicate event is safely ignored (idempotent)
    r_dup = post_event(co_evt)
    assert r_dup.status_code == 200
    assert r_dup.json()["duplicate"] is True

    # Portal now works with saved customer_id
    with patch("src.dashboard.routers.billing._stripe_post", return_value={"url": "https://billing.stripe.com/p/session"}):
        portal_res = client.post("/api/billing/portal", headers=headers)
    assert portal_res.status_code == 200
    assert portal_res.json()["url"] == "https://billing.stripe.com/p/session"

    # 2. invoice.payment_failed -> past_due grace period (remains PRO)
    r_fail = post_event({
        "id": f"evt_fail_{uuid.uuid4().hex[:8]}",
        "type": "invoice.payment_failed",
        "data": {"object": {"customer": cust_id, "subscription": sub_id}},
    })
    assert r_fail.status_code == 200
    state = _read_user(user["id"])
    assert state["status"] == "past_due"
    assert state["tier"] == "pro"

    # 3. customer.subscription.deleted -> FREE
    r_del = post_event({
        "id": f"evt_del_{uuid.uuid4().hex[:8]}",
        "type": "customer.subscription.deleted",
        "data": {"object": {"id": sub_id, "object": "subscription", "customer": cust_id, "status": "canceled"}},
    })
    assert r_del.status_code == 200
    state = _read_user(user["id"])
    assert state["tier"] == "free"
    assert state["status"] == "canceled"
