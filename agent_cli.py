"""Structured JSON CLI for AI coding agents (Claude Code, Codex, Antigravity, Cursor, T3 Code).

Every subcommand prints a single valid JSON object to stdout so agents can inspect state,
onboard a user's CV, collect jobs, score/review listings, generate 1-page tailored PDFs,
send guardrail-enforced emails, pre-fill portals in Chrome, and sync recruiter replies
without writing raw SQLite queries or touching internals.
"""
import argparse
import json
import sys
import uuid
from pathlib import Path

from autopilot import build_cover_email, execute_run, prepare_job_cv, save_local_draft, score_job_deep
from collect import import_manual_job, load_profile, run_collection
from cv_parser import parse_cv, save_profile
from db import (
    DB_PATH,
    PROFILE_PATH,
    assign_vacancy_groups,
    get_conn,
    get_settings,
    init_db,
    save_settings,
    summary_counts,
    update_job,
)
from email_resolver import evaluate_email_evidence
from email_transport import (
    _today_sent_count,
    load_smtp_config,
    mask_email,
    send_application_email,
    sync_replies_and_bounces,
)
from llm_client import is_llm_configured
from prefill_browser import PrefillError, compute_prefill_capability, prefill_job_in_chrome


def _emit(payload: dict, code: int = 0) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    if code != 0:
        sys.exit(code)


def _get_job_or_fail(job_id: int) -> dict:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if not row:
        _emit({"ok": False, "error": f"Job #{job_id} not found."}, code=1)
    return dict(row)


def cmd_status(_args) -> None:
    init_db()
    profile = load_profile()
    cand = profile.get("candidate") or {}
    prefs = profile.get("preferences") or {}
    settings = get_settings()
    user, pwd = load_smtp_config()
    with get_conn() as conn:
        recent_events = [
            dict(r)
            for r in conn.execute(
                """SELECT ee.id, ee.job_id, j.company, j.title, ee.event_type, ee.from_email, ee.subject, ee.received_at
                   FROM email_events ee LEFT JOIN jobs j ON j.id = ee.job_id
                   ORDER BY ee.id DESC LIMIT 10"""
            ).fetchall()
        ]
    _emit({
        "ok": True,
        "configured": bool(PROFILE_PATH.exists() and (profile.get("configured") or cand.get("full_name"))),
        "candidate": {
            "full_name": cand.get("full_name") or "",
            "headline": cand.get("headline") or "",
            "location": cand.get("location") or "",
            "seniority": prefs.get("seniority") or "junior",
            "target_tracks": prefs.get("target_tracks") or [],
        },
        "automation": {
            "mode": settings.get("mode", "draft_only"),
            "paused": bool(settings.get("paused", False)),
            "daily_send_cap": int(settings.get("daily_send_cap", 10)),
            "sent_today": _today_sent_count(DB_PATH),
            "min_llm_score": float(settings.get("min_llm_score", 8.2)),
            "shortlist_score": float(settings.get("shortlist_score", 7.5)),
            "enabled_sources": settings.get("enabled_sources") or [],
            "timezone": (settings.get("schedule") or {}).get("timezone") or "UTC",
        },
        "connections": {
            "smtp_configured": bool(user and pwd),
            "smtp_account": mask_email(user),
            "llm_configured": is_llm_configured(),
        },
        "counts_by_status": summary_counts(),
        "recent_email_events": recent_events,
    })


def cmd_onboard(args) -> None:
    init_db()
    cv_path = Path(args.cv_path)
    if not cv_path.exists():
        _emit({"ok": False, "error": f"CV file not found: {cv_path}"}, code=1)
    parsed = parse_cv(file_bytes=cv_path.read_bytes(), filename=cv_path.name)
    applied = False
    if args.apply:
        save_profile(parsed["profile"], PROFILE_PATH)
        cur_sched = dict(get_settings().get("schedule") or {})
        cur_sched["timezone"] = parsed["suggested_timezone"]
        save_settings({
            "enabled_sources": parsed["suggested_sources"],
            "schedule": cur_sched,
        })
        applied = True
    parsed["applied"] = applied
    _emit(parsed)


