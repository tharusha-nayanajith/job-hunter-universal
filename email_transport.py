"""Unattended SMTP + IMAP engine (Gmail App Password or custom SMTP/IMAP) with idempotent sends & reply/bounce tracking."""
import email
import imaplib
import json
import logging
import mimetypes
import os
import re
import smtplib
import uuid
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from email.message import EmailMessage
from email.utils import formatdate, parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pymupdf
from dotenv import dotenv_values
from email_resolver import evaluate_email_evidence, verified_ocr_digest

from db import (
    DB_PATH,
    extract_domain,
    get_conn,
    get_settings,
    init_db,
    now_iso,
    refresh_vacancy_groups,
    set_setting,
)

ROOT = Path(__file__).parent
logger = logging.getLogger(__name__)
ENV_PATH = ROOT / ".env"
PROFILE_PATH = ROOT / "profile.json"


def _mail_hosts() -> tuple[str, int, str, int]:
    vals = dotenv_values(ENV_PATH) if ENV_PATH.exists() else {}
    smtp_host = (vals.get("SMTP_HOST") or os.environ.get("SMTP_HOST") or "smtp.gmail.com").strip()
    smtp_port = int(vals.get("SMTP_PORT") or os.environ.get("SMTP_PORT") or 465)
    imap_host = (vals.get("IMAP_HOST") or os.environ.get("IMAP_HOST") or "imap.gmail.com").strip()
    imap_port = int(vals.get("IMAP_PORT") or os.environ.get("IMAP_PORT") or 993)
    return smtp_host, smtp_port, imap_host, imap_port


SMTP_HOST, SMTP_PORT, IMAP_HOST, IMAP_PORT = _mail_hosts()


def _candidate_display_name() -> str:
    try:
        if PROFILE_PATH.exists():
            data = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
            name = ((data.get("candidate") or {}).get("full_name") or "").strip()
            if name:
                return name
    except Exception:
        pass
    return ""


def _configured_tz(db_path: Path = DB_PATH):
    try:
        tz_name = ((get_settings(db_path).get("schedule") or {}).get("timezone") or "UTC").strip()
        return ZoneInfo(tz_name)
    except Exception:
        return timezone.utc


def load_smtp_config() -> tuple[str, str]:
    vals = dotenv_values(ENV_PATH) if ENV_PATH.exists() else {}
    user = (vals.get("GMAIL_USER") or os.environ.get("GMAIL_USER") or "").strip()
    pwd = (vals.get("GMAIL_APP_PASSWORD") or os.environ.get("GMAIL_APP_PASSWORD") or "").replace(" ", "").strip()
    return user, pwd


def mask_email(addr: str) -> str:
    if not addr or "@" not in addr or addr.startswith("@"):
        return ""
    local, dom = addr.split("@", 1)
    if len(local) <= 2:
        return f"{local[0]}*@{dom}"
    return f"{local[:2]}***@{dom}"


def save_smtp_credentials(gmail_user: str, gmail_app_password: str) -> dict:
    """Persist GMAIL_USER and GMAIL_APP_PASSWORD to local .env (never SQLite) and run live handshake."""
    user = gmail_user.strip()
    pwd = gmail_app_password.replace(" ", "").strip()
    existing = dotenv_values(ENV_PATH) if ENV_PATH.exists() else {}
    existing["GMAIL_USER"] = user
    existing["GMAIL_APP_PASSWORD"] = pwd
    lines = [f"{k}={v}" for k, v in existing.items() if v is not None]
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return test_connection()


def test_connection() -> dict:
    """Perform live SMTP + IMAP login test. Never fakes status from file presence."""
    user, pwd = load_smtp_config()
    checked_at = now_iso()
    if not user or not pwd:
        res = {
            "ok": False,
            "smtp_ok": False,
            "imap_ok": False,
            "account": mask_email(user),
            "error": "GMAIL_USER or GMAIL_APP_PASSWORD not configured yet.",
            "checked_at": checked_at,
        }
        set_setting("smtp_health", res)
        return res

    smtp_ok = False
    imap_ok = False
    errors = []
    try:
        with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=12) as srv:
            srv.login(user, pwd)
            smtp_ok = True
    except Exception as e:
        errors.append(f"SMTP: {e}")

    try:
        with imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=12) as imap:
            imap.login(user, pwd)
            imap.logout()
            imap_ok = True
    except Exception as e:
        errors.append(f"IMAP: {e}")

    res = {
        "ok": smtp_ok and imap_ok,
        "smtp_ok": smtp_ok,
        "imap_ok": imap_ok,
        "account": mask_email(user),
        "error": "; ".join(errors),
        "checked_at": checked_at,
    }
    set_setting("smtp_health", res)
    return res


