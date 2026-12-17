"""Persistent visible Chrome pre-fill worker (human-submit-only, zero CAPTCHA bypass)."""
import re
import threading
import time
from concurrent.futures import Future, TimeoutError as FutureTimeout
from pathlib import Path
from queue import Queue
from urllib.parse import urlparse

import pymupdf

from autopilot import build_cover_email
from collect import load_profile
from db import DB_PATH, get_conn, get_settings

ROOT = Path(__file__).parent
CHROME_PROFILE_DIR = ROOT / "chrome_profile"
GENERATED_CVS_DIR = (ROOT / "generated_cvs").resolve()

ALLOWED_SCHEMES = {"http", "https"}
BLOCKED_HOSTS = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}


class PrefillError(Exception):
    def __init__(self, http_status: int, code: str, message: str):
        super().__init__(message)
        self.http_status = http_status
        self.code = code
        self.message = message


def _is_safe_url(url: str) -> tuple[bool, str]:
    try:
        u = urlparse(url)
        if u.scheme.lower() not in ALLOWED_SCHEMES:
            return False, f"Unsupported scheme: {u.scheme}"
        host = (u.hostname or "").lower()
        if not host or host in BLOCKED_HOSTS or host.startswith("127.") or host.startswith("10.") or host.startswith("192.168."):
            return False, f"Unsafe destination host: {host}"
        return True, host
    except Exception as e:
        return False, str(e)


def compute_prefill_capability(job: dict, protected_companies: list[str] | None = None) -> tuple[bool, str, str]:
    """Return (prefill_available, prefill_mode: 'fill'|'open_only'|'unavailable', prefill_reason)."""
    url = (job.get("apply_target") or job.get("url") or "").strip()
    if job.get("channel") == "direct_email" or ("@" in url and "://" not in url):
        # Fallback to job.url if it's a web listing, else email-only
        url = (job.get("url") or "").strip()
        if not url.startswith("http"):
            return False, "unavailable", "Direct email role — send via Gmail SMTP instead."

    ok, host = _is_safe_url(url)
    if not ok:
        return False, "unavailable", host

    comp_low = (job.get("company") or "").lower()
    protected = [p.lower() for p in (protected_companies or []) if p]
    if any(p in comp_low for p in protected if p):
        return True, "open_only", "Protected company — opens in Chrome for full manual review."

    if "itpro.lk" in host:
        return True, "fill", "ITPro inline form ready for Chrome pre-fill (CAPTCHA & Submit stay manual)."
    if "rooster.jobs" in host:
        return True, "fill", "Rooster application ready for Chrome pre-fill (CAPTCHA & Submit stay manual)."
    if "xpress.jobs" in host:
        return True, "open_only", "Opens in persistent Chrome so you stay signed into XpressJobs."
    if "ashbyhq.com" in host:
        return True, "fill", "Ashby form ready for Chrome pre-fill (review & Submit stay manual)."
    return True, "open_only", f"Opens {host} in persistent Chrome for manual review & submit."


def _validate_job_pdf(job: dict) -> tuple[Path, str]:
    raw_path = (job.get("tailored_cv_path") or "").strip()
    if not raw_path:
        raise PrefillError(409, "CV_REQUIRED", "Generate a tailored 1-page CV before attaching.")
    p = Path(raw_path).resolve()
    if not p.exists() or GENERATED_CVS_DIR not in p.parents:
        raise PrefillError(409, "CV_INVALID", "CV file is missing or outside generated_cvs/.")
    if f"job{job['id']}_" not in p.name:
        raise PrefillError(409, "CV_INVALID", "CV filename does not match this job ID.")
    if p.stat().st_size > 2_600_000:
        raise PrefillError(409, "CV_INVALID", "CV PDF exceeds 2.5 MB limit.")
    try:
        doc = pymupdf.open(str(p))
        pages = len(doc)
        text_len = len(doc[0].get_text().strip()) if pages else 0
        doc.close()
    except Exception as e:
        raise PrefillError(409, "CV_INVALID", f"Unreadable CV PDF: {e}")
    if pages != 1 or text_len < 200:
        raise PrefillError(409, "CV_INVALID", f"A verified 1-page readable CV is required (got {pages} pages).")
    return p, p.name


