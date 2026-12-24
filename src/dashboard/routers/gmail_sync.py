"""Phase 2 Gmail OAuth2 (gmail.readonly) and REST API sync router."""

from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from typing import Any, Dict, List, Optional
import urllib.error
import urllib.parse
import urllib.request

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse

from src.core.key_vault import decrypt_key, encrypt_key
from src.core.security import create_access_token, decode_access_token
from src.dashboard.routers.auth import require_authenticated_user
from src.db.database import get_db_connection
from src.integrations.gmail_imap import run_gmail_sync, strip_html_and_quotes

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/integrations/gmail", tags=["gmail-sync"])

GMAIL_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL_API_BASE = "https://gmail.googleapis.com/gmail/v1/users/me"


def _oauth_config(request: Optional[Request] = None) -> tuple[str, str, str]:
    client_id = (
        os.environ.get("GOOGLE_GMAIL_CLIENT_ID", "").strip()
        or os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    )
    client_secret = (
        os.environ.get("GOOGLE_GMAIL_CLIENT_SECRET", "").strip()
        or os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    )
    redirect_uri = os.environ.get("GOOGLE_GMAIL_REDIRECT_URI", "").strip()
    if not redirect_uri:
        if request is not None:
            proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
            host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip()
            redirect_uri = f"{proto}://{host}/api/integrations/gmail/callback"
        else:
            redirect_uri = "http://localhost:8000/api/integrations/gmail/callback"
    return client_id, client_secret, redirect_uri


_KNOWN_OAUTH_ERRORS = {
    "invalid_client",
    "invalid_grant",
    "redirect_uri_mismatch",
    "access_denied",
    "unauthorized_client",
    "invalid_scope",
}


def _extract_oauth_error_code(err_body: str) -> str:
    """Extract a safe, short Google OAuth error code without leaking raw response bodies."""
    try:
        parsed = json.loads(err_body or "{}")
        code = str(parsed.get("error") or "").strip().lower()
        if code in _KNOWN_OAUTH_ERRORS:
            return code
    except Exception:
        pass
    return "token_exchange_failed"


def _gmail_error_redirect(code: str) -> RedirectResponse:
    return RedirectResponse(url=f"/?view=applications&gmail_error={urllib.parse.quote(code)}")


