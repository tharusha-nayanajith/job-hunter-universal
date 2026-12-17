"""FastAPI backend + SSE event stream + CV Onboarding API + SPA static server for Job Hunter Universal."""
import asyncio
import json
import os
import threading
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import pymupdf
import uvicorn
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict

from autopilot import (
    EVENT_BUS,
    build_cover_email,
    get_active_run_id,
    prepare_job_cv,
    request_cancel,
    trigger_run_async,
)
from build_cv import build_universal_cv
from collect import SOURCE_FETCHERS, import_manual_job, load_profile
from cv_parser import parse_cv, save_profile
from db import (
    DB_PATH,
    PROFILE_PATH,
    backfill_metadata,
    get_conn,
    get_settings,
    infer_channel,
    init_db,
    now_iso,
    save_settings,
    set_setting,
    update_job,
)
from email_transport import (
    load_smtp_config,
    mask_email,
    save_smtp_credentials,
    send_application_email,
    sync_replies_and_bounces,
    test_connection,
)
from llm_client import is_llm_configured
from prefill_browser import PrefillError, compute_prefill_capability, prefill_job_in_chrome

ROOT = Path(__file__).parent
WEB_DIST = ROOT / "web" / "dist"

_STOP_TICKER = threading.Event()


def _user_tz(settings: dict | None = None):
    s = settings if settings is not None else get_settings()
    tz_name = ((s.get("schedule") or {}).get("timezone") or "UTC").strip()
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return timezone.utc


def _next_scheduled_iso(schedule: dict) -> str | None:
    if not schedule or not schedule.get("enabled"):
        return None
    days_map = {"Mon": 0, "Tue": 1, "Wed": 2, "Thu": 3, "Fri": 4, "Sat": 5, "Sun": 6}
    allowed = {days_map[d] for d in (schedule.get("days") or []) if d in days_map}
    if not allowed:
        return None
    hh, mm = (schedule.get("time") or "08:30").split(":")[:2]
    try:
        tz = ZoneInfo((schedule.get("timezone") or "UTC").strip())
    except Exception:
        tz = timezone.utc
    now_local = datetime.now(tz)
    for offset in range(8):
        cand = (now_local + timedelta(days=offset)).replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
        if cand.weekday() in allowed and cand > now_local:
            return cand.isoformat(timespec="seconds")
    return None


def _background_scheduler_loop() -> None:
    """Lightweight in-process ticker: fires daily scheduled run + 15-min IMAP reply sync."""
    last_reply_sync = 0.0
    last_sched_date = ""
    while not _STOP_TICKER.wait(30.0):
        try:
            settings = get_settings()
            now_local = datetime.now(_user_tz(settings))

            # 1. Scheduled daily run check
            sched = settings.get("schedule") or {}
            if sched.get("enabled") and not settings.get("paused"):
                day_abbr = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"][now_local.weekday()]
                target_hm = (sched.get("time") or "08:30")[:5]
                cur_hm = now_local.strftime("%H:%M")
                today_key = now_local.strftime("%Y-%m-%d")
                if day_abbr in (sched.get("days") or []) and cur_hm == target_hm and last_sched_date != today_key:
                    last_sched_date = today_key
                    if get_active_run_id() is None:
                        trigger_run_async(run_type="full_cycle", trigger="cron")

            # 2. 15-minute IMAP reply & bounce poll
            if time.time() - last_reply_sync >= 900:
                last_reply_sync = time.time()
                user, pwd = load_smtp_config()
                if user and pwd and get_active_run_id() is None:
                    res = sync_replies_and_bounces()
                    if res.get("new_events", 0) > 0:
                        EVENT_BUS.publish("email.replied", res)
        except Exception:
            pass


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    backfill_metadata()
    _STOP_TICKER.clear()
    t = threading.Thread(target=_background_scheduler_loop, daemon=True)
    t.start()
    yield
    _STOP_TICKER.set()


app = FastAPI(title="Job Hunter Universal API", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:8787", "http://localhost:8787"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _today_start_utc() -> str:
    start_local = datetime.now(_user_tz()).replace(hour=0, minute=0, second=0, microsecond=0)
    return start_local.astimezone(timezone.utc).isoformat(timespec="seconds")


@app.get("/api/health")
def api_health():
    return {"ok": True, "service": "job-hunter-universal"}


def _onboarding_status_payload() -> dict[str, Any]:
    profile = load_profile()
    cand = profile.get("candidate") or {}
    prefs = profile.get("preferences") or {}
    settings = get_settings()
    skills = cand.get("skills")
    if isinstance(skills, dict):
        skills_count = sum(len(v) for v in skills.values() if isinstance(v, list))
    elif isinstance(skills, list):
        skills_count = len(skills)
    else:
        skills_count = 0
    configured = bool(PROFILE_PATH.exists() and (profile.get("configured") or cand.get("full_name")))
    return {
        "configured": configured,
        "candidate_name": cand.get("full_name") or "",
        "headline": cand.get("headline") or "",
        "location": cand.get("location") or "",
        "seniority": prefs.get("seniority") or "junior",
        "tracks": prefs.get("target_tracks") or [],
        "skills_count": skills_count,
        "llm_configured": is_llm_configured(),
        "enabled_sources": settings.get("enabled_sources") or [],
        "timezone": (settings.get("schedule") or {}).get("timezone") or "UTC",
    }


@app.get("/api/onboarding/status")
def api_onboarding_status():
    return _onboarding_status_payload()


@app.post("/api/onboarding/parse-cv")
async def api_onboarding_parse_cv(request: Request):
    """Upload a CV (.pdf, .docx, .txt, .md) via multipart/form-data OR send JSON {raw_text, filename}."""
    ctype = (request.headers.get("content-type") or "").lower()
    raw_text = ""
    file_bytes: bytes | None = None
    filename = ""

    if "multipart/form-data" in ctype:
        form = await request.form()
        upload = form.get("file")
        if upload is not None and hasattr(upload, "read"):
            file_bytes = await upload.read()
            filename = getattr(upload, "filename", "") or "resume.pdf"
            if len(file_bytes) > 8_000_000:
                raise HTTPException(status_code=413, detail="CV file exceeds 8 MB limit.")
        raw_text = str(form.get("raw_text") or "")
    else:
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="Expected multipart file upload or JSON with raw_text.")
        raw_text = str(body.get("raw_text") or "")
        filename = str(body.get("filename") or "resume.txt")

    try:
        return parse_cv(raw_text=raw_text, file_bytes=file_bytes, filename=filename)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"CV parsing failed: {e}")