def _decode_hdr(val: str | None) -> str:
    if not val:
        return ""
    parts = []
    for chunk, enc in decode_header(val):
        if isinstance(chunk, bytes):
            parts.append(chunk.decode(enc or "utf-8", errors="ignore"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def _today_sent_count(db_path: Path = DB_PATH) -> int:
    user_tz = _configured_tz(db_path)
    start_local = datetime.now(user_tz).replace(hour=0, minute=0, second=0, microsecond=0)
    start_utc = start_local.astimezone(timezone.utc).isoformat(timespec="seconds")
    with get_conn(db_path) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM sent_emails WHERE status IN ('sent','replied','bounced') AND sent_at >= ?",
            (start_utc,),
        ).fetchone()
    return int(row["cnt"] if row else 0)


def _lookup_gmail_thread_id(user: str, pwd: str, message_id: str) -> str:
    """Fetch Gmail's X-GM-THRID from Sent Mail right after SMTP accept for rock-solid reply correlation."""
    try:
        with imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=12) as imap:
            imap.login(user, pwd)
            for box in ('"[Gmail]/Sent Mail"', '"[Google Mail]/Sent Mail"', "Sent"):
                typ, _ = imap.select(box, readonly=True)
                if typ == "OK":
                    break
            else:
                return ""
            clean_mid = message_id.strip("<>")
            typ, data = imap.search(None, "HEADER", "Message-ID", clean_mid)
            if typ != "OK" or not data or not data[0]:
                return ""
            seq = data[0].split()[-1]
            typ, fdata = imap.fetch(seq, "(X-GM-THRID)")
            if typ == "OK" and fdata and fdata[0]:
                raw = fdata[0].decode("utf-8", errors="ignore") if isinstance(fdata[0], bytes) else str(fdata[0])
                m = re.search(r"X-GM-THRID\s+(\d+)", raw)
                if m:
                    return m.group(1)
    except Exception:
        pass
    return ""


def verify_pdf_attachment(pdf_path: str | Path) -> tuple[bool, str, int]:
    """Verify PDF exists, is readable, <= 2.5 MB, and exactly 1 page."""
    p = Path(pdf_path)
    if not p.exists():
        return False, f"CV PDF not found: {p}", 0
    size = p.stat().st_size
    if size > 2_600_000:
        return False, f"CV PDF exceeds 2.5 MB ({size} bytes)", 0
    try:
        doc = pymupdf.open(str(p))
        pages = len(doc)
        text_len = len(doc[0].get_text().strip()) if pages else 0
        doc.close()
    except Exception as e:
        return False, f"Invalid PDF: {e}", 0
    if pages != 1:
        return False, f"CV PDF must be exactly 1 page (got {pages})", pages
    if text_len < 200:
        return False, "CV PDF appears blank or unreadable", pages
    return True, "", pages