def _http_post_form(url: str, data: Dict[str, str]) -> Dict[str, Any]:
    body = urllib.parse.urlencode(data).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _http_get_json(url: str, access_token: str) -> Dict[str, Any]:
    req = urllib.request.Request(
        url,
        headers={"Authorization": f"Bearer {access_token}"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _decode_b64url(data: str) -> str:
    padded = data + "=" * ((4 - len(data) % 4) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="replace")


def _extract_gmail_body(payload: Dict[str, Any]) -> str:
    """Recursively extract plain/html body from Gmail API message payload."""
    plain = ""
    html_part = ""

    def _walk(node: Dict[str, Any]) -> None:
        nonlocal plain, html_part
        mime = (node.get("mimeType") or "").lower()
        body_data = (node.get("body") or {}).get("data")
        if body_data:
            text = _decode_b64url(body_data)
            if mime == "text/plain" and not plain:
                plain = text
            elif mime == "text/html" and not html_part:
                html_part = text
        for child in node.get("parts") or []:
            _walk(child)

    _walk(payload or {})
    if plain:
        return strip_html_and_quotes(plain, is_html=False)
    if html_part:
        return strip_html_and_quotes(html_part, is_html=True)
    return ""


def fetch_gmail_rest_emails(access_token: str, days: int = 7, max_results: int = 50) -> List[Dict[str, Any]]:
    """Fetch recent Gmail messages via Gmail REST API (gmail.readonly)."""
    q = urllib.parse.quote(f"newer_than:{max(1, days)}d")
    list_url = f"{GMAIL_API_BASE}/messages?q={q}&maxResults={max_results}"
    listing = _http_get_json(list_url, access_token)
    refs = listing.get("messages") or []
    emails: List[Dict[str, Any]] = []

    for ref in refs:
        gid = ref.get("id")
        if not gid:
            continue
        msg = _http_get_json(f"{GMAIL_API_BASE}/messages/{gid}?format=full", access_token)
        payload = msg.get("payload") or {}
        headers = {
            (h.get("name") or "").lower(): (h.get("value") or "")
            for h in (payload.get("headers") or [])
        }
        emails.append(
            {
                "message_id": (headers.get("message-id") or f"gmail-api-{gid}").strip(),
                "sender": headers.get("from", ""),
                "reply_to": headers.get("reply-to", ""),
                "subject": headers.get("subject", ""),
                "received_at": headers.get("date", ""),
                "body_excerpt": _extract_gmail_body(payload) or (msg.get("snippet") or "")[:1000],
            }
        )
    return emails


@router.get("/status")
def gmail_status(request: Request, current_user: dict = Depends(require_authenticated_user)):
    """Return current user's Gmail OAuth connection status."""
    user_id = int(current_user["id"])
    client_id, client_secret, redirect_uri = _oauth_config(request)
    oauth_configured = bool(client_id and client_secret)

    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT email_address, last_synced_at
            FROM user_oauth_tokens
            WHERE user_id = ? AND provider = 'google_gmail'
            LIMIT 1
            """,
            (user_id,),
        )
        row = cur.fetchone()

    resp: Dict[str, Any] = {
        "connected": row is not None,
        "email": row[0] if row else None,
        "last_synced_at": row[1] if row else None,
        "oauth_configured": oauth_configured,
    }
    if current_user.get("role") == "admin" or user_id == 1:
        resp["redirect_uri"] = redirect_uri
        resp["client_id_prefix"] = client_id[:12] if client_id else None
    return resp


@router.get("/connect")
def gmail_connect(request: Request, current_user: dict = Depends(require_authenticated_user)):
    """Return Google OAuth2 authorization URL for gmail.readonly."""
    client_id, client_secret, redirect_uri = _oauth_config(request)
    if not client_id or not client_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google Gmail OAuth is not configured (missing GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET).",
        )

    state = create_access_token(
        {"sub": str(current_user["id"]), "purpose": "gmail_oauth"},
        expires_delta=timedelta(minutes=10),
    )
    params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": GMAIL_SCOPE,
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
    )
    return {"auth_url": f"{GOOGLE_AUTH_URL}?{params}"}


@router.get("/callback")
def gmail_callback(
    request: Request,
    code: Optional[str] = Query(None),
    state: Optional[str] = Query(None),
    error: Optional[str] = Query(None),
):
    """Handle Google OAuth2 callback, encrypt refresh_token, and store in user_oauth_tokens."""
    if error:
        return _gmail_error_redirect(error)
    if not code or not state:
        return _gmail_error_redirect("missing_code")

    payload = decode_access_token(state)
    if not payload or payload.get("purpose") != "gmail_oauth" or not payload.get("sub"):
        return _gmail_error_redirect("invalid_state")
    user_id = int(payload["sub"])

    client_id, client_secret, redirect_uri = _oauth_config(request)
    if not client_id or not client_secret:
        return _gmail_error_redirect("not_configured")

    try:
        token_data = _http_post_form(
            GOOGLE_TOKEN_URL,
            {
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
        )
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        err_code = _extract_oauth_error_code(err_body)
        logger.error(f"Gmail OAuth token exchange HTTP {exc.code} (code={err_code}): {err_body}")
        return _gmail_error_redirect(err_code)
    except urllib.error.URLError as exc:
        logger.error(f"Gmail OAuth token exchange failed: {exc}")
        return _gmail_error_redirect("token_exchange_failed")

    refresh_token = (token_data.get("refresh_token") or "").strip()
    access_token = (token_data.get("access_token") or "").strip()
    if not refresh_token or not access_token:
        return _gmail_error_redirect("missing_refresh_token")

    profile = _http_get_json(f"{GMAIL_API_BASE}/profile", access_token)
    email_address = (profile.get("emailAddress") or "").strip().lower()
    encrypted = encrypt_key(refresh_token)

    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM user_oauth_tokens WHERE user_id = ? AND provider = 'google_gmail'",
            (user_id,),
        )
        cur.execute(
            """
            INSERT INTO user_oauth_tokens (user_id, provider, email_address, encrypted_refresh_token, scopes)
            VALUES (?, 'google_gmail', ?, ?, ?)
            """,
            (user_id, email_address, encrypted, GMAIL_SCOPE),
        )
        conn.commit()

    return RedirectResponse(url="/?view=applications&gmail=connected")


@router.delete("")
def gmail_disconnect(current_user: dict = Depends(require_authenticated_user)):
    """Disconnect Gmail OAuth for the current user."""
    user_id = int(current_user["id"])
    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM user_oauth_tokens WHERE user_id = ? AND provider = 'google_gmail'",
            (user_id,),
        )
        conn.commit()
    return {"disconnected": True}


@router.post("/sync")
def gmail_sync_now(
    days: int = Query(7, ge=1, le=30),
    current_user: dict = Depends(require_authenticated_user),
):
    """Fetch recent emails via user's connected Gmail OAuth token and enqueue review items."""
    user_id = int(current_user["id"])
    client_id, client_secret, _ = _oauth_config()
    if not client_id or not client_secret:
        raise HTTPException(status_code=503, detail="Google Gmail OAuth not configured")

    with get_db_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            """
            SELECT encrypted_refresh_token
            FROM user_oauth_tokens
            WHERE user_id = ? AND provider = 'google_gmail'
            LIMIT 1
            """,
            (user_id,),
        )
        row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Gmail account is not connected")

        refresh_token = decrypt_key(row[0])
        try:
            tok = _http_post_form(
                GOOGLE_TOKEN_URL,
                {
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                },
            )
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            err_code = _extract_oauth_error_code(err_body)
            logger.error(f"Gmail refresh token HTTP {exc.code} (code={err_code}) for user {user_id}: {err_body}")
            if err_code == "invalid_grant":
                cur.execute(
                    "DELETE FROM user_oauth_tokens WHERE user_id = ? AND provider = 'google_gmail'",
                    (user_id,),
                )
                conn.commit()
                raise HTTPException(
                    status_code=401,
                    detail="Gmail access was revoked or expired. Please reconnect Gmail.",
                )
            if err_code == "invalid_client":
                raise HTTPException(
                    status_code=502,
                    detail="Gmail OAuth client credentials are invalid. Check GOOGLE_GMAIL_CLIENT_SECRET / GOOGLE_CLIENT_SECRET on the server.",
                )
            raise HTTPException(status_code=502, detail="Failed to refresh Gmail access token")
        except urllib.error.URLError as exc:
            logger.error(f"Gmail refresh token failed for user {user_id}: {exc}")
            raise HTTPException(status_code=502, detail="Failed to refresh Gmail access token")

        access_token = (tok.get("access_token") or "").strip()
        if not access_token:
            raise HTTPException(status_code=502, detail="Missing access_token from Google")

        emails = fetch_gmail_rest_emails(access_token, days=days)
        summary = run_gmail_sync(conn, user_id=user_id, emails=emails, enqueue=True)
        now_iso = datetime.now(timezone.utc).isoformat()
        cur.execute(
            "UPDATE user_oauth_tokens SET last_synced_at = ? WHERE user_id = ? AND provider = 'google_gmail'",
            (now_iso, user_id),
        )
        conn.commit()

    return summary