@app.post("/api/onboarding/apply")
async def api_onboarding_apply(request: Request):
    """Save reviewed candidate profile & auto-adapted preferences/sources/timezone into the live system."""
    body = await request.json()
    cand = body.get("candidate")
    prefs = body.get("preferences")
    if not isinstance(cand, dict) or not (cand.get("full_name") or "").strip():
        raise HTTPException(status_code=422, detail="candidate.full_name is required.")

    current = load_profile()
    merged_profile = {
        "configured": True,
        "candidate": cand,
        "preferences": prefs if isinstance(prefs, dict) else (current.get("preferences") or {}),
    }
    save_profile(merged_profile, PROFILE_PATH)

    db_patch: dict[str, Any] = {}
    if isinstance(body.get("enabled_sources"), list) and body["enabled_sources"]:
        db_patch["enabled_sources"] = [str(s) for s in body["enabled_sources"]]
    tz_val = (body.get("timezone") or cand.get("timezone") or "").strip()
    if tz_val:
        cur_sched = dict(get_settings().get("schedule") or {})
        cur_sched["timezone"] = tz_val
        db_patch["schedule"] = cur_sched
    if db_patch:
        save_settings(db_patch)

    EVENT_BUS.publish("autopilot.changed", {"configured": True, "candidate_name": cand.get("full_name")})
    return {
        "ok": True,
        "status": _onboarding_status_payload(),
        "profile": merged_profile,
    }


@app.get("/api/profile/sample-cv")
def api_profile_sample_cv():
    """Render and serve a live 1-page ATS PDF preview built strictly from the user's current profile.json."""
    profile = load_profile()
    cand = profile.get("candidate") or {}
    if not (cand.get("full_name") or "").strip():
        raise HTTPException(status_code=404, detail="Upload and save your CV first to generate a sample PDF.")
    res = build_universal_cv(
        profile=profile,
        company="Sample",
        role=cand.get("headline") or "Preview",
    )
    pdf_path = Path(res["pdf_path"])
    if not pdf_path.exists():
        raise HTTPException(status_code=500, detail="Could not render sample CV PDF.")
    return FileResponse(str(pdf_path), media_type="application/pdf", filename=pdf_path.name, content_disposition_type="inline")


def _pdf_page_count(path_str: str | None) -> int | None:
    if not path_str:
        return None
    p = Path(path_str)
    if not p.exists():
        return None
    try:
        doc = pymupdf.open(str(p))
        n = len(doc)
        doc.close()
        return n
    except Exception:
        return None


def _row_to_summary(row: dict, protected_lower: list[str], latest_email: dict | None = None, latest_reply: str = "") -> dict:
    cv_path = row.get("tailored_cv_path") or ""
    has_cv = bool(cv_path and Path(cv_path).exists())
    comp_low = (row.get("company") or "").lower()
    is_prot = any(p in comp_low for p in protected_lower if p)
    prefill_avail, prefill_mode, prefill_reason = compute_prefill_capability(row, protected_lower)
    return {
        "id": row["id"],
        "company": row.get("company") or "",
        "title": row.get("title") or "",
        "location": row.get("location") or "",
        "source": row.get("source") or "",
        "url": row.get("url") or "",
        "apply_type": row.get("apply_type") or "unknown",
        "apply_target": row.get("apply_target") or "",
        "channel": row.get("channel") or "unknown",
        "captcha_gated": bool(row.get("captcha_gated")),
        "company_domain": row.get("company_domain") or "",
        "protected_company": is_prot,
        "pre_score": row.get("pre_score") or 0.0,
        "llm_score": row.get("llm_score"),
        "track": row.get("track") or "applied_ai",
        "status": row.get("status") or "new",
        "reject_reason": row.get("reject_reason") or "",
        "notes": row.get("notes") or "",
        "has_cv": has_cv,
        "cv_pages": 1 if has_cv else None,
        "submitted_at": row.get("submitted_at"),
        "first_seen_at": row.get("first_seen_at"),
        "updated_at": row.get("updated_at"),
        "latest_email_status": (latest_email or {}).get("status") or ("drafted" if row.get("status") == "drafted" else ""),
        "latest_reply_snippet": latest_reply,
        "prefill_available": prefill_avail,
        "prefill_mode": prefill_mode,
        "prefill_reason": prefill_reason,
        "email_verified": bool(row.get("email_verified")),
        "vacancy_group_id": row.get("vacancy_group_id"),
        "duplicate_of": row.get("duplicate_of"),
    }


def _row_to_run(row: dict) -> dict:
    try:
        stats = json.loads(row.get("stats_json") or "{}")
    except Exception:
        stats = {}
    return {
        "id": row["id"],
        "run_type": row["run_type"],
        "trigger": row["trigger"],
        "source": stats.get("only_source"),
        "status": row["status"],
        "stage": row["stage"],
        "started_at": row["started_at"],
        "finished_at": row.get("finished_at"),
        "stats": {
            "discovered": stats.get("discovered", 0),
            "duplicates": stats.get("duplicates", 0),
            "reviewed": stats.get("reviewed", 0),
            "filtered": stats.get("filtered", 0),
            "cvs_generated": stats.get("cvs_generated", 0),
            "submitted": stats.get("submitted", 0),
            "assist": stats.get("assist", 0),
            "failed": stats.get("failed", 0),
        },
        "error_text": row.get("error_text") or "",
    }