def _detect_gates(page) -> list[str]:
    gates = []
    try:
        info = page.evaluate(
            """() => {
                const body = (document.body?.innerText || '').toLowerCase();
                const hasCaptcha = !!document.querySelector('#recaptchaResponse, .g-recaptcha, iframe[src*="recaptcha"], iframe[src*="turnstile"], iframe[src*="hcaptcha"], [data-sitekey]');
                const hasLogin = !!document.querySelector('input[type="password"]') || /sign in to apply|login to apply|log in to continue/.test(body);
                const hasOtp = /verification code|one-time password|enter otp/.test(body);
                return {hasCaptcha, hasLogin, hasOtp};
            }"""
        )
        if info.get("hasLogin"):
            gates.append("login")
        if info.get("hasCaptcha"):
            gates.append("captcha")
        if info.get("hasOtp"):
            gates.append("otp")
    except Exception:
        pass
    return gates


class PersistentChromeWorker:
    """Single dedicated thread owning one Playwright persistent Chrome context (serialized, never headless)."""

    def __init__(self) -> None:
        self._queue: Queue = Queue()
        self._lock = threading.Lock()
        self._busy = False
        self._started = False
        self._thread: threading.Thread | None = None
        self._idempotency_cache: dict[str, dict] = {}
        self._pw = None
        self._context = None

    def _ensure_started(self) -> None:
        with self._lock:
            if not self._started:
                self._started = True
                self._thread = threading.Thread(target=self._loop, name="ChromePrefillWorker", daemon=True)
                self._thread.start()

    def _clear_context(self) -> None:
        self._context = None

    def _ensure_context(self, force_relaunch: bool = False):
        from playwright.sync_api import sync_playwright

        CHROME_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
        if force_relaunch and self._context is not None:
            try:
                self._context.close()
            except Exception:
                pass
            self._context = None

        if self._context is not None:
            try:
                # Verify context is genuinely alive (pages is empty when closed!)
                if len(self._context.pages) > 0:
                    return self._context
                self._context = None
            except Exception:
                self._context = None

        if self._pw is None:
            self._pw = sync_playwright().start()

        try:
            self._context = self._pw.chromium.launch_persistent_context(
                user_data_dir=str(CHROME_PROFILE_DIR),
                channel="chrome",
                headless=False,
                viewport=None,
                args=["--start-maximized"],
            )
        except Exception as e:
            msg = str(e)
            if "ProcessSingleton" in msg or ("profile" in msg.lower() and "lock" in msg.lower()):
                raise PrefillError(503, "PROFILE_LOCKED", "Dedicated Chrome profile is locked by another process.")
            try:
                self._context = self._pw.chromium.launch_persistent_context(
                    user_data_dir=str(CHROME_PROFILE_DIR),
                    headless=False,
                    viewport=None,
                )
            except Exception as e2:
                raise PrefillError(503, "CHROME_UNAVAILABLE", f"Could not launch visible Chrome: {e2}")
        try:
            self._context.on("close", lambda _c: self._clear_context())
        except Exception:
            pass
        return self._context

    def _new_page_resilient(self):
        """Open a fresh tab, auto-relaunching persistent Chrome if the user closed the previous window."""
        for attempt in range(2):
            ctx = self._ensure_context(force_relaunch=(attempt == 1))
            try:
                # Reuse sole initial about:blank tab on a brand-new window
                if len(ctx.pages) == 1 and (ctx.pages[0].url in ("about:blank", "chrome://newtab/", "")):
                    return ctx.pages[0]
                return ctx.new_page()
            except Exception as e:
                if attempt == 0 and ("closed" in str(e).lower() or "target" in str(e).lower()):
                    self._context = None
                    continue
                raise PrefillError(503, "CHROME_UNAVAILABLE", f"Could not open Chrome tab: {e}")

    def _loop(self) -> None:
        while True:
            task, fut = self._queue.get()
            try:
                res = self._run_prefill(task)
                fut.set_result(res)
            except PrefillError as pe:
                fut.set_exception(pe)
            except Exception as e:
                fut.set_exception(PrefillError(503, "CHROME_UNAVAILABLE", f"Chrome pre-fill error: {e}"))
            finally:
                with self._lock:
                    self._busy = False

    def submit_prefill(self, job: dict, request_id: str, attach_cv: bool, timeout_sec: float = 40.0) -> dict:
        with self._lock:
            if request_id in self._idempotency_cache:
                cached = self._idempotency_cache[request_id]
                if cached.get("job_id") != job["id"]:
                    raise PrefillError(409, "REQUEST_CONFLICT", "request_id was already used for a different job.")
                return cached
            if self._busy:
                raise PrefillError(409, "BROWSER_BUSY", "Another Chrome pre-fill operation is currently in progress.")
            self._busy = True

        self._ensure_started()
        fut: Future = Future()
        self._queue.put(({"job": job, "request_id": request_id, "attach_cv": attach_cv}, fut))
        try:
            res = fut.result(timeout=timeout_sec)
            with self._lock:
                self._idempotency_cache[request_id] = res
            return res
        except FutureTimeout:
            raise PrefillError(504, "BROWSER_TIMEOUT", "Browser pre-fill timed out after 40s.")

    def _run_prefill(self, task: dict) -> dict:
        job = task["job"]
        request_id = task["request_id"]
        attach_cv = bool(task["attach_cv"])

        profile = load_profile()
        cand = profile["candidate"]
        settings = get_settings()

        target_url = (job.get("apply_target") or job.get("url") or "").strip()
        if not target_url.startswith("http"):
            target_url = (job.get("url") or "").strip()
        ok, host = _is_safe_url(target_url)
        if not ok:
            raise PrefillError(403, "UNSAFE_DESTINATION", host)

        cv_path: Path | None = None
        cv_filename: str | None = None
        if attach_cv:
            cv_path, cv_filename = _validate_job_pdf(job)

        _, cover_body = build_cover_email(job, profile)
        comp_low = (job.get("company") or "").lower()
        protected = [p.lower() for p in settings.get("protected_companies", []) if p]
        is_protected = any(p in comp_low for p in protected if p)

        page = self._new_page_resilient()
        page.bring_to_front()
        page.goto(target_url, wait_until="domcontentloaded", timeout=25000)
        time.sleep(1.0)

        final_ok, final_host = _is_safe_url(page.url)
        if not final_ok:
            raise PrefillError(403, "UNSAFE_DESTINATION", f"Redirected to unsafe host: {final_host}")

        gates = _detect_gates(page)
        filled: list[str] = []
        unfilled: list[str] = []
        cv_attached = False

        # Protected companies -> strictly open-only!
        if is_protected:
            gates = list(dict.fromkeys(["protected_company"] + gates + ["submit"]))
            return {
                "ok": True,
                "job_id": job["id"],
                "request_id": request_id,
                "status": "opened_only",
                "adapter": "generic",
                "browser_open": True,
                "destination_host": final_host,
                "filled_fields": [],
                "unfilled_fields": ["all_fields"],
                "cv_attached": False,
                "cv_filename": cv_filename,
                "gates": gates,
                "submitted": False,
                "message": f"Protected company ({job.get('company')}) opened in Chrome for manual review & submission.",
            }

        # Login gate -> stop immediately so user signs in manually
        if "login" in gates:
            adapter = "xpress" if "xpress.jobs" in final_host else ("rooster" if "rooster.jobs" in final_host else "generic")
            gates = list(dict.fromkeys(gates + ["submit"]))
            return {
                "ok": True,
                "job_id": job["id"],
                "request_id": request_id,
                "status": "opened_only",
                "adapter": adapter,
                "browser_open": True,
                "destination_host": final_host,
                "filled_fields": [],
                "unfilled_fields": ["login_required"],
                "cv_attached": False,
                "cv_filename": cv_filename,
                "gates": gates,
                "submitted": False,
                "message": f"Sign in on {final_host} in the opened Chrome window (session stays saved for future runs).",
            }

        # Adapter 1: ITPro.lk inline form (#frm-apply-online)
        if "itpro.lk" in final_host:
            adapter = "itpro_inline"
            try:
                page.evaluate("() => { const b = document.querySelector('button.apply-btn'); if (b) b.click(); }")
                time.sleep(0.4)
                form_ok = page.locator("#frm-apply-online").count() > 0
                if form_ok:
                    if page.locator("#frm-apply-online input[name='apply_name'], #frm-apply-online input[name*='name']").count() > 0:
                        page.locator("#frm-apply-online input[name='apply_name'], #frm-apply-online input[name*='name']").first.fill(cand["full_name"])
                        filled.append("full_name")
                    if page.locator("#frm-apply-online input[type='email'], #frm-apply-online input[name*='email']").count() > 0:
                        page.locator("#frm-apply-online input[type='email'], #frm-apply-online input[name*='email']").first.fill(cand["email"])
                        filled.append("email")
                    if page.locator("#frm-apply-online textarea").count() > 0:
                        page.locator("#frm-apply-online textarea").first.fill(cover_body)
                        filled.append("cover_message")
                    if attach_cv and cv_path and page.locator("#frm-apply-online input[type='file']").count() > 0:
                        page.locator("#frm-apply-online input[type='file']").first.set_input_files(str(cv_path))
                        cv_attached = True
                    page.evaluate("() => { document.getElementById('frm-apply-online')?.scrollIntoView({block:'center'}); }")
                else:
                    unfilled.append("inline_form_not_found")
            except Exception:
                unfilled.append("form_error")
            gates = list(dict.fromkeys(gates + ["captcha", "submit"]))
            return {
                "ok": True,
                "job_id": job["id"],
                "request_id": request_id,
                "status": "needs_user",
                "adapter": adapter,
                "browser_open": True,
                "destination_host": final_host,
                "filled_fields": filled,
                "unfilled_fields": unfilled,
                "cv_attached": cv_attached,
                "cv_filename": cv_filename if cv_attached else None,
                "gates": gates,
                "submitted": False,
                "message": "ITPro.lk form pre-filled in Chrome. Complete reCAPTCHA and click Submit.",
            }

        # Adapter 2: Rooster.jobs (fill standard visible fields, stop strictly before reCAPTCHA & Submit)
        if "rooster.jobs" in final_host:
            adapter = "rooster"
            try:
                # Click Apply button if application form isn't expanded yet
                apply_btn = page.locator("button:has-text('Apply')").first
                if apply_btn.count() > 0 and page.locator("input[type='email']").count() == 0:
                    apply_btn.click(timeout=4000)
                    time.sleep(0.8)
                self._fill_standard_inputs(page, cand, cover_body, filled, unfilled)
                if attach_cv and cv_path and page.locator("input[type='file']").count() > 0:
                    page.locator("input[type='file']").first.set_input_files(str(cv_path))
                    cv_attached = True
            except Exception:
                pass
            gates = list(dict.fromkeys(_detect_gates(page) + ["captcha", "submit"]))
            return {
                "ok": True,
                "job_id": job["id"],
                "request_id": request_id,
                "status": "needs_user" if filled or cv_attached else "opened_only",
                "adapter": adapter,
                "browser_open": True,
                "destination_host": final_host,
                "filled_fields": filled,
                "unfilled_fields": unfilled,
                "cv_attached": cv_attached,
                "cv_filename": cv_filename if cv_attached else None,
                "gates": gates,
                "submitted": False,
                "message": "Rooster application ready in Chrome. Review any custom questions, clear reCAPTCHA, and click Submit.",
            }

        # Adapter 3: Ashby (standard fields + CV upload, always human-submit-only)
        if "ashbyhq.com" in final_host:
            adapter = "ashby"
            try:
                app_tab = page.locator("button:has-text('Application'), a:has-text('Apply')").first
                if app_tab.count() > 0 and page.locator("input[type='email']").count() == 0:
                    app_tab.click(timeout=4000)
                    time.sleep(0.8)
                self._fill_standard_inputs(page, cand, cover_body, filled, unfilled)
                if attach_cv and cv_path and page.locator("input[type='file']").count() > 0:
                    page.locator("input[type='file']").first.set_input_files(str(cv_path))
                    cv_attached = True
            except Exception:
                pass
            gates = list(dict.fromkeys(_detect_gates(page) + ["screening_questions", "submit"]))
            return {
                "ok": True,
                "job_id": job["id"],
                "request_id": request_id,
                "status": "ready_for_review" if (filled or cv_attached) else "opened_only",
                "adapter": adapter,
                "browser_open": True,
                "destination_host": final_host,
                "filled_fields": filled,
                "unfilled_fields": unfilled,
                "cv_attached": cv_attached,
                "cv_filename": cv_filename if cv_attached else None,
                "gates": gates,
                "submitted": False,
                "message": "Ashby form pre-filled in Chrome. Review screening questions and click Submit.",
            }

        # Adapter 4: XpressJobs or generic portal -> open-only for safety
        adapter = "xpress" if "xpress.jobs" in final_host else "generic"
        gates = list(dict.fromkeys(gates + ["unsupported_automation", "submit"]))
        return {
            "ok": True,
            "job_id": job["id"],
            "request_id": request_id,
            "status": "opened_only",
            "adapter": adapter,
            "browser_open": True,
            "destination_host": final_host,
            "filled_fields": [],
            "unfilled_fields": [],
            "cv_attached": False,
            "cv_filename": cv_filename,
            "gates": gates,
            "submitted": False,
            "message": f"Opened {final_host} in persistent Chrome. Complete and submit manually, then click Mark applied.",
        }

    def _fill_standard_inputs(self, page, cand: dict, cover_body: str, filled: list[str], unfilled: list[str]) -> None:
        """Fill ONLY unambiguous, empty standard fields from profile.json (never overwrite user values, never touch consent/legal/submit)."""
        full_name = (cand.get("full_name") or "").strip()
        name_parts = full_name.split() if full_name else []
        first_name = name_parts[0] if name_parts else ""
        last_name = " ".join(name_parts[1:]) if len(name_parts) > 1 else ""
        phone = (cand.get("phone") or cand.get("whatsapp") or "").strip()
        candidates = [
            ("full_name", ["input[name*='full_name' i]", "input[name='name' i]", "input[placeholder*='Full name' i]", "input[aria-label*='Full name' i]"], full_name),
            ("first_name", ["input[name*='first_name' i]", "input[name*='firstName' i]", "input[placeholder*='First name' i]"], first_name),
            ("last_name", ["input[name*='last_name' i]", "input[name*='lastName' i]", "input[placeholder*='Last name' i]"], last_name),
            ("email", ["input[type='email']", "input[name*='email' i]"], (cand.get("email") or "").strip()),
            ("phone", ["input[type='tel']", "input[name*='phone' i]", "input[placeholder*='Phone' i]"], phone),
            ("linkedin", ["input[name*='linkedin' i]", "input[placeholder*='linkedin' i]", "input[aria-label*='LinkedIn' i]"], (cand.get("linkedin") or "").strip()),
            ("github", ["input[name*='github' i]", "input[placeholder*='github' i]", "input[aria-label*='GitHub' i]"], (cand.get("github") or "").strip()),
            ("portfolio", ["input[name*='portfolio' i]", "input[name*='website' i]", "input[placeholder*='Portfolio' i]"], (cand.get("portfolio") or "").strip()),
        ]
        for field_key, selectors, val in candidates:
            if not val:
                continue
            for sel in selectors:
                loc = page.locator(sel)
                if loc.count() == 1 and loc.first.is_visible():
                    cur = (loc.first.input_value() or "").strip()
                    if not cur:
                        loc.first.fill(val)
                        filled.append(field_key)
                    break


CHROME_WORKER = PersistentChromeWorker()


def prefill_job_in_chrome(job_id: int, request_id: str, attach_cv: bool, db_path: Path = DB_PATH) -> dict:
    with get_conn(db_path) as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            raise PrefillError(404, "JOB_NOT_FOUND", f"Job #{job_id} not found.")
        job = dict(row)
        if job.get("status") in ("applied", "replied", "interview"):
            raise PrefillError(409, "ALREADY_APPLIED", f"Job #{job_id} is already marked {job['status']}.")
        vg = job.get("vacancy_group_id")
        if vg is not None:
            dup = conn.execute(
                "SELECT id FROM jobs WHERE vacancy_group_id = ? AND id != ? AND status IN ('applied','replied','interview') LIMIT 1",
                (vg, job_id),
            ).fetchone()
            if dup:
                raise PrefillError(409, "DUPLICATE_APPLICATION", f"Already applied to this vacancy via job #{dup['id']}.")

    return CHROME_WORKER.submit_prefill(job=job, request_id=request_id, attach_cv=attach_cv)