def cmd_collect(args) -> None:
    init_db()
    rep = run_collection(
        max_details=args.max_details,
        include_gmail_alerts=False,
        only_source=args.source,
    )
    assign_vacancy_groups()
    _emit({"ok": True, **rep})


def cmd_queue(args) -> None:
    init_db()
    where = ["duplicate_of IS NULL"]
    params: list = []
    if args.status and args.status != "all":
        where.append("status = ?")
        params.append(args.status)
    if args.min_score is not None:
        where.append("COALESCE(llm_score, pre_score, 0) >= ?")
        params.append(args.min_score)
    params.append(args.limit)
    sql = f"""
        SELECT id, company, title, location, source, status, channel,
               pre_score, llm_score, track, apply_type, apply_target,
               email_verified, captcha_gated, tailored_cv_path, reject_reason, notes, url, first_seen_at
        FROM jobs
        WHERE {' AND '.join(where)}
        ORDER BY COALESCE(llm_score, pre_score, 0) DESC, id DESC
        LIMIT ?
    """
    with get_conn() as conn:
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    _emit({"ok": True, "count": len(rows), "items": rows})


def cmd_inspect(args) -> None:
    init_db()
    job = _get_job_or_fail(args.job_id)
    settings = get_settings()
    protected = [p.lower() for p in settings.get("protected_companies", []) if p]
    prefill_ok, prefill_mode, prefill_reason = compute_prefill_capability(job, protected)
    email_ev = None
    if job.get("apply_type") == "email" or ("@" in (job.get("apply_target") or "")):
        email_ev = evaluate_email_evidence(job, (job.get("apply_target") or "").strip().lower())
    _emit({
        "ok": True,
        "job": job,
        "email_verification": email_ev,
        "prefill": {
            "available": prefill_ok,
            "mode": prefill_mode,
            "reason": prefill_reason,
        },
    })


def cmd_review(args) -> None:
    init_db()
    profile = load_profile()
    with get_conn() as conn:
        rows = [
            dict(r)
            for r in conn.execute(
                """SELECT * FROM jobs WHERE status = 'new' AND duplicate_of IS NULL
                   ORDER BY pre_score DESC, id DESC LIMIT ?""",
                (args.limit,),
            ).fetchall()
        ]
    results = []
    for job in rows:
        score, track, decision, reason = score_job_deep(job, profile)
        if decision == "reject":
            update_job(job["id"], {"llm_score": score, "track": track, "status": "rejected", "reject_reason": reason})
            new_status = "rejected"
        else:
            update_job(job["id"], {"llm_score": score, "track": track, "status": "shortlisted", "notes": reason})
            new_status = "shortlisted"
        results.append({
            "id": job["id"],
            "company": job.get("company"),
            "title": job.get("title"),
            "score": score,
            "track": track,
            "status": new_status,
            "reason": reason,
        })
    _emit({"ok": True, "reviewed": len(results), "results": results})


def cmd_decide(args) -> None:
    init_db()
    _get_job_or_fail(args.job_id)
    patch: dict = {"status": args.status}
    if args.score is not None:
        patch["llm_score"] = args.score
    if args.track:
        patch["track"] = args.track
    if args.reason:
        if args.status in ("rejected", "skipped"):
            patch["reject_reason"] = args.reason
        else:
            patch["notes"] = args.reason
    update_job(args.job_id, patch)
    _emit({"ok": True, "job_id": args.job_id, "updated": patch})


def cmd_build_cv(args) -> None:
    init_db()
    profile = load_profile()
    job = _get_job_or_fail(args.job_id)
    res = prepare_job_cv(job, profile, custom_headline=args.headline, custom_profile=args.summary)
    _emit({"ok": res.get("pages") == 1, "job_id": args.job_id, **res}, code=0 if res.get("pages") == 1 else 1)


