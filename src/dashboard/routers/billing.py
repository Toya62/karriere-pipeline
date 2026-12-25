"""Stripe Pro subscription billing router.

Uses Python stdlib only (hmac, hashlib, urllib) — no heavyweight SDK required.
Env vars:
  STRIPE_SECRET_KEY        sk_test_... / sk_live_...
  STRIPE_WEBHOOK_SECRET    whsec_...
  STRIPE_PRO_PRICE_ID      price_...
  STRIPE_PORTAL_RETURN_URL optional (defaults to APP_BASE_URL/)
  APP_BASE_URL             defaults to https://saarathi.dev
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request

from src.core.logger import get_logger
from src.dashboard.routers.auth import require_authenticated_user
from src.db.database import (
    get_db_connection,
    get_user_by_billing_field,
    record_billing_event_if_new,
    update_user,
)

logger = get_logger("billing")
router = APIRouter(prefix="/api/billing", tags=["billing"])

STRIPE_API_BASE = "https://api.stripe.com/v1"
SIGNATURE_TOLERANCE_SECONDS = 300


def _stripe_config() -> dict[str, str]:
    app_url = (os.environ.get("APP_BASE_URL") or "https://saarathi.dev").strip().rstrip("/")
    return {
        "secret_key": os.environ.get("STRIPE_SECRET_KEY", "").strip(),
        "webhook_secret": os.environ.get("STRIPE_WEBHOOK_SECRET", "").strip(),
        "price_id": os.environ.get("STRIPE_PRO_PRICE_ID", "").strip(),
        "app_url": app_url,
        "portal_return_url": (os.environ.get("STRIPE_PORTAL_RETURN_URL") or f"{app_url}/").strip(),
    }


def _is_checkout_configured(cfg: dict[str, str]) -> bool:
    return bool(cfg["secret_key"] and cfg["price_id"])


def verify_stripe_signature(payload: bytes, sig_header: str, secret: str, tolerance_s: int = SIGNATURE_TOLERANCE_SECONDS) -> bool:
    """Verify Stripe-Signature header (HMAC-SHA256 + timestamp replay protection)."""
    if not secret or not sig_header:
        return False
    timestamp = ""
    signatures: list[str] = []
    for part in sig_header.split(","):
        if "=" not in part:
            continue
        k, v = part.split("=", 1)
        k = k.strip()
        v = v.strip()
        if k == "t":
            timestamp = v
        elif k == "v1":
            signatures.append(v)
    if not timestamp or not signatures:
        return False
    try:
        ts_int = int(timestamp)
    except ValueError:
        return False
    if abs(int(time.time()) - ts_int) > tolerance_s:
        return False
    signed_payload = f"{timestamp}.".encode("utf-8") + payload
    expected = hmac.new(secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, sig) for sig in signatures)


def _stripe_post(endpoint: str, secret_key: str, form_data: dict[str, str]) -> dict[str, Any]:
    encoded = urllib.parse.urlencode(form_data).encode("utf-8")
    req = urllib.request.Request(
        f"{STRIPE_API_BASE}{endpoint}",
        data=encoded,
        method="POST",
        headers={
            "Authorization": f"Bearer {secret_key}",
            "Content-Type": "application/x-www-form-urlencoded",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="ignore")
        msg = "Payment provider error."
        try:
            err_obj = json.loads(raw).get("error") or {}
            msg = str(err_obj.get("message") or msg)
        except Exception:
            pass
        logger.error(f"[billing] Stripe API HTTP {e.code} on {endpoint}: {msg}")
        raise HTTPException(status_code=502, detail=f"Stripe error: {msg}")
    except Exception as e:
        logger.error(f"[billing] Stripe request failed on {endpoint}: {e}")
        raise HTTPException(status_code=502, detail="Could not reach payment provider.")


def _fetch_user_billing_row(user_id: int) -> dict[str, Any]:
    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, email, tier, billing_customer_id, billing_subscription_id, billing_status, billing_current_period_end "
            "FROM users WHERE id = ? LIMIT 1",
            (user_id,),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="User not found.")
    if isinstance(row, dict):
        return dict(row)
    return {
        "id": row[0],
        "email": row[1],
        "tier": row[2],
        "billing_customer_id": row[3],
        "billing_subscription_id": row[4],
        "billing_status": row[5],
        "billing_current_period_end": row[6],
    }


def _unix_to_iso(ts: Any) -> str:
    try:
        if ts is None or ts == "":
            return ""
        return datetime.fromtimestamp(int(ts), tz=timezone.utc).isoformat()
    except Exception:
        return ""


@router.get("/status")
def billing_status(current_user: dict[str, Any] = Depends(require_authenticated_user)):
    """Return safe billing state for the authenticated user (never leaks secrets/IDs)."""
    user_id = int(current_user.get("id") or 0)
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required.")
    cfg = _stripe_config()
    row = _fetch_user_billing_row(user_id)
    tier = str(row.get("tier") or "free").lower()
    return {
        "configured": _is_checkout_configured(cfg),
        "provider": "stripe",
        "tier": tier,
        "is_pro": tier == "pro",
        "billing_status": str(row.get("billing_status") or "none"),
        "current_period_end": row.get("billing_current_period_end") or None,
        "has_customer": bool(row.get("billing_customer_id")),
    }


@router.post("/checkout")
def create_checkout_session(current_user: dict[str, Any] = Depends(require_authenticated_user)):
    """Create a Stripe Checkout session for upgrading to the PRO tier."""
    user_id = int(current_user.get("id") or 0)
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required.")
    cfg = _stripe_config()
    if not _is_checkout_configured(cfg):
        raise HTTPException(
            status_code=503,
            detail="Online billing is not configured yet. Please contact the administrator.",
        )
    row = _fetch_user_billing_row(user_id)
    form: dict[str, str] = {
        "mode": "subscription",
        "line_items[0][price]": cfg["price_id"],
        "line_items[0][quantity]": "1",
        "success_url": f"{cfg['app_url']}/?billing=success",
        "cancel_url": f"{cfg['app_url']}/?billing=cancelled",
        "client_reference_id": str(user_id),
        "metadata[user_id]": str(user_id),
        "subscription_data[metadata][user_id]": str(user_id),
        "allow_promotion_codes": "true",
    }
    if row.get("billing_customer_id"):
        form["customer"] = str(row["billing_customer_id"])
    elif row.get("email"):
        form["customer_email"] = str(row["email"])

    session = _stripe_post("/checkout/sessions", cfg["secret_key"], form)
    url = str(session.get("url") or "")
    if not url:
        raise HTTPException(status_code=502, detail="Stripe did not return a checkout URL.")
    return {
        "success": True,
        "url": url,
        "session_id": str(session.get("id") or ""),
    }


@router.post("/portal")
def create_portal_session(current_user: dict[str, Any] = Depends(require_authenticated_user)):
    """Create a Stripe Billing Portal session for managing or canceling a subscription."""
    user_id = int(current_user.get("id") or 0)
    if user_id <= 0:
        raise HTTPException(status_code=401, detail="Authentication required.")
    cfg = _stripe_config()
    if not cfg["secret_key"]:
        raise HTTPException(
            status_code=503,
            detail="Online billing is not configured yet. Please contact the administrator.",
        )
    row = _fetch_user_billing_row(user_id)
    customer_id = str(row.get("billing_customer_id") or "")
    if not customer_id:
        raise HTTPException(status_code=400, detail="No active billing account found for this user.")

    session = _stripe_post(
        "/billing_portal/sessions",
        cfg["secret_key"],
        {"customer": customer_id, "return_url": cfg["portal_return_url"]},
    )
    url = str(session.get("url") or "")
    if not url:
        raise HTTPException(status_code=502, detail="Stripe did not return a billing portal URL.")
    return {"success": True, "url": url}


def _resolve_user_id_from_object(obj: dict[str, Any]) -> int | None:
    meta = obj.get("metadata") if isinstance(obj.get("metadata"), dict) else {}
    raw_uid = obj.get("client_reference_id") or meta.get("user_id")
    if raw_uid is not None and str(raw_uid).isdigit():
        return int(raw_uid)
    sub_id = str(obj.get("subscription") or (obj.get("id") if str(obj.get("object") or "") == "subscription" else "") or "")
    if sub_id:
        u = get_user_by_billing_field("billing_subscription_id", sub_id)
        if u:
            return int(u["id"])
    cust_id = str(obj.get("customer") or "")
    if cust_id:
        u = get_user_by_billing_field("billing_customer_id", cust_id)
        if u:
            return int(u["id"])
    return None


@router.post("/webhook")
async def stripe_webhook(request: Request):
    """Handle verified, idempotent Stripe webhook events."""
    cfg = _stripe_config()
    if not cfg["webhook_secret"]:
        raise HTTPException(status_code=503, detail="Billing webhook secret is not configured.")

    raw_body = await request.body()
    sig_header = request.headers.get("Stripe-Signature", "")
    if not verify_stripe_signature(raw_body, sig_header, cfg["webhook_secret"]):
        raise HTTPException(status_code=400, detail="Invalid Stripe signature.")

    try:
        event = json.loads(raw_body.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload.")

    event_id = str(event.get("id") or "")
    event_type = str(event.get("type") or "")
    data_obj = (event.get("data") or {}).get("object") or {}

    if not event_id or not event_type:
        raise HTTPException(status_code=400, detail="Malformed webhook event.")

    if not record_billing_event_if_new(event_id, "stripe", event_type):
        return {"received": True, "duplicate": True}

    user_id = _resolve_user_id_from_object(data_obj)
    if not user_id:
        logger.warning(f"[billing] Could not resolve user_id for webhook {event_type} ({event_id})")
        return {"received": True, "ignored": True}

    if event_type == "checkout.session.completed":
        updates: dict[str, Any] = {
            "tier": "pro",
            "billing_status": "active",
            "billing_provider": "stripe",
        }
        if data_obj.get("customer"):
            updates["billing_customer_id"] = str(data_obj["customer"])
        if data_obj.get("subscription"):
            updates["billing_subscription_id"] = str(data_obj["subscription"])
        update_user(user_id, updates)
        logger.info(f"[billing] User {user_id} upgraded to PRO via checkout.session.completed")

    elif event_type in ("customer.subscription.created", "customer.subscription.updated"):
        sub_status = str(data_obj.get("status") or "").lower()
        updates = {
            "billing_provider": "stripe",
            "billing_subscription_id": str(data_obj.get("id") or ""),
            "billing_status": sub_status or "active",
        }
        if data_obj.get("customer"):
            updates["billing_customer_id"] = str(data_obj["customer"])
        period_end = _unix_to_iso(data_obj.get("current_period_end"))
        if period_end:
            updates["billing_current_period_end"] = period_end
        if sub_status in ("active", "trialing"):
            updates["tier"] = "pro"
        elif sub_status in ("canceled", "unpaid", "incomplete_expired"):
            updates["tier"] = "free"
        # past_due retains current tier as grace period during Stripe retries.
        update_user(user_id, updates)
        logger.info(f"[billing] User {user_id} subscription {event_type}: status={sub_status}")

    elif event_type == "customer.subscription.deleted":
        update_user(
            user_id,
            {
                "tier": "free",
                "billing_status": "canceled",
            },
        )
        logger.info(f"[billing] User {user_id} downgraded to FREE via customer.subscription.deleted")

    elif event_type == "invoice.payment_failed":
        update_user(user_id, {"billing_status": "past_due"})
        logger.warning(f"[billing] Payment failed for user {user_id} (marked past_due, grace period active)")

    return {"received": True, "event_type": event_type, "user_id": user_id}
