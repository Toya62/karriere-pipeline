"""Phase 1 Gmail IMAP sync, deterministic pre-filter, AI classifier, and review queue."""

from __future__ import annotations

import email
from email.header import decode_header
from email.utils import parseaddr
from datetime import datetime, timedelta, timezone
import html
import imaplib
import logging
import os
import re
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

from src.ai.router import route_ai_evaluation
from src.core.notifier import send_telegram_alert

logger = logging.getLogger(__name__)

ATS_DOMAINS: Set[str] = {
    "greenhouse.io",
    "lever.co",
    "workday.com",
    "myworkdayjobs.com",
    "personio.de",
    "smartrecruiters.com",
    "ashbyhq.com",
    "recruitee.com",
    "softgarden.io",
    "davinci.de",
    "factorial.app",
    "join.com",
    "stepstone.de",
    "linkedin.com",
}

GENERIC_JOB_BOARDS: Set[str] = {
    "linkedin.com",
    "stepstone.de",
    "join.com",
    "indeed.com",
    "xing.com",
    "glassdoor.de",
    "glassdoor.com",
}

INVALID_COMPANY_NAMES: Set[str] = {"", "nan", "none", "null", "n/a", "na", "unknown"}

CATEGORY_TO_CRM_STATUS: Dict[str, str] = {
    "INTERVIEWED": "Interviewed",
    "REJECTED": "Rejected",
}

VALID_CATEGORIES: Set[str] = {
    "INTERVIEWED",
    "REJECTED",
    "ACKNOWLEDGED",
    "ACTION_REQUIRED",
    "IGNORE",
}

_CLASSIFIER_SYSTEM_PROMPT = """You classify incoming job-application emails for a candidate CRM.
Return ONLY a JSON object with this exact schema:
{
  "category": "INTERVIEWED | REJECTED | ACKNOWLEDGED | ACTION_REQUIRED | IGNORE",
  "company": "string or null",
  "role": "string or null",
  "confidence": 0.0,
  "reason": "short 1-line summary (<= 140 chars)"
}

Rules:
- INTERVIEWED: interview invite, screening call, coding challenge, scheduling link (English or German, e.g. Einladung, Kennenlernen, Gespräch).
- REJECTED: application declined/rejected (e.g. Absage, leider, andere Bewerber, unfortunately, not moving forward).
- ACKNOWLEDGED: automated confirmation of receipt only (e.g. Bewerbung eingegangen, thank you for applying).
- ACTION_REQUIRED: recruiter asks for missing documents, salary expectation, work permit, or availability without an interview yet.
- IGNORE: newsletters, job alerts, marketing, or unrelated emails.
- confidence must be a float between 0.0 and 1.0.
"""