def send_application_email(
    job_id: int,
    to_email: str,
    subject: str,
    body_text: str,
    attachment_path: str | None = None,
    run_id: int | None = None,
    dry_run: bool = False,
    force_override: bool = False,
    db_path: Path = DB_PATH,
) -> dict:
    """
    Idempotent, guardrail-enforced direct email sender via Gmail App Password SMTP.
    Writes a lock row in sent_emails BEFORE touching SMTP so crashes never double-send.
    """
    settings = get_settings(db_path)
    to_clean = (to_email or "").strip().lower()
    user, pwd = load_smtp_config()
    if attachment_path:
        ok_pdf, pdf_error, _ = verify_pdf_attachment(attachment_path)
    else:
        ok_pdf, pdf_error = True, ""

    def blocked(reason: str) -> dict:
        return {"ok": False, "status": "blocked", "error": reason}

    # Serialize the final vacancy check and reservation across workers, including
    # manual sends to a different recipient or through a different board.
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return blocked(f"Job #{job_id} not found.")
        job = dict(row)
        evidence = evaluate_email_evidence(job, to_clean)
        decision = evidence["decision"]
        logger.info("Email verification job=%s recipient=%s decision=%s override=%s reason=%s",
                    job_id, mask_email(to_clean) if decision != "prohibited" else "",
                    decision, force_override, evidence["reason"])
        ts = now_iso()
        if not dry_run:
            conn.execute(
                """INSERT INTO email_verifications(job_id, force_override, evidence_json, created_at)
                   VALUES (?, ?, ?, ?)""",
                (job_id, int(force_override), json.dumps(evidence), ts),
            )
        if decision == "prohibited" or (not force_override and decision != "auto_eligible"):
            return blocked(f"Email verification ({decision}): {evidence['reason']}")

        group_id = job["vacancy_group_id"] or job_id
        if job["vacancy_group_id"] is None and job["status"] not in ("applied", "replied", "interview"):
            refresh_vacancy_groups(conn, preserve_applied=True)
            group_id = conn.execute("SELECT vacancy_group_id FROM jobs WHERE id=?", (job_id,)).fetchone()[0]
        # A group ID is its primary job ID. A preserved historical primary may
        # still carry the preceding group ID if it won a concurrent reservation.
        duplicate = conn.execute(
            """SELECT j.id, COALESCE(e.status, j.status) AS state
               FROM jobs j LEFT JOIN sent_emails e
                 ON e.job_id=j.id AND e.status IN ('queued', 'sent', 'replied')
               WHERE (j.vacancy_group_id=? OR j.id IN (?, ?))
                 AND (j.status IN ('applied', 'replied', 'interview') OR e.id IS NOT NULL)
               LIMIT 1""",
            (group_id, job_id, group_id),
        ).fetchone()
        if dry_run:
            conn.rollback()  # Discard any grouping updates made solely for this preview.
        if duplicate:
            return blocked(f"Duplicate application blocked: job #{duplicate['id']} in vacancy "
                           f"group #{group_id} is already {duplicate['state']}.")
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='dispatch_attempts'").fetchone():
            attempted = conn.execute(
                """SELECT a.job_id FROM dispatch_attempts a JOIN jobs j ON j.id=a.job_id
                   WHERE (j.vacancy_group_id=? OR j.id IN (?,?)) AND a.state!='blocked'
                     AND (a.route='portal' OR a.state IN ('unknown','confirmed') OR a.job_id!=?)
                   LIMIT 1""", (group_id, job_id, group_id, job_id)
            ).fetchone()
            if attempted:
                return blocked(f"Application already attempted for job #{attempted[0]}.")

        domain = extract_domain(to_clean)
        if not force_override and not dry_run:
            if settings.get("paused"):
                return blocked("Autopilot is currently paused.")
            company_low = (job.get("company") or "").lower()
            if any(p.lower() in company_low for p in settings.get("protected_companies", []) if p):
                return blocked(f"Protected company ({job.get('company')}) requires manual approval.")
            if domain not in ("gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "live.com"):
                cooldown = timedelta(days=int(settings.get("company_cooldown_days", 14)))
                cutoff = (datetime.now(timezone.utc) - cooldown).isoformat(timespec="seconds")
                recent = conn.execute(
                    """SELECT job_id, sent_at FROM sent_emails
                       WHERE company_domain=? AND status IN ('sent','replied') AND sent_at >= ?""",
                    (domain, cutoff),
                ).fetchone()
                if recent:
                    return blocked(f"Company cooldown active for {domain} (last sent "
                                   f"{recent['sent_at'][:10]} on job #{recent['job_id']}).")
            daily_cap = int(settings.get("daily_send_cap", 10))
            used_today = _today_sent_count(db_path)
            if used_today >= daily_cap:
                return blocked(f"Daily send limit reached ({used_today}/{daily_cap}).")

        if not ok_pdf:
            return blocked(pdf_error)
        if dry_run:
            return {"ok": True, "status": "dry_run", "message_id": f"<dryrun-jh-{job_id}@gmail.com>",
                    "error": "", "smtp_configured": bool(user and pwd), "verification": evidence}
        if not user or not pwd:
            return blocked("Gmail App Password not configured. Go to Sources -> Configure Gmail SMTP.")

        msg_id = f"<jh-{job_id}-{uuid.uuid4().hex[:12]}@gmail.com>"
        # Remove previous failed attempt for same (job_id, to_email) if retrying
        conn.execute(
            "DELETE FROM sent_emails WHERE job_id = ? AND to_email = ? AND status IN ('failed','drafted')",
            (job_id, to_clean),
        )
        cur = conn.execute(
            """INSERT INTO sent_emails
               (job_id, run_id, transport, to_email, company_domain, subject, body_text,
                attachment_path, message_id, status, created_at)
               VALUES (?, ?, 'smtp', ?, ?, ?, ?, ?, ?, 'queued', ?)""",
            (job_id, run_id, to_clean, domain, subject, body_text, attachment_path or "", msg_id, ts),
        )
        sent_row_id = int(cur.lastrowid)

    # 7. Build RFC 5322 MIME email & send via SMTP_SSL
    smtp_host, smtp_port, _, _ = _mail_hosts()
    sender_name = _candidate_display_name()
    msg = EmailMessage()
    msg["From"] = f"{sender_name} <{user}>" if sender_name else user
    msg["To"] = to_clean
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = msg_id
    msg.set_content(body_text)

    if attachment_path:
        p = Path(attachment_path)
        ctype, _ = mimetypes.guess_type(str(p))
        maintype, subtype = (ctype or "application/pdf").split("/", 1)
        msg.add_attachment(p.read_bytes(), maintype=maintype, subtype=subtype, filename=p.name)

    try:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=20) as srv:
            srv.login(user, pwd)
            srv.send_message(msg)
    except Exception as e:
        with get_conn(db_path) as conn:
            conn.execute(
                "UPDATE sent_emails SET status='failed', error_text=?, last_event_at=? WHERE id=?",
                (str(e), now_iso(), sent_row_id),
            )
        return {"ok": False, "status": "failed", "message_id": msg_id, "error": str(e)}

    sent_at = now_iso()
    thread_id = _lookup_gmail_thread_id(user, pwd, msg_id)
    with get_conn(db_path) as conn:
        conn.execute(
            """UPDATE sent_emails
               SET status='sent', gmail_thread_id=?, sent_at=?, last_event_at=?, error_text=''
               WHERE id=?""",
            (thread_id, sent_at, sent_at, sent_row_id),
        )
        if evidence["email_verified"]:
            if digest := verified_ocr_digest(job):
                evidence["verified_ocr_sha256"] = digest
            conn.execute(
                """UPDATE jobs SET apply_type='email', apply_target=?, channel='direct_email',
                       captcha_gated=0, company_domain=?, email_verified=1, email_evidence_json=?
                   WHERE id=?""",
                (to_clean, domain, json.dumps(evidence), job_id),
            )
        note = f"{'Manually' if force_override else 'Automatically'} sent via Gmail SMTP ({msg_id})"
        conn.execute(
            """UPDATE jobs SET status='applied', submitted_at=?, updated_at=?,
                   notes=CASE WHEN COALESCE(notes,'')='' THEN ? ELSE notes || ' | ' || ? END
               WHERE id=?""",
            (sent_at, sent_at, note, note, job_id),
        )

    return {
        "ok": True,
        "status": "sent",
        "sent_email_id": sent_row_id,
        "message_id": msg_id,
        "gmail_thread_id": thread_id,
        "sent_at": sent_at,
        "error": "",
    }


