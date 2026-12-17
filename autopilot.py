"""Universal autonomous Job Hunter worker, dynamic profile-driven scorer, packet generator, and SSE event bus."""
import argparse
import asyncio
import json
import re
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

from build_cv import build_universal_cv
from collect import classify_and_score, load_profile, run_collection
from cv_parser import SENIORITY_CONFIG
from db import (
    assign_vacancy_groups,
    create_run,
    get_conn,
    get_settings,
    init_db,
    log_run_event,
    update_job,
    update_run,
)
from email_transport import (
    load_smtp_config,
    send_application_email,
    sync_replies_and_bounces,
)
from llm_client import chat_json, is_llm_configured

ROOT = Path(__file__).parent
OUTBOX_DIR = ROOT / "outbox_drafts"


class EventBus:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seq = 0
        self._history: deque[tuple[int, str, dict]] = deque(maxlen=200)
        self._subscribers: list[tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = []

    def publish(self, event_type: str, data: dict) -> None:
        with self._lock:
            self._seq += 1
            item = (self._seq, event_type, data)
            self._history.append(item)
            subs = list(self._subscribers)
        for loop, q in subs:
            try:
                loop.call_soon_threadsafe(q.put_nowait, item)
            except Exception:
                pass

    def subscribe(self, loop: asyncio.AbstractEventLoop) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        with self._lock:
            self._subscribers.append((loop, q))
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        with self._lock:
            self._subscribers = [(l, x) for l, x in self._subscribers if x is not q]

    def recent_since(self, last_id: int) -> list[tuple[int, str, dict]]:
        with self._lock:
            return [x for x in self._history if x[0] > last_id]


EVENT_BUS = EventBus()

_RUN_LOCK = threading.Lock()
_ACTIVE_RUN_ID: int | None = None
_CANCEL_EVENT = threading.Event()


def get_active_run_id() -> int | None:
    with _RUN_LOCK:
        return _ACTIVE_RUN_ID


def request_cancel(run_id: int | None = None) -> bool:
    with _RUN_LOCK:
        if _ACTIVE_RUN_ID is None:
            return False
        if run_id is not None and _ACTIVE_RUN_ID != run_id:
            return False
        _CANCEL_EVENT.set()
        return True


def _extract_candidate_skill_weights(profile: dict[str, Any]) -> dict[str, float]:
    """Dynamically build a weighted skill rubric directly from the candidate's parsed profile.json."""
    cand = profile.get("candidate") or {}
    prefs = profile.get("preferences") or {}
    weights: dict[str, float] = {}

    def add_skill(sk: str, weight: float) -> None:
        clean = str(sk or "").strip().lower()
        if len(clean) < 2:
            return
        weights[clean] = max(weights.get(clean, 0.0), weight)

    skills = cand.get("skills")
    if isinstance(skills, dict):
        for vals in skills.values():
            if isinstance(vals, list):
                for s in vals:
                    add_skill(s, 0.65)
    elif isinstance(skills, list):
        for s in skills:
            add_skill(s, 0.65)

    for exp in cand.get("experience") or []:
        for s in exp.get("stack") or []:
            add_skill(s, 0.75)
    for proj in cand.get("projects") or []:
        for s in proj.get("stack") or []:
            add_skill(s, 0.6)
    for kw in prefs.get("high_value_keywords") or []:
        add_skill(kw, 0.55)

    return weights


def score_job_deep(job: dict, profile: dict) -> tuple[float, str, str, str]:
    """
    Universal second-pass fit scorer grounded strictly in the candidate's profile.json.
    Adapts experience gates, seniority boosts, and skill weights automatically for any user.
    Returns (score_0_to_10, track, decision: 'approve'|'shortlist'|'reject', reason).
    """
    prefs = profile.get("preferences") or {}
    title = job.get("title") or ""
    desc = f"{job.get('description') or ''}\n{job.get('ocr_text') or ''}"
    loc = job.get("location") or ""
    combined = f"{title}\n{desc}".lower()
    t_low = title.lower()

    seniority = (prefs.get("seniority") or "junior").lower()
    max_yrs = int(prefs.get("max_years_experience") or SENIORITY_CONFIG.get(seniority, SENIORITY_CONFIG["junior"])["max_years"])

    # Dynamic experience gate based on candidate's own seniority
    exp_m = re.search(
        r"(\d+)\s*\+?\s*(?:to\s*\d+\s*)?years?\s+(?:of\s+)?(?:relevant\s+|hands-on\s+|professional\s+|industry\s+|commercial\s+)?experience",
        combined,
    )
    if exp_m:
        yrs = int(exp_m.group(1))
        if yrs > max_yrs:
            return 3.5, "reject", "reject", f"Requires {yrs}+ years experience (above your {max_yrs}-year limit)"

    pre_score, track, pre_status, pre_reason = classify_and_score(title, desc, loc, prefs, title_only=False)
    if pre_status == "rejected":
        return pre_score, "reject", "reject", pre_reason

    skill_weights = _extract_candidate_skill_weights(profile)
    score = 5.4
    matched_skills: list[str] = []
    for sk, pts in skill_weights.items():
        if re.search(rf"(?<![a-z0-9+#.]){re.escape(sk)}(?![a-z0-9+#.])", combined):
            score += pts
            matched_skills.append(sk)

    boost_titles = SENIORITY_CONFIG.get(seniority, SENIORITY_CONFIG["junior"])["boost_titles"]
    if any(k in t_low for k in boost_titles):
        score += 0.9

    if job.get("channel") == "direct_email" and job.get("email_verified"):
        score += 0.3

    score = round(min(score, 9.6), 1)
    settings = get_settings()
    shortlist_bar = float(settings.get("shortlist_score", 7.5))
    approve_bar = float(settings.get("min_llm_score", 8.2))

    if score < shortlist_bar:
        return score, track, "reject", f"Below review bar ({score}/10; matched: {', '.join(matched_skills[:5]) or 'none'})"
    if score >= approve_bar:
        return score, track, "approve", f"Strong fit ({score}/10): {', '.join(matched_skills[:6])}"
    return score, track, "shortlist", f"Solid fit ({score}/10): {', '.join(matched_skills[:6])}"


def _top_relevant_items(items: list[dict], job_text: str, fields: tuple[str, ...], limit: int = 2) -> list[dict]:
    if not items:
        return []
    low_job = (job_text or "").lower()
    tokens = set(re.findall(r"[a-z][a-z0-9+#.-]{2,20}", low_job))

    def score_item(it: dict) -> int:
        blob = " ".join(
            " ".join(str(x) for x in it.get(f, [])) if isinstance(it.get(f), list) else str(it.get(f) or "")
            for f in fields
        ).lower()
        return sum(1 for tok in tokens if tok in blob)

    return sorted(items, key=score_item, reverse=True)[:limit]


def build_cover_email(job: dict, profile: dict) -> tuple[str, str]:
    """Generate a factual, concise, human cover email grounded strictly in the user's profile.json."""
    cand = profile.get("candidate") or {}
    full_name = (cand.get("full_name") or "Candidate").strip()
    company = (job.get("company") or "Hiring Team").strip()
    title = (job.get("title") or "the open role").strip()
    subj_hint = (job.get("apply_subject_hint") or "").strip()

    subject = subj_hint if subj_hint else f"Application for {title} - {full_name}"
    job_blob = f"{title} {job.get('description') or ''} {job.get('ocr_text') or ''}"

    # Build factual pitch from candidate's actual experience, projects, education, and summary
    pitch_parts: list[str] = []
    top_exp = _top_relevant_items(cand.get("experience") or [], job_blob, ("title", "company", "stack", "highlights"), limit=1)
    if top_exp:
        e = top_exp[0]
        role_str = e.get("title") or "my recent role"
        comp_str = f" at {e['company']}" if e.get("company") else ""
        hl = (e.get("highlights") or [""])[0]
        stack_str = ", ".join((e.get("stack") or [])[:5])
        if hl:
            pitch_parts.append(f"In my role as {role_str}{comp_str}, I {hl[0].lower() + hl[1:] if len(hl) > 1 else hl}")
        elif stack_str:
            pitch_parts.append(f"In my role as {role_str}{comp_str}, I worked hands-on with {stack_str}.")

    top_proj = _top_relevant_items(cand.get("projects") or [], job_blob, ("name", "stack", "summary"), limit=2)
    if top_proj:
        p_snippets = []
        for p in top_proj:
            pname = p.get("name") or ""
            psumm = (p.get("summary") or "").rstrip(".")
            if pname and psumm:
                p_snippets.append(f"{pname} ({psumm[:120]})")
            elif pname:
                p_snippets.append(pname)
        if p_snippets:
            pitch_parts.append("Relevant work includes " + " and ".join(p_snippets) + ".")

    if not pitch_parts and cand.get("summary"):
        pitch_parts.append(cand["summary"].strip())

    # Optional LLM polish (strictly grounded in profile.json facts)
    if is_llm_configured() and pitch_parts:
        llm_out = chat_json(
            "Write a short, direct, human-sounding 3-4 sentence application paragraph strictly using ONLY facts from the candidate profile. "
            "No em-dashes, no buzzwords, no invented numbers. Return JSON: {\"pitch\": \"...\"}.",
            json.dumps({"job_title": title, "company": company, "candidate": cand, "draft_pitch": " ".join(pitch_parts)})[:8000],
            timeout=20,
        )
        if llm_out and isinstance(llm_out.get("pitch"), str) and len(llm_out["pitch"].strip()) > 40:
            pitch = llm_out["pitch"].strip()
        else:
            pitch = " ".join(pitch_parts)
    else:
        pitch = " ".join(pitch_parts) or "I bring hands-on experience aligned with the requirements listed for this role."

    meta_bits = []
    if cand.get("location"):
        meta_bits.append(f"based in {cand['location']}")
    if cand.get("availability"):
        meta_bits.append(cand["availability"].lower())
    closing_line = (
        f"I am {', '.join(meta_bits)}. My tailored 1-page CV is attached for your review."
        if meta_bits
        else "My tailored 1-page CV is attached for your review."
    )

    links_lines = []
    if cand.get("github"):
        links_lines.append(f"GitHub: {cand['github']}")
    if cand.get("linkedin"):
        links_lines.append(f"LinkedIn: {cand['linkedin']}")
    if cand.get("portfolio"):
        links_lines.append(f"Portfolio: {cand['portfolio']}")
    links_block = ("\n".join(links_lines) + "\n\n") if links_lines else ""

    contact_bits = [x for x in [cand.get("phone") or cand.get("whatsapp"), cand.get("email")] if x]
    contact_line = " | ".join(contact_bits)

    greeting = f"Dear {company} Hiring Team," if company and company.lower() != "hiring team" else "Dear Hiring Team,"
    body = (
        f"{greeting}\n\n"
        f"I am writing to apply for the {title} position.\n\n"
        f"{pitch}\n\n"
        f"{closing_line}\n\n"
        f"{links_block}"
        f"Best regards,\n"
        f"{full_name}"
        + (f"\n{contact_line}" if contact_line else "")
    )
    return subject, body


def prepare_job_cv(job: dict, profile: dict, custom_headline: str | None = None, custom_profile: str | None = None) -> dict:
    company = job.get("company") or "Company"
    title = job.get("title") or "Role"
    res = build_universal_cv(
        profile=profile,
        company=company,
        role=title,
        job_id=job["id"],
        job=job,
        custom_headline=custom_headline,
        custom_profile=custom_profile,
    )
    if res.get("pages") == 1:
        update_job(job["id"], {"tailored_cv_path": res["pdf_path"]})
    return res


def save_local_draft(job_id: int, to_email: str, subject: str, body: str, pdf_path: str) -> str:
    OUTBOX_DIR.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^a-zA-Z0-9]+", "_", subject)[:40]
    out_file = OUTBOX_DIR / f"draft_job{job_id}_{safe}.json"
    out_file.write_text(
        json.dumps(
            {
                "mode": "autopilot_draft",
                "to": to_email,
                "subject": subject,
                "body": body,
                "attachment_path": pdf_path,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return str(out_file)


def execute_run(
    run_type: str = "full_cycle",
    trigger: str = "manual",
    only_source: str | None = None,
    dry_run: bool = False,
    existing_run_id: int | None = None,
) -> dict:
    """Execute an autonomous pipeline run synchronously (called inside worker thread or CLI)."""
    global _ACTIVE_RUN_ID
    init_db()
    with _RUN_LOCK:
        if _ACTIVE_RUN_ID is not None and _ACTIVE_RUN_ID != existing_run_id:
            return {"ok": False, "error": f"Run #{_ACTIVE_RUN_ID} is already in progress."}
        _CANCEL_EVENT.clear()
        run_id = existing_run_id or create_run(run_type, trigger)
        _ACTIVE_RUN_ID = run_id

    stats = {
        "discovered": 0,
        "duplicates": 0,
        "reviewed": 0,
        "filtered": 0,
        "cvs_generated": 0,
        "submitted": 0,
        "assist": 0,
        "failed": 0,
    }

    def emit_log(stage: str, msg: str, outcome: str = "info", source: str = "", job_id: int | None = None, job_label: str = "") -> None:
        ev = log_run_event(run_id, stage, msg, outcome, source, job_id, job_label)
        EVENT_BUS.publish("run.log", ev)

    def set_stage(stage: str) -> None:
        update_run(run_id, stage=stage, stats=stats)
        EVENT_BUS.publish("run.stage", {"run_id": run_id, "stage": stage, "stats": dict(stats)})

    EVENT_BUS.publish("run.started", {"run_id": run_id, "run_type": run_type, "trigger": trigger, "source": only_source})

    try:
        profile = load_profile()
        if not profile.get("configured") and not (profile.get("candidate") or {}).get("full_name"):
            raise RuntimeError("Candidate profile is not configured yet. Upload your CV on the Onboarding page first.")

        # 1. COLLECT STAGE
        if run_type in ("full_cycle", "collect"):
            set_stage("collect")
            emit_log("collect", f"Starting job discovery ({only_source or 'all enabled sources'})...", "info")
            rep = run_collection(
                max_details=25,
                include_gmail_alerts=False,
                only_source=only_source,
                run_id=run_id,
                log_cb=emit_log,
                cancel_check=_CANCEL_EVENT.is_set,
            )
            stats["discovered"] = rep.get("fetched_total", 0)
            stats["duplicates"] = rep.get("already_seen", 0)
            stats["filtered"] += rep.get("new_auto_rejected", 0)
            update_run(run_id, stats=stats)

        if run_type in ("full_cycle", "collect", "enrich", "auto_send"):
            assign_vacancy_groups()

        if _CANCEL_EVENT.is_set():
            raise InterruptedError("Run cancelled by user.")

        # 2. SYNC REPLIES STAGE
        if run_type in ("full_cycle", "sync_replies"):
            user, pwd = load_smtp_config()
            if user and pwd:
                emit_log("collect", "Syncing IMAP for recruiter replies & bounces...", "info", "smtp_imap")
                sres = sync_replies_and_bounces()
                if sres.get("ok"):
                    emit_log("collect", f"Reply sync checked {sres['checked_messages']} messages ({sres['new_events']} new events).", "success", "smtp_imap")
                    if sres.get("new_events", 0) > 0:
                        EVENT_BUS.publish("email.replied", sres)
                else:
                    emit_log("collect", f"Reply sync warning: {sres.get('error')}", "warning", "smtp_imap")

        # 3. REVIEW / SCORE STAGE
        if run_type in ("full_cycle", "enrich", "auto_send"):
            set_stage("review")
            with get_conn() as conn:
                to_review = [
                    dict(r)
                    for r in conn.execute(
                        """SELECT * FROM jobs
                           WHERE status = 'new' AND duplicate_of IS NULL
                           ORDER BY CASE WHEN channel='direct_email' AND email_verified=1 THEN 0 ELSE 1 END,
                                    pre_score DESC, id DESC
                           LIMIT 35"""
                    ).fetchall()
                ]
            emit_log("review", f"Reviewing {len(to_review)} unreviewed listings against your CV profile...", "info")
            for job in to_review:
                if _CANCEL_EVENT.is_set():
                    break
                stats["reviewed"] += 1
                score, track, decision, reason = score_job_deep(job, profile)
                label = f"{job.get('company') or 'Unknown'} — {job.get('title')}"
                if decision == "reject":
                    stats["filtered"] += 1
                    update_job(job["id"], {"llm_score": score, "track": track, "status": "rejected", "reject_reason": reason})
                    emit_log("review", f"Filtered: {label} ({reason})", "info", job["source"], job["id"], label)
                elif decision == "approve":
                    update_job(job["id"], {"llm_score": score, "track": track, "status": "shortlisted", "notes": reason})
                    emit_log("review", f"Approved ({score}/10): {label}", "success", job["source"], job["id"], label)
                else:
                    update_job(job["id"], {"llm_score": score, "track": track, "status": "shortlisted", "notes": reason})
            update_run(run_id, stats=stats)

        if _CANCEL_EVENT.is_set():
            raise InterruptedError("Run cancelled by user.")

        # 4. PREPARE CV & DISPATCH STAGE
        if run_type in ("full_cycle", "auto_send"):
            set_stage("prepare_cv")
            settings = get_settings()
            min_auto = float(settings.get("min_llm_score", 8.2))
            mode = settings.get("mode", "draft_only")
            daily_cap = int(settings.get("daily_send_cap", 10))

            with get_conn() as conn:
                shortlisted = [
                    dict(r)
                    for r in conn.execute(
                        """SELECT * FROM jobs
                           WHERE status IN ('shortlisted', 'drafted')
                             AND duplicate_of IS NULL
                             AND COALESCE(llm_score, pre_score) >= ?
                           ORDER BY CASE WHEN channel='direct_email' AND email_verified=1 THEN 0 ELSE 1 END,
                                    COALESCE(llm_score, pre_score) DESC, id DESC
                           LIMIT ?""",
                        (min_auto if mode == "automatic" else float(settings.get("shortlist_score", 7.5)), max(daily_cap, 8)),
                    ).fetchall()
                ]

            set_stage("dispatch")
            for job in shortlisted:
                if _CANCEL_EVENT.is_set():
                    break
                cur_settings = get_settings()
                paused = bool(cur_settings.get("paused", False))
                mode = cur_settings.get("mode", "draft_only")

                label = f"{job.get('company') or 'Unknown'} — {job.get('title')}"
                score = float(job.get("llm_score") or job.get("pre_score") or 0.0)
                channel = job.get("channel") or "unknown"
                captcha_gated = job.get("captcha_gated")
                protected = [p.lower() for p in cur_settings.get("protected_companies", []) if p]

                pdf_path = job.get("tailored_cv_path") or ""
                if not pdf_path or not Path(pdf_path).exists():
                    try:
                        cv_res = prepare_job_cv(job, profile)
                        if cv_res.get("pages") != 1:
                            stats["failed"] += 1
                            emit_log("prepare_cv", f"CV page-count guard blocked {label} ({cv_res.get('pages')} pages)", "error", job["source"], job["id"], label)
                            continue
                        pdf_path = cv_res["pdf_path"]
                        stats["cvs_generated"] += 1
                        emit_log("prepare_cv", f"Built tailored 1-page CV for {label}", "success", job["source"], job["id"], label)
                    except Exception as e:
                        stats["failed"] += 1
                        emit_log("prepare_cv", f"CV build failed for {label}: {e}", "error", job["source"], job["id"], label)
                        continue

                subject, body = build_cover_email(job, profile)
                is_protected = any(p in (job.get("company") or "").lower() for p in protected)

                if channel != "direct_email" or not job.get("email_verified") or captcha_gated or is_protected:
                    if is_protected:
                        reason_tag = "Protected company requires manual approval"
                    elif not job.get("email_verified") and job.get("apply_type") == "email":
                        reason_tag = "Unverified application email requires manual review"
                    else:
                        reason_tag = "Portal/CAPTCHA job routed to 1-Click Assist"
                    portal = job.get("application_url") or job.get("apply_target") or job.get("url")
                    draft_path = save_local_draft(job["id"], f"portal:{portal}", subject, body, pdf_path)
                    update_job(job["id"], {"status": "needs_review", "gmail_draft_id": draft_path, "notes": reason_tag})
                    stats["assist"] += 1
                    emit_log("dispatch", f"Routed to 1-Click Assist: {label} ({reason_tag})", "warning", job["source"], job["id"], label)
                    continue

                to_email = (job.get("apply_target") or "").strip().lower()
                if mode == "automatic" and not paused and score >= min_auto:
                    send_res = send_application_email(
                        job_id=job["id"],
                        to_email=to_email,
                        subject=subject,
                        body_text=body,
                        attachment_path=pdf_path,
                        run_id=run_id,
                        dry_run=dry_run,
                    )
                    if send_res.get("ok"):
                        stats["submitted"] += 1
                        emit_log("dispatch", f"{'[DRY RUN] ' if dry_run else ''}Auto-sent to {to_email}: {label}", "success", "smtp_imap", job["id"], label)
                        EVENT_BUS.publish("email.sent", {"job_id": job["id"], "to": to_email, "label": label, "dry_run": dry_run})
                        if not dry_run:
                            spacing_sec = min(int(cur_settings.get("min_spacing_minutes", 5)) * 60, 12)
                            for _ in range(spacing_sec):
                                if _CANCEL_EVENT.is_set() or get_settings().get("paused"):
                                    break
                                time.sleep(1)
                    else:
                        err_msg = send_res.get("error", "Send blocked")
                        if "Daily send limit" in err_msg or "Autopilot is currently paused" in err_msg:
                            emit_log("dispatch", f"Stopping dispatch: {err_msg}", "warning", "smtp_imap", job["id"], label)
                            break
                        stats["assist"] += 1
                        emit_log("dispatch", f"Held {label}: {err_msg}", "warning", "smtp_imap", job["id"], label)
                else:
                    draft_path = save_local_draft(job["id"], to_email, subject, body, pdf_path)
                    update_job(job["id"], {"status": "drafted", "gmail_draft_id": draft_path})
                    emit_log("dispatch", f"Prepared email draft ({to_email}): {label}", "info", job["source"], job["id"], label)
            update_run(run_id, stats=stats)

        set_stage("complete")
        update_run(run_id, stage="complete", status="succeeded", stats=stats, finished=True)
        emit_log("complete", f"Run #{run_id} finished — discovered {stats['discovered']}, submitted {stats['submitted']}, assist {stats['assist']}, filtered {stats['filtered']}.", "success")
        EVENT_BUS.publish("run.finished", {"run_id": run_id, "status": "succeeded", "stats": stats})
        return {"ok": True, "run_id": run_id, "status": "succeeded", "stats": stats}

    except InterruptedError as ce:
        update_run(run_id, status="cancelled", stats=stats, error_text=str(ce), finished=True)
        emit_log("complete", f"Run #{run_id} cancelled.", "warning")
        EVENT_BUS.publish("run.finished", {"run_id": run_id, "status": "cancelled", "stats": stats})
        return {"ok": False, "run_id": run_id, "status": "cancelled", "stats": stats}
    except Exception as e:
        update_run(run_id, status="failed", stats=stats, error_text=str(e), finished=True)
        emit_log("complete", f"Run #{run_id} failed: {e}", "error")
        EVENT_BUS.publish("run.finished", {"run_id": run_id, "status": "failed", "error": str(e), "stats": stats})
        return {"ok": False, "run_id": run_id, "status": "failed", "error": str(e)}
    finally:
        with _RUN_LOCK:
            if _ACTIVE_RUN_ID == run_id:
                _ACTIVE_RUN_ID = None
            _CANCEL_EVENT.clear()


def trigger_run_async(run_type: str = "full_cycle", trigger: str = "manual", only_source: str | None = None, dry_run: bool = False) -> tuple[bool, int | str]:
    with _RUN_LOCK:
        if _ACTIVE_RUN_ID is not None:
            return False, f"Run #{_ACTIVE_RUN_ID} is already running."
        run_id = create_run(run_type, trigger)

    t = threading.Thread(
        target=execute_run,
        kwargs={
            "run_type": run_type,
            "trigger": trigger,
            "only_source": only_source,
            "dry_run": dry_run,
            "existing_run_id": run_id,
        },
        daemon=True,
    )
    t.start()
    return True, run_id


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--run", default="full_cycle", choices=["full_cycle", "collect", "enrich", "auto_send", "sync_replies"])
    ap.add_argument("--source", default=None)
    ap.add_argument("--trigger", default="cron")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    out = execute_run(run_type=args.run, trigger=args.trigger, only_source=args.source, dry_run=args.dry_run)
    print(json.dumps(out, indent=2))