def _decode_mime_header(value: Optional[str]) -> str:
    if not value:
        return ""
    parts: List[str] = []
    for chunk, charset in decode_header(value):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(charset or "utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def extract_email_address(header_val: Optional[str]) -> str:
    """Return lowercased email address from a header like 'HR <hr@acme.de>'."""
    _, addr = parseaddr(header_val or "")
    return addr.strip().lower()


def extract_domain(email_or_url: Optional[str]) -> str:
    """Extract lowercased host/domain from an email address or URL."""
    val = (email_or_url or "").strip().lower()
    if not val:
        return ""
    if "@" in val and "://" not in val:
        return val.split("@", 1)[1].strip("> ")
    if "://" in val:
        host = urlparse(val).netloc.lower()
        return host[4:] if host.startswith("www.") else host
    return ""


def _domain_matches(sender_domain: str, candidate_domain: str) -> bool:
    if not sender_domain or not candidate_domain:
        return False
    return sender_domain == candidate_domain or sender_domain.endswith("." + candidate_domain)


def strip_html_and_quotes(raw_text: str, is_html: bool = False, max_chars: int = 1000) -> str:
    """Convert email body to clean plain text, remove reply quotes, and cap length."""
    text = raw_text or ""
    if is_html:
        text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", text)
        text = re.sub(r"(?is)<br\s*/?>|</p>|</div>|</li>", "\n", text)
        text = re.sub(r"(?s)<[^>]+>", " ", text)
        text = html.unescape(text)

    cleaned_lines: List[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(">"):
            continue
        if re.match(r"^(On .+ wrote:|Am .+ schrieb .+:|-+\s*Original Message\s*-+)$", stripped, re.I):
            break
        if stripped:
            cleaned_lines.append(stripped)

    collapsed = re.sub(r"\s+", " ", " ".join(cleaned_lines)).strip()
    return collapsed[:max_chars]


def resolve_sync_user_id(conn: Any, explicit_user_id: Optional[int] = None) -> int:
    """Resolve Phase 1 user_id from CLI flag, GMAIL_SYNC_USER_ID, ADMIN_EMAIL, or fallback 1."""
    if explicit_user_id is not None and explicit_user_id > 0:
        return int(explicit_user_id)

    env_uid = os.environ.get("GMAIL_SYNC_USER_ID", "").strip()
    if env_uid.isdigit() and int(env_uid) > 0:
        return int(env_uid)

    admin_email = os.environ.get("ADMIN_EMAIL", "").strip().lower()
    if admin_email:
        cur = conn.cursor()
        cur.execute("SELECT id FROM users WHERE LOWER(email) = ? LIMIT 1", (admin_email,))
        row = cur.fetchone()
        if row:
            return int(row[0])

    return 1


def load_open_applications(conn: Any, user_id: int) -> List[Dict[str, Any]]:
    """Load user's Applied/Interviewed applications (Prepared excluded)."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT a.id, a.status, a.sent_to, a.notes, j.company, j.title, j.url
        FROM applications a
        JOIN jobs j ON a.job_id = j.id
        WHERE a.user_id = ? AND a.status IN ('Applied', 'Interviewed')
        """,
        (user_id,),
    )
    app_rows = cur.fetchall()

    cur.execute(
        """
        SELECT se.application_id, se.recipient, se.subject
        FROM sent_emails se
        JOIN applications a ON se.application_id = a.id
        WHERE a.user_id = ? AND a.status IN ('Applied', 'Interviewed')
        """,
        (user_id,),
    )
    sent_map: Dict[int, List[Dict[str, str]]] = {}
    for app_id, recipient, subj in cur.fetchall():
        sent_map.setdefault(int(app_id), []).append(
            {"recipient": (recipient or "").strip().lower(), "subject": (subj or "").strip()}
        )

    results: List[Dict[str, Any]] = []
    for app_id, status, sent_to, notes, company, title, url in app_rows:
        job_domain = extract_domain(url)
        results.append(
            {
                "application_id": int(app_id),
                "status": status,
                "sent_to": (sent_to or "").strip().lower(),
                "notes": notes or "",
                "company": (company or "").strip(),
                "title": (title or "").strip(),
                "job_domain": "" if job_domain in GENERIC_JOB_BOARDS else job_domain,
                "sent_emails": sent_map.get(int(app_id), []),
            }
        )
    return results


def load_processed_message_ids(conn: Any, user_id: int) -> Set[str]:
    """Return set of already-processed RFC Message-IDs for user_id."""
    cur = conn.cursor()
    cur.execute("SELECT message_id FROM processed_emails WHERE user_id = ?", (user_id,))
    return {str(r[0]) for r in cur.fetchall() if r and r[0]}


def prefilter_email(
    email_msg: Dict[str, Any],
    open_apps: List[Dict[str, Any]],
    processed_ids: Set[str],
) -> Optional[str]:
    """
    Deterministic zero-token pre-filter.
    Returns None if already processed, or one of:
    MATCHED_SENDER | MATCHED_ATS | MATCHED_DOMAIN | MATCHED_COMPANY | SKIPPED
    """
    msg_id = (email_msg.get("message_id") or "").strip()
    if msg_id and msg_id in processed_ids:
        return None

    sender_addr = extract_email_address(email_msg.get("sender"))
    reply_to_addr = extract_email_address(email_msg.get("reply_to"))
    candidate_addrs = {a for a in (sender_addr, reply_to_addr) if a}
    candidate_domains = {extract_domain(a) for a in candidate_addrs if extract_domain(a)}

    # 1. Direct sender / sent_emails recipient match
    for app in open_apps:
        if app["sent_to"] and app["sent_to"] in candidate_addrs:
            return "MATCHED_SENDER"
        for se in app["sent_emails"]:
            if se["recipient"] and se["recipient"] in candidate_addrs:
                return "MATCHED_SENDER"

    # 2. Known ATS & job board domains
    for dom in candidate_domains:
        if any(_domain_matches(dom, ats) for ats in ATS_DOMAINS):
            return "MATCHED_ATS"

    # 3. Direct employer domain from jobs.url
    for app in open_apps:
        jdom = app["job_domain"]
        if jdom and any(_domain_matches(dom, jdom) for dom in candidate_domains):
            return "MATCHED_DOMAIN"

    # 4. Company name substring match (lowest priority, strict guards)
    haystack = f"{email_msg.get('sender', '')} {email_msg.get('subject', '')}".lower()
    for app in open_apps:
        comp = app["company"].strip().lower()
        if len(comp) < 4 or comp in INVALID_COMPANY_NAMES:
            continue
        if comp in haystack:
            return "MATCHED_COMPANY"

    return "SKIPPED"


def classify_email_with_ai(
    email_msg: Dict[str, Any],
    user_id: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Classify a pre-filtered email via route_ai_evaluation(..., task_type='matching')."""
    user_prompt = (
        f"Sender: {email_msg.get('sender', '')}\n"
        f"Subject: {email_msg.get('subject', '')}\n"
        f"Body excerpt:\n{email_msg.get('body_excerpt', '')[:1000]}"
    )
    raw = route_ai_evaluation(
        _CLASSIFIER_SYSTEM_PROMPT,
        user_prompt,
        user_id=user_id,
        task_type="matching",
    )
    if not isinstance(raw, dict):
        return None

    category = str(raw.get("category") or "IGNORE").strip().upper()
    if category not in VALID_CATEGORIES:
        category = "IGNORE"

    try:
        confidence = float(raw.get("confidence") or 0.0)
    except (TypeError, ValueError):
        confidence = 0.0
    confidence = max(0.0, min(1.0, confidence))

    company = raw.get("company")
    company_str = str(company).strip() if company else None
    role = raw.get("role")
    role_str = str(role).strip() if role else None
    reason = str(raw.get("reason") or "").strip()[:140]

    return {
        "category": category,
        "suggested_status": CATEGORY_TO_CRM_STATUS.get(category),
        "company": company_str,
        "role": role_str,
        "confidence": confidence,
        "reason": reason,
    }


def match_application(
    email_msg: Dict[str, Any],
    ai_result: Dict[str, Any],
    open_apps: List[Dict[str, Any]],
) -> Tuple[Optional[int], str]:
    """
    Resolve application_id in priority order:
    1. SENT_EMAIL (sent_emails.recipient or Re: subject)
    2. SENDER_OR_DOMAIN (applications.sent_to or jobs.url domain)
    3. COMPANY_FUZZY (extracted_company + role against open apps)
    4. UNMATCHED
    """
    sender_addr = extract_email_address(email_msg.get("sender"))
    reply_to_addr = extract_email_address(email_msg.get("reply_to"))
    addrs = {a for a in (sender_addr, reply_to_addr) if a}
    domains = {extract_domain(a) for a in addrs if extract_domain(a)}
    subj_lower = (email_msg.get("subject") or "").lower()

    # 1. sent_emails recipient or subject thread
    for app in open_apps:
        for se in app["sent_emails"]:
            if se["recipient"] and se["recipient"] in addrs:
                return app["application_id"], "SENT_EMAIL"
            if se["subject"] and len(se["subject"]) >= 6 and se["subject"].lower() in subj_lower:
                return app["application_id"], "SENT_EMAIL"

    # 2. applications.sent_to or jobs.url domain
    for app in open_apps:
        if app["sent_to"] and app["sent_to"] in addrs:
            return app["application_id"], "SENDER_OR_DOMAIN"
        jdom = app["job_domain"]
        if jdom and any(_domain_matches(dom, jdom) for dom in domains):
            return app["application_id"], "SENDER_OR_DOMAIN"

    # 3. Fuzzy company (+ optional role tie-breaker)
    ext_comp = (ai_result.get("company") or "").strip().lower()
    if len(ext_comp) >= 4 and ext_comp not in INVALID_COMPANY_NAMES:
        comp_matches = [
            app for app in open_apps
            if app["company"].strip().lower() not in INVALID_COMPANY_NAMES
            and (ext_comp in app["company"].lower() or app["company"].lower() in ext_comp)
        ]
        if len(comp_matches) == 1:
            return comp_matches[0]["application_id"], "COMPANY_FUZZY"
        if len(comp_matches) > 1 and ai_result.get("role"):
            ext_role = str(ai_result["role"]).strip().lower()
            role_matches = [m for m in comp_matches if ext_role in m["title"].lower() or m["title"].lower() in ext_role]
            if len(role_matches) == 1:
                return role_matches[0]["application_id"], "COMPANY_FUZZY"

    return None, "UNMATCHED"


def fetch_imap_emails(
    user: str,
    app_password: str,
    days: int = 7,
    mailbox: str = "INBOX",
) -> List[Dict[str, Any]]:
    """Fetch recent emails from Gmail IMAP over SSL."""
    since_str = (datetime.now(timezone.utc) - timedelta(days=max(1, days))).strftime("%d-%b-%Y")
    messages: List[Dict[str, Any]] = []

    with imaplib.IMAP4_SSL("imap.gmail.com", 993) as client:
        client.login(user, app_password)
        client.select(mailbox, readonly=True)
        status, data = client.search(None, "SINCE", since_str)
        if status != "OK" or not data or not data[0]:
            return messages

        for uid in data[0].split():
            res, msg_data = client.fetch(uid, "(RFC822)")
            if res != "OK" or not msg_data or not msg_data[0]:
                continue
            raw_bytes = msg_data[0][1]
            if not isinstance(raw_bytes, bytes):
                continue
            msg = email.message_from_bytes(raw_bytes)
            msg_id = (_decode_mime_header(msg.get("Message-ID")) or f"imap-uid-{uid.decode('ascii', 'ignore')}").strip()
            sender = _decode_mime_header(msg.get("From"))
            reply_to = _decode_mime_header(msg.get("Reply-To"))
            subject = _decode_mime_header(msg.get("Subject"))
            received_at = _decode_mime_header(msg.get("Date"))

            plain_body = ""
            html_body = ""
            if msg.is_multipart():
                for part in msg.walk():
                    ctype = (part.get_content_type() or "").lower()
                    disp = str(part.get("Content-Disposition") or "").lower()
                    if "attachment" in disp:
                        continue
                    payload = part.get_payload(decode=True)
                    if not payload:
                        continue
                    charset = part.get_content_charset() or "utf-8"
                    decoded = payload.decode(charset, errors="replace")
                    if ctype == "text/plain" and not plain_body:
                        plain_body = decoded
                    elif ctype == "text/html" and not html_body:
                        html_body = decoded
            else:
                payload = msg.get_payload(decode=True)
                if payload:
                    charset = msg.get_content_charset() or "utf-8"
                    decoded = payload.decode(charset, errors="replace")
                    if (msg.get_content_type() or "").lower() == "text/html":
                        html_body = decoded
                    else:
                        plain_body = decoded

            excerpt = (
                strip_html_and_quotes(plain_body, is_html=False)
                if plain_body
                else strip_html_and_quotes(html_body, is_html=True)
            )
            messages.append(
                {
                    "message_id": msg_id,
                    "sender": sender,
                    "reply_to": reply_to,
                    "subject": subject,
                    "received_at": received_at,
                    "body_excerpt": excerpt,
                }
            )
    return messages


def _append_ack_note(conn: Any, application_id: int, reason: str, received_date: str) -> bool:
    """Append timestamped Gmail Ack note to applications.notes without touching status."""
    cur = conn.cursor()
    cur.execute("SELECT notes FROM applications WHERE id = ?", (application_id,))
    row = cur.fetchone()
    if not row:
        return False
    existing = (row[0] or "").strip()
    tag = f"[{received_date} Gmail Ack]"
    if tag in existing:
        return False
    note_line = f"{tag} {reason}".strip()
    updated = f"{existing}\n{note_line}".strip() if existing else note_line
    cur.execute("UPDATE applications SET notes = ? WHERE id = ?", (updated, application_id))
    return True


def run_gmail_sync(
    conn: Any,
    user_id: int,
    emails: List[Dict[str, Any]],
    enqueue: bool = False,
    notify_telegram: bool = True,
) -> Dict[str, Any]:
    """
    Process fetched emails through pre-filter, AI classifier, and application matcher.
    Never modifies applications.status.
    """
    open_apps = load_open_applications(conn, user_id)
    processed_ids = load_processed_message_ids(conn, user_id)
    cur = conn.cursor()

    summary: Dict[str, Any] = {
        "total": len(emails),
        "already_processed": 0,
        "skipped": 0,
        "classified": 0,
        "queued": 0,
        "ack_notes_appended": 0,
        "items": [],
    }

    for msg in emails:
        pf = prefilter_email(msg, open_apps, processed_ids)
        if pf is None:
            summary["already_processed"] += 1
            continue

        msg_id = (msg.get("message_id") or "").strip()
        if pf == "SKIPPED":
            summary["skipped"] += 1
            if enqueue and msg_id:
                cur.execute(
                    """
                    INSERT OR IGNORE INTO processed_emails
                        (user_id, message_id, sender, subject, received_at, pre_filter_result)
                    VALUES (?, ?, ?, ?, ?, 'SKIPPED')
                    """,
                    (user_id, msg_id, msg.get("sender", ""), msg.get("subject", ""), msg.get("received_at", "")),
                )
            continue

        ai_res = classify_email_with_ai(msg, user_id=user_id)
        if not ai_res:
            continue
        summary["classified"] += 1

        app_id, match_basis = match_application(msg, ai_res, open_apps)
        item = {
            "message_id": msg_id,
            "sender": msg.get("sender", ""),
            "subject": msg.get("subject", ""),
            "pre_filter_result": pf,
            "category": ai_res["category"],
            "suggested_status": ai_res["suggested_status"],
            "confidence": ai_res["confidence"],
            "company": ai_res["company"],
            "role": ai_res["role"],
            "reason": ai_res["reason"],
            "application_id": app_id,
            "match_basis": match_basis,
        }
        summary["items"].append(item)

        if not enqueue or not msg_id:
            continue

        cur.execute(
            """
            INSERT OR IGNORE INTO processed_emails
                (user_id, message_id, sender, subject, received_at, pre_filter_result)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (user_id, msg_id, msg.get("sender", ""), msg.get("subject", ""), msg.get("received_at", ""), pf),
        )
        cur.execute(
            "SELECT id FROM processed_emails WHERE user_id = ? AND message_id = ? LIMIT 1",
            (user_id, msg_id),
        )
        pe_row = cur.fetchone()
        if not pe_row:
            continue
        pe_id = int(pe_row[0])

        cat = ai_res["category"]
        if cat == "ACKNOWLEDGED":
            # Guard: only append unconfirmed Ack note on exact sender or domain matches.
            if app_id is not None and match_basis in ("SENT_EMAIL", "SENDER_OR_DOMAIN"):
                today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
                if _append_ack_note(conn, app_id, ai_res["reason"] or msg.get("subject", ""), today_str):
                    summary["ack_notes_appended"] += 1
        elif cat in ("INTERVIEWED", "REJECTED", "ACTION_REQUIRED"):
            cur.execute("SELECT id FROM email_review_queue WHERE processed_email_id = ? LIMIT 1", (pe_id,))
            already_queued = cur.fetchone() is not None
            cur.execute(
                """
                INSERT OR IGNORE INTO email_review_queue (
                    user_id, processed_email_id, application_id, raw_category,
                    suggested_status, confidence, extracted_company, extracted_role,
                    reason, email_snippet, review_state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'PENDING')
                """,
                (
                    user_id,
                    pe_id,
                    app_id,
                    cat,
                    ai_res["suggested_status"],
                    ai_res["confidence"],
                    ai_res["company"],
                    ai_res["role"],
                    ai_res["reason"],
                    (msg.get("body_excerpt") or "")[:300],
                ),
            )
            if not already_queued:
                summary["queued"] += 1
                if notify_telegram and cat in ("INTERVIEWED", "ACTION_REQUIRED"):
                    send_telegram_alert(
                        f"[Needs Review — Unconfirmed AI Suggestion]\n"
                        f"Category: {cat}\n"
                        f"Company: {ai_res['company'] or 'Unknown'}\n"
                        f"Subject: {msg.get('subject', '')}\n"
                        f"Reason: {ai_res['reason']}\n"
                        f"Confirm in Review Queue before status changes."
                    )

    if enqueue:
        conn.commit()
    return summary