def _extract_plain_snippet(raw_bytes: bytes) -> str:
    try:
        parsed = email.message_from_bytes(raw_bytes)
        if parsed.is_multipart():
            for part in parsed.walk():
                if part.get_content_type() == "text/plain" and not part.get_filename():
                    payload = part.get_payload(decode=True) or b""
                    text = payload.decode(part.get_content_charset() or "utf-8", errors="ignore")
                    return re.sub(r"\s+", " ", text).strip()[:500]
        else:
            payload = parsed.get_payload(decode=True) or b""
            text = payload.decode(parsed.get_content_charset() or "utf-8", errors="ignore")
            return re.sub(r"\s+", " ", text).strip()[:500]
    except Exception:
        pass
    return ""


def _classify_inbound(from_email: str, subject: str, snippet: str, headers_blob: str) -> str:
    fl = from_email.lower()
    sl = subject.lower()
    bl = snippet.lower()
    hl = headers_blob.lower()

    if "mailer-daemon" in fl or "postmaster@" in fl or "delivery status notification" in sl or "address not found" in bl or "550 5.1.1" in bl:
        return "bounce"
    if "auto-submitted: auto-replied" in hl or "we have received your application" in bl or "thank you for applying" in bl or "out of office" in sl:
        return "auto_ack"
    if any(k in bl or k in sl for k in ("interview", "schedule a call", "technical assessment", "coding challenge", "shortlisted", "next round", "calendly")):
        return "interview"
    if any(k in bl for k in ("unfortunately", "not moving forward", "other candidates", "regret to inform", "decided not to proceed")):
        return "rejection"
    return "human_reply"