# ==================== 1. OVERVIEW ====================
@app.get("/api/overview")
def api_overview():
    settings = get_settings()
    protected_lower = [p.lower() for p in settings.get("protected_companies", [])]
    start_today = _today_start_utc()
    user, pwd = load_smtp_config()
    smtp_health = settings.get("smtp_health") or {}
    smtp_connected = bool(user and pwd and smtp_health.get("ok", True))

    with get_conn() as conn:
        counts_by_status = {r["status"]: r["cnt"] for r in conn.execute("SELECT status, COUNT(*) as cnt FROM jobs GROUP BY status").fetchall()}
        total_jobs = sum(counts_by_status.values())

        auto_sent_email_today = conn.execute(
            "SELECT COUNT(*) as c FROM sent_emails WHERE status IN ('sent','replied','bounced') AND sent_at >= ?",
            (start_today,),
        ).fetchone()["c"]
        auto_sent_ats_today = conn.execute(
            "SELECT COUNT(*) as c FROM jobs WHERE status='applied' AND channel='open_ats' AND submitted_at >= ?",
            (start_today,),
        ).fetchone()["c"]
        auto_sent_today = auto_sent_email_today + auto_sent_ats_today

        filtered_today = conn.execute(
            "SELECT COUNT(*) as c FROM jobs WHERE status='rejected' AND updated_at >= ?",
            (start_today,),
        ).fetchone()["c"]
        top_rr_row = conn.execute(
            "SELECT reject_reason, COUNT(*) as c FROM jobs WHERE status='rejected' AND COALESCE(reject_reason,'') != '' GROUP BY reject_reason ORDER BY c DESC LIMIT 1"
        ).fetchone()
        top_reject_reason = top_rr_row["reject_reason"][:60] if top_rr_row else "No rejections"

        replies_count = conn.execute(
            "SELECT COUNT(*) as c FROM email_events WHERE event_type IN ('human_reply','interview')"
        ).fetchone()["c"]
        interviews_count = conn.execute(
            "SELECT COUNT(*) as c FROM email_events WHERE event_type = 'interview'"
        ).fetchone()["c"]

        active_run_id = get_active_run_id()
        active_run = None
        if active_run_id is not None:
            ar = conn.execute("SELECT * FROM runs WHERE id = ?", (active_run_id,)).fetchone()
            if ar:
                active_run = _row_to_run(dict(ar))
        last_run_row = conn.execute("SELECT started_at FROM runs ORDER BY id DESC LIMIT 1").fetchone()
        last_run_at = last_run_row["started_at"] if last_run_row else conn.execute("SELECT MAX(updated_at) as m FROM jobs").fetchone()["m"]

        recent_rows = [
            dict(r)
            for r in conn.execute(
                """SELECT * FROM jobs
                   WHERE status IN ('applied','replied','interview','bounced','drafted','needs_review','shortlisted')
                   ORDER BY COALESCE(submitted_at, updated_at) DESC, id DESC
                   LIMIT 25"""
            ).fetchall()
        ]
        recent_activity = [_row_to_summary(r, protected_lower) for r in recent_rows]

    daily_cap = int(settings.get("daily_send_cap", 10))
    mode = settings.get("mode", "draft_only")
    paused = bool(settings.get("paused", False))
    if active_run is not None:
        state = "running"
    elif paused or mode == "paused":
        state = "paused"
    elif mode == "automatic" and not (user and pwd):
        state = "connection_blocked"
    elif mode == "automatic" and auto_sent_today >= daily_cap:
        state = "daily_limit_reached"
    elif mode == "automatic":
        state = "scheduled"
    elif not (user and pwd):
        state = "draft_mode"
    else:
        state = "draft_mode"

    return {
        "autopilot": {
            "mode": mode,
            "paused": paused,
            "state": state,
            "running": active_run is not None,
            "active_run": active_run,
            "next_scheduled_run": _next_scheduled_iso(settings.get("schedule") or {}),
            "last_run_at": last_run_at,
            "smtp_connected": smtp_connected,
            "smtp_account": mask_email(user),
        },
        "kpis": {
            "auto_sent_today": auto_sent_today,
            "auto_sent_email_today": auto_sent_email_today,
            "auto_sent_ats_today": auto_sent_ats_today,
            "daily_cap": daily_cap,
            "needs_assist": counts_by_status.get("needs_review", 0),
            "replies_count": replies_count,
            "interviews_count": interviews_count,
            "filtered_today": filtered_today,
            "top_reject_reason": top_reject_reason,
            "all_time_applied": counts_by_status.get("applied", 0) + counts_by_status.get("replied", 0) + counts_by_status.get("interview", 0),
            "all_time_drafted": counts_by_status.get("drafted", 0),
            "all_time_needs_review": counts_by_status.get("needs_review", 0),
            "total_jobs": total_jobs,
        },
        "recent_activity": recent_activity,
    }