def cmd_draft_email(args) -> None:
    init_db()
    profile = load_profile()
    job = _get_job_or_fail(args.job_id)
    subj, body = build_cover_email(job, profile)
    if args.subject:
        subj = args.subject
    if args.body_file:
        body = Path(args.body_file).read_text(encoding="utf-8")
    pdf_path = job.get("tailored_cv_path") or ""
    if not pdf_path or not Path(pdf_path).exists():
        cv_res = prepare_job_cv(job, profile)
        pdf_path = cv_res["pdf_path"]
    to_target = (job.get("apply_target") or job.get("url") or "").strip()
    draft_path = save_local_draft(job["id"], to_target, subj, body, pdf_path)
    update_job(job["id"], {"status": "drafted", "gmail_draft_id": draft_path})
    _emit({
        "ok": True,
        "job_id": job["id"],
        "to": to_target,
        "subject": subj,
        "body": body,
        "attachment_path": pdf_path,
        "draft_path": draft_path,
    })


def cmd_send(args) -> None:
    init_db()
    profile = load_profile()
    job = _get_job_or_fail(args.job_id)
    to_email = (args.to or job.get("apply_target") or "").strip().lower()
    if "@" not in to_email:
        _emit({"ok": False, "error": f"Job #{job['id']} does not have a valid email apply_target."}, code=1)
    subj, body = build_cover_email(job, profile)
    if args.subject:
        subj = args.subject
    if args.body_file:
        body = Path(args.body_file).read_text(encoding="utf-8")
    pdf_path = job.get("tailored_cv_path") or ""
    if not pdf_path or not Path(pdf_path).exists():
        cv_res = prepare_job_cv(job, profile)
        if cv_res.get("pages") != 1:
            _emit({"ok": False, "error": f"Tailored CV is {cv_res.get('pages')} pages (must be 1)."}, code=1)
        pdf_path = cv_res["pdf_path"]
    res = send_application_email(
        job_id=job["id"],
        to_email=to_email,
        subject=subj,
        body_text=body,
        attachment_path=pdf_path,
        dry_run=args.dry_run,
        force_override=args.force_override,
    )
    _emit(res, code=0 if res.get("ok") else 1)


def cmd_prefill(args) -> None:
    init_db()
    try:
        res = prefill_job_in_chrome(
            job_id=args.job_id,
            request_id=args.request_id or f"agent-{uuid.uuid4().hex[:10]}",
            attach_cv=not args.no_cv,
        )
        _emit(res)
    except PrefillError as e:
        _emit({"ok": False, "code": e.code, "error": e.message}, code=1)


def cmd_import_url(args) -> None:
    is_new, job_id = import_manual_job(
        url=args.url,
        title=args.title or "",
        company=args.company or "",
        location=args.location or "",
        notes=args.notes or "",
    )
    _emit({"ok": True, "created": is_new, "job_id": job_id})


def cmd_sync_replies(_args) -> None:
    init_db()
    _emit(sync_replies_and_bounces())


def cmd_run(args) -> None:
    out = execute_run(
        run_type=args.type,
        trigger="agent",
        only_source=args.source,
        dry_run=args.dry_run,
    )
    _emit(out, code=0 if out.get("ok") else 1)