def sync_replies_and_bounces(db_path: Path = DB_PATH) -> dict:
    """Poll Gmail INBOX incrementally via IMAP X-GM-THRID + In-Reply-To to detect recruiter replies & bounces."""
    init_db(db_path)
    user, pwd = load_smtp_config()
    if not user or not pwd:
        return {"ok": False, "new_events": 0, "checked_messages": 0, "error": "SMTP/IMAP not configured."}

    with get_conn(db_path) as conn:
        sent_rows = [
            dict(r)
            for r in conn.execute(
                "SELECT id, job_id, to_email, company_domain, message_id, gmail_thread_id FROM sent_emails WHERE status IN ('sent','replied')"
            ).fetchall()
        ]
    if not sent_rows:
        return {"ok": True, "new_events": 0, "checked_messages": 0, "error": ""}

    by_thread = {r["gmail_thread_id"]: r for r in sent_rows if r.get("gmail_thread_id")}
    by_mid = {(r["message_id"] or "").strip("<>"): r for r in sent_rows if r.get("message_id")}
    by_domain = {}
    for r in sent_rows:
        dom = r.get("company_domain") or ""
        if dom and dom not in ("gmail.com", "yahoo.com", "outlook.com"):
            by_domain.setdefault(dom, r)

    settings = get_settings(db_path)
    saved_uidval = str(settings.get("imap_uidvalidity") or "")
    saved_last_uid = int(settings.get("imap_last_uid") or 0)

    new_events = 0
    checked = 0
    try:
        with imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT, timeout=20) as imap:
            imap.login(user, pwd)
            typ, _ = imap.select("INBOX", readonly=True)
            if typ != "OK":
                return {"ok": False, "new_events": 0, "checked_messages": 0, "error": "Could not select INBOX"}
            uidval = (imap.response("UIDVALIDITY")[1] or [b""])[0].decode("utf-8", errors="ignore")
            if uidval != saved_uidval:
                saved_last_uid = 0

            if saved_last_uid > 0:
                typ, data = imap.uid("SEARCH", None, f"UID {saved_last_uid + 1}:*")
            else:
                # First run: look back 14 days
                since_str = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%d-%b-%Y")
                typ, data = imap.uid("SEARCH", None, f"SINCE {since_str}")

            uids = [u.decode() for u in (data[0].split() if (typ == "OK" and data and data[0]) else [])]
            # Filter strictly > saved_last_uid
            uids = [u for u in uids if u.isdigit() and int(u) > saved_last_uid]
            max_uid = saved_last_uid

            for uid in uids[-80:]:
                checked += 1
                max_uid = max(max_uid, int(uid))
                typ, fdata = imap.uid("FETCH", uid, "(X-GM-THRID BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE IN-REPLY-TO REFERENCES AUTO-SUBMITTED)])")
                if typ != "OK" or not fdata or not fdata[0]:
                    continue
                meta_raw = fdata[0][0].decode("utf-8", errors="ignore") if isinstance(fdata[0], tuple) else str(fdata[0])
                hdr_bytes = fdata[0][1] if isinstance(fdata[0], tuple) and len(fdata[0]) > 1 else b""
                hdr_str = hdr_bytes.decode("utf-8", errors="ignore")
                parsed_hdr = email.message_from_bytes(hdr_bytes)

                thrid_m = re.search(r"X-GM-THRID\s+(\d+)", meta_raw)
                thrid = thrid_m.group(1) if thrid_m else ""
                from_hdr = _decode_hdr(parsed_hdr.get("From"))
                from_m = re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", from_hdr)
                from_email = from_m.group(0).lower() if from_m else from_hdr.lower()
                if from_email == user.lower():
                    continue  # Ignore our own sent echo

                subj = _decode_hdr(parsed_hdr.get("Subject"))
                in_reply = (parsed_hdr.get("In-Reply-To") or "").strip("<>")
                refs = parsed_hdr.get("References") or ""

                matched = None
                if thrid and thrid in by_thread:
                    matched = by_thread[thrid]
                elif in_reply and in_reply in by_mid:
                    matched = by_mid[in_reply]
                else:
                    for mid, rec in by_mid.items():
                        if mid and mid in refs:
                            matched = rec
                            break
                if not matched:
                    from_dom = extract_domain(from_email)
                    if from_dom in by_domain:
                        matched = by_domain[from_dom]
                if not matched and ("mailer-daemon" in from_email or "postmaster@" in from_email):
                    # Fetch full body to match bounced address
                    typ_b, bdata = imap.uid("FETCH", uid, "(BODY.PEEK[])")
                    raw_full = bdata[0][1] if (typ_b == "OK" and bdata and isinstance(bdata[0], tuple)) else b""
                    full_txt = raw_full.decode("utf-8", errors="ignore").lower()
                    for rec in sent_rows:
                        if rec["to_email"].lower() in full_txt:
                            matched = rec
                            break
                    if not matched:
                        continue
                    snippet = _extract_plain_snippet(raw_full)
                elif matched:
                    typ_b, bdata = imap.uid("FETCH", uid, "(BODY.PEEK[])")
                    raw_full = bdata[0][1] if (typ_b == "OK" and bdata and isinstance(bdata[0], tuple)) else b""
                    snippet = _extract_plain_snippet(raw_full)
                else:
                    continue

                ev_type = _classify_inbound(from_email, subj, snippet, hdr_str)
                try:
                    rec_dt = parsedate_to_datetime(parsed_hdr.get("Date")).astimezone(timezone.utc).isoformat(timespec="seconds")
                except Exception:
                    rec_dt = now_iso()

                with get_conn(db_path) as conn:
                    cur = conn.execute(
                        """INSERT OR IGNORE INTO email_events
                           (sent_email_id, job_id, imap_uid, gmail_thread_id, event_type,
                            from_email, subject, snippet, received_at, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (matched["id"], matched["job_id"], uid, thrid, ev_type, from_email, subj, snippet, rec_dt, now_iso()),
                    )
                    if cur.rowcount > 0:
                        new_events += 1
                        if ev_type == "bounce":
                            conn.execute("UPDATE sent_emails SET status='bounced', last_event_at=? WHERE id=?", (rec_dt, matched["id"]))
                            conn.execute("UPDATE jobs SET status='bounced', updated_at=? WHERE id=?", (now_iso(), matched["job_id"]))
                        elif ev_type == "interview":
                            conn.execute("UPDATE sent_emails SET status='replied', last_event_at=? WHERE id=?", (rec_dt, matched["id"]))
                            conn.execute("UPDATE jobs SET status='interview', updated_at=? WHERE id=?", (now_iso(), matched["job_id"]))
                        elif ev_type == "human_reply":
                            conn.execute("UPDATE sent_emails SET status='replied', last_event_at=? WHERE id=?", (rec_dt, matched["id"]))
                            conn.execute("UPDATE jobs SET status='replied', updated_at=? WHERE id=? AND status='applied'", (now_iso(), matched["job_id"]))

            set_setting("imap_uidvalidity", uidval, db_path)
            set_setting("imap_last_uid", max_uid, db_path)
            imap.logout()
    except Exception as e:
        return {"ok": False, "new_events": new_events, "checked_messages": checked, "error": str(e)}

    return {"ok": True, "new_events": new_events, "checked_messages": checked, "error": ""}


if __name__ == "__main__":
    print(json.dumps(test_connection(), indent=2))