# ==================== 2. JOBS PIPELINE ====================
@app.get("/api/jobs")
def api_jobs(
    tab: str = Query("all"),
    status: str = Query(""),
    channel: str = Query(""),
    source: str = Query(""),
    track: str = Query(""),
    min_score: float | None = Query(None),
    q: str = Query(""),
    date_range: str = Query("all"),
    limit: int = Query(50, ge=1, le=250),
    offset: int = Query(0, ge=0),
):
    settings = get_settings()
    protected_lower = [p.lower() for p in settings.get("protected_companies", [])]

    with get_conn() as conn:
        counts = {
            "all": conn.execute("SELECT COUNT(*) as c FROM jobs").fetchone()["c"],
            "auto_sent": conn.execute("SELECT COUNT(*) as c FROM jobs WHERE status IN ('applied','replied','interview','bounced')").fetchone()["c"],
            "replies": conn.execute("SELECT COUNT(*) as c FROM jobs WHERE status IN ('replied','interview')").fetchone()["c"],
            "assist": conn.execute("SELECT COUNT(*) as c FROM jobs WHERE status = 'needs_review'").fetchone()["c"],
            "review": conn.execute("SELECT COUNT(*) as c FROM jobs WHERE status IN ('drafted','shortlisted','needs_review')").fetchone()["c"],
            "rejected": conn.execute("SELECT COUNT(*) as c FROM jobs WHERE status IN ('rejected','skipped')").fetchone()["c"],
        }

        where = ["1=1"]
        params: list[Any] = []

        if tab == "auto_sent":
            where.append("status IN ('applied','replied','interview','bounced')")
        elif tab == "replies":
            where.append("status IN ('replied','interview')")
        elif tab == "assist":
            where.append("status = 'needs_review'")
        elif tab == "review":
            where.append("status IN ('drafted','shortlisted','needs_review')")
        elif tab == "rejected":
            where.append("status IN ('rejected','skipped')")

        if status:
            where.append("status = ?")
            params.append(status)
        if channel:
            where.append("channel = ?")
            params.append(channel)
        if source:
            where.append("(source = ? OR source LIKE ?)")
            params.extend([source, f"{source}:%"])
        if track:
            where.append("track = ?")
            params.append(track)
        if min_score is not None:
            where.append("COALESCE(llm_score, pre_score) >= ?")
            params.append(min_score)
        if q:
            like = f"%{q.strip()}%"
            where.append("(title LIKE ? OR company LIKE ? OR apply_target LIKE ? OR reject_reason LIKE ?)")
            params.extend([like, like, like, like])
        if date_range == "today":
            where.append("COALESCE(submitted_at, updated_at) >= ?")
            params.append(_today_start_utc())
        elif date_range == "7d":
            where.append("COALESCE(submitted_at, updated_at) >= ?")
            params.append((datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec="seconds"))
        elif date_range == "30d":
            where.append("COALESCE(submitted_at, updated_at) >= ?")
            params.append((datetime.now(timezone.utc) - timedelta(days=30)).isoformat(timespec="seconds"))

        where_sql = " AND ".join(where)
        total = conn.execute(f"SELECT COUNT(*) as c FROM jobs WHERE {where_sql}", params).fetchone()["c"]
        rows = [
            dict(r)
            for r in conn.execute(
                f"""SELECT * FROM jobs
                    WHERE {where_sql}
                    ORDER BY COALESCE(submitted_at, updated_at) DESC, COALESCE(llm_score, pre_score) DESC, id DESC
                    LIMIT ? OFFSET ?""",
                (*params, limit, offset),
            ).fetchall()
        ]

        # Attach latest email & reply snippet per job
        items = []
        for r in rows:
            se = conn.execute(
                "SELECT status, sent_at FROM sent_emails WHERE job_id = ? ORDER BY id DESC LIMIT 1",
                (r["id"],),
            ).fetchone()
            ev = conn.execute(
                "SELECT snippet FROM email_events WHERE job_id = ? ORDER BY received_at DESC LIMIT 1",
                (r["id"],),
            ).fetchone()
            items.append(_row_to_summary(r, protected_lower, dict(se) if se else None, ev["snippet"] if ev else ""))

    return {"items": items, "total": total, "counts": counts}