def main() -> None:
    ap = argparse.ArgumentParser(description="Agent-friendly JSON CLI for Job Hunter Universal.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="Show onboarding state, profile summary, DB counts, and recent replies")

    p_on = sub.add_parser("onboard", help="Parse any CV (.pdf/.docx/.txt/.md) and auto-adapt the system")
    p_on.add_argument("cv_path")
    p_on.add_argument("--apply", action="store_true", help="Persist extracted profile, sources, and timezone")

    p_col = sub.add_parser("collect", help="Discover and deduplicate jobs across enabled sources")
    p_col.add_argument("--source", default=None)
    p_col.add_argument("--max-details", type=int, default=25)

    p_q = sub.add_parser("queue", help="List jobs in the pipeline")
    p_q.add_argument("--status", default="new", choices=["all", "new", "shortlisted", "drafted", "needs_review", "applied", "replied", "interview", "rejected", "skipped"])
    p_q.add_argument("--min-score", type=float, default=None)
    p_q.add_argument("--limit", type=int, default=20)

    p_in = sub.add_parser("inspect", help="Inspect one job's full description, email verification, and prefill mode")
    p_in.add_argument("job_id", type=int)

    p_rev = sub.add_parser("review", help="Score unreviewed 'new' jobs against profile.json")
    p_rev.add_argument("--limit", type=int, default=35)

    p_dec = sub.add_parser("decide", help="Update a job's status/score/track/reason after agent review")
    p_dec.add_argument("job_id", type=int)
    p_dec.add_argument("--status", required=True, choices=["shortlisted", "rejected", "skipped", "needs_review", "applied"])
    p_dec.add_argument("--score", type=float, default=None)
    p_dec.add_argument("--track", default=None)
    p_dec.add_argument("--reason", default=None)

    p_cv = sub.add_parser("build-cv", help="Generate a tailored verified 1-page ATS PDF CV for a job")
    p_cv.add_argument("job_id", type=int)
    p_cv.add_argument("--headline", default=None)
    p_cv.add_argument("--summary", default=None)

    p_dr = sub.add_parser("draft-email", help="Draft and save a cover email + tailored PDF packet")
    p_dr.add_argument("job_id", type=int)
    p_dr.add_argument("--subject", default=None)
    p_dr.add_argument("--body-file", default=None)

    p_snd = sub.add_parser("send", help="Send an application email through guardrail-enforced SMTP")
    p_snd.add_argument("job_id", type=int)
    p_snd.add_argument("--to", default=None)
    p_snd.add_argument("--subject", default=None)
    p_snd.add_argument("--body-file", default=None)
    p_snd.add_argument("--dry-run", action="store_true")
    p_snd.add_argument("--force-override", action="store_true")

    p_pf = sub.add_parser("prefill", help="Open persistent Chrome and pre-fill a portal job (always stops before Submit)")
    p_pf.add_argument("job_id", type=int)
    p_pf.add_argument("--no-cv", action="store_true")
    p_pf.add_argument("--request-id", default=None)

    p_imp = sub.add_parser("import-url", help="Import a vacancy URL manually into the review queue")
    p_imp.add_argument("url")
    p_imp.add_argument("--title", default="")
    p_imp.add_argument("--company", default="")
    p_imp.add_argument("--location", default="")
    p_imp.add_argument("--notes", default="")

    sub.add_parser("sync-replies", help="Check IMAP inbox for recruiter replies, interviews, and bounces")

    p_run = sub.add_parser("run", help="Run a full or partial autopilot cycle")
    p_run.add_argument("--type", default="full_cycle", choices=["full_cycle", "collect", "enrich", "auto_send", "sync_replies"])
    p_run.add_argument("--source", default=None)
    p_run.add_argument("--dry-run", action="store_true")

    args = ap.parse_args()
    dispatch = {
        "status": cmd_status,
        "onboard": cmd_onboard,
        "collect": cmd_collect,
        "queue": cmd_queue,
        "inspect": cmd_inspect,
        "review": cmd_review,
        "decide": cmd_decide,
        "build-cv": cmd_build_cv,
        "draft-email": cmd_draft_email,
        "send": cmd_send,
        "prefill": cmd_prefill,
        "import-url": cmd_import_url,
        "sync-replies": cmd_sync_replies,
        "run": cmd_run,
    }
    dispatch[args.cmd](args)


if __name__ == "__main__":
    main()