# ==================== 3. JOB DETAIL & INSPECTOR ====================
@app.get("/api/jobs/{job_id}")
def api_job_detail(job_id: int):
    settings = get_settings()
    profile = load_profile()
    protected_lower = [p.lower() for p in settings.get("protected_companies", [])]

    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        d = dict(row)
        sent = conn.execute("SELECT * FROM sent_emails WHERE job_id = ? ORDER BY id DESC LIMIT 1", (job_id,)).fetchone()
        sent_d = dict(sent) if sent else None
        ev_rows = [
            dict(r)
            for r in conn.execute("SELECT * FROM email_events WHERE job_id = ? ORDER BY received_at DESC", (job_id,)).fetchall()
        ]

    summary = _row_to_summary(d, protected_lower, sent_d, ev_rows[0]["snippet"] if ev_rows else "")
    cv_path = Path(d.get("tailored_cv_path") or "") if d.get("tailored_cv_path") else None
    has_cv = bool(cv_path and cv_path.exists())
    cv_pages = _pdf_page_count(str(cv_path)) if has_cv else None

    # Build email preview from sent_emails -> local outbox_drafts JSON -> fresh generated draft
    user, _ = load_smtp_config()
    from_email = user or profile["candidate"]["email"]
    email_preview = None
    if sent_d:
        email_preview = {
            "mode": "sent" if sent_d["status"] in ("sent", "replied", "bounced") else sent_d["status"],
            "from_email": from_email,
            "to_email": sent_d["to_email"],
            "subject": sent_d["subject"],
            "body_text": sent_d["body_text"],
            "attachment_name": Path(sent_d["attachment_path"]).name if sent_d.get("attachment_path") else "",
            "status": sent_d["status"],
            "sent_at": sent_d.get("sent_at"),
            "message_id": sent_d.get("message_id"),
            "gmail_thread_id": sent_d.get("gmail_thread_id"),
            "error_text": sent_d.get("error_text") or "",
        }
    elif d.get("gmail_draft_id") and Path(d["gmail_draft_id"]).exists():
        try:
            draft_json = json.loads(Path(d["gmail_draft_id"]).read_text(encoding="utf-8"))
            email_preview = {
                "mode": "draft",
                "from_email": from_email,
                "to_email": draft_json.get("to") or d.get("apply_target") or "",
                "subject": draft_json.get("subject") or "",
                "body_text": draft_json.get("body") or "",
                "attachment_name": Path(draft_json.get("attachment_path") or "").name if draft_json.get("attachment_path") else (cv_path.name if has_cv else ""),
                "status": "drafted",
                "sent_at": None,
                "message_id": None,
                "gmail_thread_id": None,
                "error_text": "",
            }
        except Exception:
            pass
    if email_preview is None:
        subj, body = build_cover_email(d, profile)
        email_preview = {
            "mode": "preview",
            "from_email": from_email,
            "to_email": d.get("apply_target") or "",
            "subject": subj,
            "body_text": body,
            "attachment_name": cv_path.name if has_cv else "",
            "status": "drafted",
            "sent_at": None,
            "message_id": None,
            "gmail_thread_id": None,
            "error_text": "",
        }

    # Chronological receipt timeline
    timeline = [
        {
            "stage": "discovered",
            "label": f"Discovered on {d.get('source')}",
            "timestamp": d.get("first_seen_at"),
            "outcome": "success",
            "detail": d.get("url") or "",
        }
    ]
    if d.get("llm_score") is not None:
        timeline.append(
            {
                "stage": "reviewed",
                "label": f"Fit reviewed: {d['llm_score']}/10",
                "timestamp": d.get("updated_at"),
                "outcome": "info" if d.get("status") != "rejected" else "warning",
                "detail": d.get("reject_reason") or d.get("notes") or "",
            }
        )
    if has_cv:
        timeline.append(
            {
                "stage": "cv_built",
                "label": f"Tailored {cv_pages or 1}-page PDF CV verified",
                "timestamp": datetime.fromtimestamp(cv_path.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
                "outcome": "success",
                "detail": cv_path.name,
            }
        )
    if sent_d:
        timeline.append(
            {
                "stage": "submission",
                "label": f"Email {sent_d['status']} to {sent_d['to_email']}",
                "timestamp": sent_d.get("sent_at") or sent_d.get("created_at"),
                "outcome": "success" if sent_d["status"] in ("sent", "replied") else "error",
                "detail": sent_d.get("message_id") or sent_d.get("error_text") or "",
            }
        )
    elif d.get("status") == "applied":
        timeline.append(
            {
                "stage": "submission",
                "label": "Application submitted",
                "timestamp": d.get("submitted_at") or d.get("updated_at"),
                "outcome": "success",
                "detail": d.get("notes") or "",
            }
        )
    for ev in reversed(ev_rows):
        timeline.append(
            {
                "stage": "reply",
                "label": f"{ev['event_type'].replace('_', ' ').title()} from {ev['from_email']}",
                "timestamp": ev["received_at"],
                "outcome": "error" if ev["event_type"] == "bounce" else "success",
                "detail": ev.get("snippet") or ev.get("subject") or "",
            }
        )

    return {
        **summary,
        "cv_pages": cv_pages,
        "description": d.get("description") or "",
        "ocr_text": d.get("ocr_text") or "",
        "image_url": d.get("image_url") or "",
        "apply_subject_hint": d.get("apply_subject_hint") or "",
        "cv_url": f"/api/jobs/{job_id}/cv" if has_cv else None,
        "cv_filename": cv_path.name if has_cv else "",
        "cv_size_bytes": cv_path.stat().st_size if has_cv else 0,
        "email_preview": email_preview,
        "timeline": timeline,
        "email_events": ev_rows,
    }


@app.get("/api/jobs/{job_id}/cv")
def api_job_cv(job_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT tailored_cv_path FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not row or not row["tailored_cv_path"]:
        raise HTTPException(status_code=404, detail="No tailored CV generated for this job")
    p = Path(row["tailored_cv_path"]).resolve()
    allowed_root = (ROOT / "generated_cvs").resolve()
    if not p.exists() or allowed_root not in p.parents:
        raise HTTPException(status_code=404, detail="CV file not found")
    return FileResponse(str(p), media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{p.name}"'})


class JobPatch(BaseModel):
    status: str | None = None
    notes: str | None = None
    apply_target: str | None = None
    channel: str | None = None
    reconsider: bool | None = None


@app.patch("/api/jobs/{job_id}")
def api_job_patch(job_id: int, body: JobPatch):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        d = dict(row)

    updates: dict[str, Any] = {}
    if body.reconsider:
        prev_rr = d.get("reject_reason") or ""
        note_add = f"Reconsidered (was: {prev_rr})" if prev_rr else "Reconsidered"
        updates["status"] = "shortlisted"
        updates["reject_reason"] = ""
        updates["notes"] = f"{d.get('notes') or ''} | {note_add}".strip(" |")
    else:
        if body.status is not None:
            updates["status"] = body.status
            if body.status == "applied" and not d.get("submitted_at"):
                updates["submitted_at"] = now_iso()
        if body.notes is not None:
            updates["notes"] = body.notes
        if body.apply_target is not None:
            updates["apply_target"] = body.apply_target
            ch, cg, dom = infer_channel({**d, "apply_target": body.apply_target})
            updates["channel"] = body.channel or ch
            updates["captcha_gated"] = cg
            updates["company_domain"] = dom
        elif body.channel is not None:
            updates["channel"] = body.channel

    update_job(job_id, updates)
    return api_job_detail(job_id)


class BuildCvReq(BaseModel):
    track: str | None = None
    headline: str | None = None
    profile: str | None = None


@app.post("/api/jobs/{job_id}/build-cv")
def api_job_build_cv(job_id: int, body: BuildCvReq | None = None):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        d = dict(row)
    if body and body.track:
        d["track"] = body.track
    profile = load_profile()
    res = prepare_job_cv(d, profile, custom_headline=body.headline if body else None, custom_profile=body.profile if body else None)
    return {
        "ok": res.get("pages") == 1,
        "pages": res.get("pages"),
        "cv_url": f"/api/jobs/{job_id}/cv",
        "cv_filename": Path(res["pdf_path"]).name,
    }


class SendEmailReq(BaseModel):
    to_email: str | None = None
    subject: str | None = None
    body_text: str | None = None
    dry_run: bool = False
    force_override: bool = False


@app.post("/api/jobs/{job_id}/send")
def api_job_send(job_id: int, body: SendEmailReq | None = None):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
        d = dict(row)

    profile = load_profile()
    pdf_path = d.get("tailored_cv_path") or ""
    if not pdf_path or not Path(pdf_path).exists():
        cv_res = prepare_job_cv(d, profile)
        pdf_path = cv_res["pdf_path"]

    default_subj, default_body = build_cover_email(d, profile)
    to_email = (body.to_email if body and body.to_email else d.get("apply_target") or "").strip()
    subject = (body.subject if body and body.subject else default_subj).strip()
    text = (body.body_text if body and body.body_text else default_body).strip()

    res = send_application_email(
        job_id=job_id,
        to_email=to_email,
        subject=subject,
        body_text=text,
        attachment_path=pdf_path,
        dry_run=body.dry_run if body else False,
        force_override=bool(body.force_override) if body else False,
    )
    if res.get("ok") and not (body and body.dry_run):
        EVENT_BUS.publish("email.sent", {"job_id": job_id, "to": to_email, "label": f"{d.get('company')} — {d.get('title')}"})
    return res


class AssistCompleteReq(BaseModel):
    notes: str | None = None


@app.post("/api/jobs/{job_id}/assist-complete")
def api_assist_complete(job_id: int, body: AssistCompleteReq | None = None):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Job not found")
    ts = now_iso()
    note = (body.notes if body and body.notes else "Completed manually via 1-Click Assist")
    update_job(job_id, {"status": "applied", "submitted_at": ts, "notes": note})
    return api_job_detail(job_id)


class PrefillReq(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: str
    attach_cv: bool


ALLOWED_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "testserver"}
ALLOWED_ORIGINS = {"http://127.0.0.1:8787", "http://localhost:8787", "http://127.0.0.1:5173", "http://localhost:5173"}


@app.post("/api/jobs/{job_id}/prefill-browser")
def api_prefill_browser(job_id: int, body: PrefillReq, request: Request):
    host_hdr = (request.headers.get("host") or "").split(":")[0].lower()
    origin_hdr = (request.headers.get("origin") or "").rstrip("/")
    if host_hdr and host_hdr not in ALLOWED_LOOPBACK_HOSTS:
        return JSONResponse(status_code=403, content={"ok": False, "code": "ORIGIN_DENIED", "error": "Untrusted Host header.", "job_id": job_id})
    if origin_hdr and origin_hdr not in ALLOWED_ORIGINS:
        return JSONResponse(status_code=403, content={"ok": False, "code": "ORIGIN_DENIED", "error": "Untrusted Origin header.", "job_id": job_id})
    try:
        uuid.UUID(body.request_id)
    except ValueError:
        return JSONResponse(status_code=422, content={"ok": False, "code": "INVALID_REQUEST", "error": "request_id must be a valid UUID.", "job_id": job_id})

    try:
        return prefill_job_in_chrome(job_id=job_id, request_id=body.request_id, attach_cv=body.attach_cv)
    except PrefillError as pe:
        return JSONResponse(status_code=pe.http_status, content={"ok": False, "code": pe.code, "error": pe.message, "job_id": job_id})


class ImportJobReq(BaseModel):
    url: str
    title: str = ""
    company: str = ""
    location: str = ""
    notes: str = ""


@app.post("/api/jobs/import", status_code=201)
def api_import_job(body: ImportJobReq):
    u = urlparse((body.url or "").strip())
    host = (u.hostname or "").lower()
    if u.scheme.lower() not in ("http", "https") or not host or host in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
        raise HTTPException(status_code=422, detail="Provide a valid public http(s) vacancy URL.")
    _, job_id = import_manual_job(
        url=body.url,
        title=body.title,
        company=body.company,
        location=body.location,
        notes=body.notes,
    )
    return api_job_detail(job_id)


# ==================== 4. SOURCES & CONNECTIONS ====================
@app.get("/api/sources")
def api_sources():
    settings = get_settings()
    enabled = set(settings.get("enabled_sources") or [])
    user, pwd = load_smtp_config()
    smtp_health = settings.get("smtp_health") or {}
    if not user or not pwd:
        smtp_status = "unconfigured"
    elif smtp_health.get("ok") is True:
        smtp_status = "connected"
    elif smtp_health.get("ok") is False:
        smtp_status = "connection_failed"
    else:
        smtp_status = "unverified"

    oauth_creds = (ROOT / "credentials.json").exists()
    oauth_token = (ROOT / "token.json").exists()
    oauth_status = "draft_only" if (oauth_creds and oauth_token) else "unconfigured"

    connections = [
        {
            "id": "smtp_imap",
            "name": "Gmail SMTP & IMAP (App Password)",
            "account": mask_email(user),
            "status": smtp_status,
            "can_draft": True,
            "can_send": smtp_status in ("connected", "unverified"),
            "can_sync_replies": smtp_status in ("connected", "unverified"),
            "last_verified_at": smtp_health.get("checked_at"),
            "last_error": smtp_health.get("error") or "",
        },
        {
            "id": "gmail_oauth",
            "name": "Gmail API (OAuth 2.0)",
            "account": "credentials.json present" if oauth_creds else "",
            "status": oauth_status,
            "can_draft": oauth_token,
            "can_send": oauth_token,
            "can_sync_replies": oauth_token,
            "last_verified_at": None,
            "last_error": "",
        },
        {
            "id": "open_ats",
            "name": "Open ATS Discovery Feeds",
            "account": "Ashby, Greenhouse, Lever, Himalayas, HN, Remotive",
            "status": "connected",
            "can_draft": True,
            "can_send": False,
            "can_sync_replies": False,
            "last_verified_at": None,
            "last_error": "",
        },
    ]

    catalog = [
        ("hn_hiring", "HN Who's Hiring (Direct Emails)", "api", True, "https://news.ycombinator.com/", "global"),
        ("ashby", "Ashby Remote Boards", "api", True, "", "global"),
        ("greenhouse", "Greenhouse Remote Boards", "api", True, "", "global"),
        ("lever", "Lever Remote Boards", "api", True, "", "global"),
        ("himalayas", "Himalayas Remote API", "api", True, "https://himalayas.app/jobs", "global"),
        ("remotive", "Remotive Global API", "api", True, "https://remotive.com/", "global"),
        ("itpro.lk", "ITPro.lk (Sri Lanka API)", "api", True, "https://itpro.lk/jobs/", "sri_lanka"),
        ("topjobs.lk", "TopJobs.lk (Sri Lanka OCR)", "authorized_feed", True, "https://www.topjobs.lk/", "sri_lanka"),
        ("rekiya", "Rekiya (Sri Lanka Finder)", "api", True, "https://rekiya.lk/", "sri_lanka"),
        ("rooster.jobs", "Rooster.jobs (Manual Import)", "manual_import", False, "https://rooster.jobs/", "sri_lanka"),
        ("xpress.jobs", "XpressJobs (Manual Import)", "manual_import", False, "https://xpress.jobs/jobs", "sri_lanka"),
    ]
    start_today = _today_start_utc()
    sources = []
    with get_conn() as conn:
        for sid, label, disc_mode, can_scan, search_url, region in catalog:
            rows = [
                dict(r)
                for r in conn.execute(
                    "SELECT source, status, channel, first_seen_at FROM jobs WHERE source = ? OR source LIKE ?",
                    (sid, f"{sid}:%"),
                ).fetchall()
            ]
            sr = conn.execute(
                "SELECT status, checked_at, error_text FROM source_runs WHERE source = ? ORDER BY id DESC LIMIT 1",
                (sid,),
            ).fetchone()
            new_today = sum(1 for r in rows if (r.get("first_seen_at") or "") >= start_today)
            qualified = sum(1 for r in rows if r["status"] not in ("rejected", "skipped"))
            direct_email = sum(1 for r in rows if r.get("channel") == "direct_email")
            applied = sum(1 for r in rows if r["status"] in ("applied", "replied", "interview"))

            # Build expandable children for multi-board sources (ashby:*, greenhouse:*, lever:*)
            child_buckets: dict[str, list[dict]] = {}
            for r in rows:
                if ":" in r["source"]:
                    child_buckets.setdefault(r["source"], []).append(r)
            children = [
                {
                    "id": cname,
                    "name": cname.split(":", 1)[1].title(),
                    "total_jobs": len(crows),
                    "qualified_jobs": sum(1 for x in crows if x["status"] not in ("rejected", "skipped")),
                    "direct_email_jobs": sum(1 for x in crows if x.get("channel") == "direct_email"),
                    "applied_jobs": sum(1 for x in crows if x["status"] in ("applied", "replied", "interview")),
                }
                for cname, crows in sorted(child_buckets.items())
            ]

            sources.append(
                {
                    "id": sid,
                    "name": label,
                    "enabled": sid in enabled if can_scan else False,
                    "health": sr["status"] if sr else ("healthy" if rows else "idle"),
                    "last_scan_at": sr["checked_at"] if sr else (max((r["first_seen_at"] for r in rows), default=None)),
                    "new_today": new_today,
                    "total_jobs": len(rows),
                    "qualified_jobs": qualified,
                    "direct_email_jobs": direct_email,
                    "applied_jobs": applied,
                    "last_error": sr["error_text"] if sr else "",
                    "discovery_mode": disc_mode,
                    "can_scan": can_scan and (sid in enabled),
                    "search_url": search_url,
                    "region": region,
                    "children": children,
                }
            )

    return {"connections": connections, "sources": sources}


class SmtpConfigReq(BaseModel):
    gmail_user: str
    gmail_app_password: str


@app.post("/api/connections/smtp/configure")
def api_smtp_configure(body: SmtpConfigReq):
    res = save_smtp_credentials(body.gmail_user, body.gmail_app_password)
    EVENT_BUS.publish("autopilot.changed", {"smtp_ok": res.get("ok")})
    return res


@app.post("/api/connections/smtp/test")
def api_smtp_test():
    return test_connection()


@app.post("/api/emails/sync-replies")
def api_sync_replies():
    res = sync_replies_and_bounces()
    if res.get("new_events", 0) > 0:
        EVENT_BUS.publish("email.replied", res)
    return res


# ==================== 5. AUTOPILOT CONTROLS, RULES & PROFILE ====================
@app.post("/api/autopilot/pause")
def api_pause():
    set_setting("paused", True)
    EVENT_BUS.publish("autopilot.changed", {"paused": True})
    return {"ok": True, "paused": True}


@app.post("/api/autopilot/resume")
def api_resume():
    set_setting("paused", False)
    s = get_settings()
    EVENT_BUS.publish("autopilot.changed", {"paused": False, "mode": s.get("mode")})
    return {"ok": True, "paused": False, "mode": s.get("mode")}


@app.get("/api/rules")
def api_get_rules():
    settings = get_settings()
    profile = load_profile()
    prefs = profile.get("preferences", {})
    start_today = _today_start_utc()
    with get_conn() as conn:
        used_today = conn.execute(
            "SELECT COUNT(*) as c FROM sent_emails WHERE status IN ('sent','replied','bounced') AND sent_at >= ?",
            (start_today,),
        ).fetchone()["c"]
    sched = dict(settings.get("schedule") or {})
    sched["next_run_at"] = _next_scheduled_iso(sched)
    return {
        "mode": settings.get("mode", "draft_only"),
        "paused": bool(settings.get("paused", False)),
        "min_llm_score": float(settings.get("min_llm_score", 8.2)),
        "shortlist_score": float(settings.get("shortlist_score", 7.5)),
        "daily_send_cap": int(settings.get("daily_send_cap", 10)),
        "used_today": used_today,
        "min_spacing_minutes": int(settings.get("min_spacing_minutes", 5)),
        "send_window_start": settings.get("send_window_start", "08:30"),
        "send_window_end": settings.get("send_window_end", "20:00"),
        "company_cooldown_days": int(settings.get("company_cooldown_days", 14)),
        "protected_companies": settings.get("protected_companies", prefs.get("one_shot_companies_require_manual_confirm", [])),
        "schedule": sched,
        "enabled_sources": settings.get("enabled_sources", []),
        "seniority": prefs.get("seniority", "junior"),
        "max_years_experience": int(prefs.get("max_years_experience", 3)),
        "target_locations": prefs.get("target_locations", ["Remote"]),
        "target_tracks": prefs.get("target_tracks", []),
        "hard_reject_title_keywords": prefs.get("hard_reject_title_keywords", []),
        "allow_title_exceptions": prefs.get("allow_title_exceptions", []),
        "hard_reject_body_patterns": prefs.get("hard_reject_body_patterns", []),
        "high_value_keywords": prefs.get("high_value_keywords", []),
        "salary_expectation_local": prefs.get("salary_expectation_local", prefs.get("salary_expectation_lkr_remote", "")),
        "salary_expectation_remote": prefs.get("salary_expectation_remote", prefs.get("salary_expectation_usd_remote", "")),
        "salary_expectation_lkr_remote": prefs.get("salary_expectation_local", prefs.get("salary_expectation_lkr_remote", "")),
        "salary_expectation_usd_remote": prefs.get("salary_expectation_remote", prefs.get("salary_expectation_usd_remote", "")),
        "version": int(settings.get("version", 1)),
    }


@app.put("/api/rules")
async def api_put_rules(req: Request):
    body = await req.json()
    db_keys = {
        "mode",
        "paused",
        "min_llm_score",
        "shortlist_score",
        "daily_send_cap",
        "min_spacing_minutes",
        "send_window_start",
        "send_window_end",
        "company_cooldown_days",
        "protected_companies",
        "schedule",
        "enabled_sources",
    }
    db_patch = {k: v for k, v in body.items() if k in db_keys}
    if db_patch:
        save_settings(db_patch)

    pref_keys = {
        "seniority",
        "max_years_experience",
        "target_locations",
        "target_tracks",
        "hard_reject_title_keywords",
        "allow_title_exceptions",
        "hard_reject_body_patterns",
        "high_value_keywords",
        "salary_expectation_local",
        "salary_expectation_remote",
        "salary_expectation_lkr_remote",
        "salary_expectation_usd_remote",
    }
    pref_patch = {k: v for k, v in body.items() if k in pref_keys}
    if "protected_companies" in body:
        pref_patch["one_shot_companies_require_manual_confirm"] = [str(c).lower() for c in body["protected_companies"]]
    if pref_patch:
        profile = load_profile()
        profile.setdefault("preferences", {}).update(pref_patch)
        PROFILE_PATH.write_text(json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8")

    EVENT_BUS.publish("autopilot.changed", {"version": get_settings().get("version")})
    return api_get_rules()


@app.get("/api/profile")
def api_get_profile():
    return load_profile().get("candidate", {})


@app.put("/api/profile")
async def api_put_profile(req: Request):
    cand = await req.json()
    profile = load_profile()
    profile["candidate"] = cand
    if (cand.get("full_name") or "").strip():
        profile["configured"] = True
    PROFILE_PATH.write_text(json.dumps(profile, indent=2, ensure_ascii=False), encoding="utf-8")
    return profile["candidate"]


# ==================== 6. RUNS & LIVE SSE STREAM ====================
@app.get("/api/runs")
def api_list_runs(limit: int = Query(20, ge=1, le=100)):
    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]
    return {"items": [_row_to_run(r) for r in rows]}


@app.get("/api/runs/{run_id}")
def api_get_run(run_id: int):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Run not found")
        events = [
            dict(e)
            for e in conn.execute("SELECT * FROM run_events WHERE run_id = ? ORDER BY id ASC LIMIT 500", (run_id,)).fetchall()
        ]
    rec = _row_to_run(dict(row))
    rec["events"] = events
    return rec


class TriggerRunReq(BaseModel):
    run_type: str = "full_cycle"
    source: str | None = None
    dry_run: bool = False


@app.post("/api/runs", status_code=202)
def api_trigger_run(body: TriggerRunReq | None = None):
    rt = body.run_type if body else "full_cycle"
    src = body.source if body else None
    dr = body.dry_run if body else False
    if src:
        src_key = src.split(":")[0]
        settings = get_settings()
        enabled = set(settings.get("enabled_sources") or [])
        if src_key not in SOURCE_FETCHERS or src_key not in enabled:
            raise HTTPException(
                status_code=422,
                detail=f"Source '{src}' is disabled or manual-import-only and cannot be scanned automatically.",
            )
    ok, val = trigger_run_async(run_type=rt, trigger="manual", only_source=src, dry_run=dr)
    if not ok:
        raise HTTPException(status_code=409, detail=str(val))
    return {"run_id": val, "status": "running"}


@app.post("/api/runs/{run_id}/cancel")
def api_cancel_run(run_id: int):
    ok = request_cancel(run_id)
    return {"ok": ok}


@app.get("/api/stream")
async def api_stream(request: Request):
    loop = asyncio.get_running_loop()
    q = EVENT_BUS.subscribe(loop)
    last_id = int(request.headers.get("last-event-id") or "0")

    async def gen():
        try:
            for seq, etype, data in EVENT_BUS.recent_since(last_id):
                yield f"id: {seq}\nevent: {etype}\ndata: {json.dumps(data)}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    seq, etype, data = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield f"id: {seq}\nevent: {etype}\ndata: {json.dumps(data)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            EVENT_BUS.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ==================== STATIC FRONTEND (PORCELAIN SPA) ====================
if WEB_DIST.exists():
    assets_dir = WEB_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")


@app.get("/{full_path:path}")
def serve_spa(full_path: str):
    if full_path.startswith("api/"):
        raise HTTPException(status_code=404, detail="API endpoint not found")
    candidate = WEB_DIST / full_path
    if full_path and candidate.exists() and candidate.is_file():
        return FileResponse(str(candidate))
    index_file = WEB_DIST / "index.html"
    if index_file.exists():
        return FileResponse(str(index_file))
    return JSONResponse({"status": "api_ready", "message": "Frontend not built yet. Run npm install && npm run build inside web/."})


if __name__ == "__main__":
    import sys

    if sys.stdout is None or sys.stderr is None:
        log_fh = open(ROOT / "server.log", "a", encoding="utf-8")
        sys.stdout = log_fh
        sys.stderr = log_fh
    port = int(os.environ.get("JOB_HUNTER_PORT", "8787"))
    uvicorn.run("server:app", host="127.0.0.1", port=port, reload=False, log_level="info", use_colors=False)
