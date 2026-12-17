"""SQLite WAL database + additive migrations + autopilot state for Job Hunter Universal."""
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, parse_qsl, urlencode, urlparse

from email_resolver import (
    IGNORE_DOMAINS, evaluate_email_evidence, normalize_company_name, normalize_title, verified_ocr_digest,
)

DB_PATH = Path(__file__).parent / "jobs.db"
PROFILE_PATH = Path(__file__).parent / "profile.json"

DEFAULT_SETTINGS = {
    "mode": "draft_only",  # paused | draft_only | automatic
    "paused": False,
    "min_llm_score": 8.2,
    "shortlist_score": 7.5,
    "daily_send_cap": 10,
    "min_spacing_minutes": 5,
    "send_window_start": "08:30",
    "send_window_end": "20:00",
    "company_cooldown_days": 14,
    "protected_companies": [
        "Google",
        "Microsoft",
        "Meta",
        "Amazon",
        "Apple",
    ],
    "schedule": {
        "enabled": False,
        "days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
        "time": "08:30",
        "timezone": "UTC",
    },
    "enabled_sources": [
        "ashby",
        "greenhouse",
        "lever",
        "himalayas",
        "remotive",
        "hn_hiring",
    ],
    "version": 1,
}

EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
OPEN_ATS_HOSTS = ("ashbyhq.com", "greenhouse.io", "lever.co", "bamboohr.com", "workable.com", "smartrecruiters.com")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_conn(db_path: Path = DB_PATH) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def extract_domain(target: str) -> str:
    t = (target or "").strip().lower()
    if "@" in t and "://" not in t:
        return t.split("@", 1)[-1].strip()
    if t.startswith("http"):
        host = urlparse(t).netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        return host
    return ""


def extract_external_id(source: str, url: str) -> str | None:
    if not url:
        return None
    src = (source or "").lower()
    if src == "topjobs.lk":
        qs = parse_qs(urlparse(url).query)
        jc = (qs.get("jc") or [""])[0].strip()
        return f"jc:{jc}" if jc else None
    if src == "itpro.lk":
        m = re.search(r"/job/(\d+)", url)
        return f"itpro:{m.group(1)}" if m else None
    if src in ("rooster.jobs", "xpress.jobs"):
        path = urlparse(url).path
        match = re.search(r"/jobs?/(?:(?:view|apply)/)?(\d+)(?:[-/]|$)", path, re.I)
        return f"{src.split('.')[0]}:{match.group(1)}" if match else None
    if src.startswith("ashby:") or "ashbyhq.com" in url:
        parts = [p for p in urlparse(url).path.split("/") if p]
        return f"ashby:{parts[-1]}" if parts else None
    if src == "hn_hiring":
        m = re.search(r"id=(\d+)", url)
        return f"hn:{m.group(1)}" if m else None
    return None


def infer_channel(job: dict, protected_companies: list[str] | None = None) -> tuple[str, int, str]:
    """Return (channel, captcha_gated, company_domain)."""
    company = (job.get("company") or "").lower()
    protected = [p.lower() for p in (protected_companies or DEFAULT_SETTINGS["protected_companies"])]
    target = (job.get("apply_target") or "").strip()
    target_low = target.lower()
    source = (job.get("source") or "").lower()

    if any(p in company for p in protected if p):
        return "manual_one_shot", 1, extract_domain(target)

    if (job.get("email_verified", True) and EMAIL_RE.fullmatch(target)
            and evaluate_email_evidence(job, target)["email_verified"]):
        return "direct_email", 0, extract_domain(target)

    if not target_low.startswith(("http://", "https://")):
        target = job.get("application_url") or job.get("url") or ""
        target_low = target.lower()

    if any(h in target_low for h in OPEN_ATS_HOSTS):
        return "open_ats", 0, extract_domain(target)

    if "itpro.lk/job/" in target_low or "topjobs.lk" in target_low or "oraclecloud.com" in target_low:
        return "captcha_portal", 1, extract_domain(target)

    if source in ("itpro.lk", "topjobs.lk", "rooster.jobs", "xpress.jobs") and not target:
        return "captcha_portal", 1, ""

    if target_low.startswith("http"):
        return "captcha_portal", 0, extract_domain(target)

    return "unknown", 0, ""


def init_db(db_path: Path = DB_PATH) -> None:
    with get_conn(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                url TEXT UNIQUE NOT NULL,
                source TEXT NOT NULL,
                company TEXT,
                title TEXT NOT NULL,
                location TEXT,
                posted_at TEXT,
                description TEXT,
                image_url TEXT,
                apply_type TEXT DEFAULT 'unknown',
                apply_target TEXT,
                pre_score REAL DEFAULT 0.0,
                llm_score REAL,
                track TEXT,
                status TEXT DEFAULT 'new',
                reject_reason TEXT,
                tailored_cv_path TEXT,
                gmail_draft_id TEXT,
                notes TEXT,
                first_seen_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
            CREATE INDEX IF NOT EXISTS idx_jobs_source ON jobs(source);

            CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_type TEXT NOT NULL,
                trigger TEXT NOT NULL DEFAULT 'manual',
                status TEXT NOT NULL DEFAULT 'running',
                stage TEXT NOT NULL DEFAULT 'collect',
                started_at TEXT NOT NULL,
                finished_at TEXT,
                stats_json TEXT NOT NULL DEFAULT '{}',
                error_text TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS run_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
                timestamp TEXT NOT NULL,
                stage TEXT NOT NULL,
                source TEXT DEFAULT '',
                job_id INTEGER,
                job_label TEXT DEFAULT '',
                message TEXT NOT NULL,
                outcome TEXT NOT NULL DEFAULT 'info'
            );
            CREATE INDEX IF NOT EXISTS idx_run_events_run ON run_events(run_id, id DESC);

            CREATE TABLE IF NOT EXISTS sent_emails (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
                run_id INTEGER REFERENCES runs(id),
                transport TEXT NOT NULL,
                to_email TEXT NOT NULL,
                company_domain TEXT DEFAULT '',
                subject TEXT NOT NULL,
                body_text TEXT NOT NULL,
                attachment_path TEXT DEFAULT '',
                message_id TEXT UNIQUE,
                gmail_thread_id TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'queued',
                sent_at TEXT,
                last_event_at TEXT,
                error_text TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                UNIQUE(job_id, to_email)
            );
            CREATE INDEX IF NOT EXISTS idx_sent_emails_thread ON sent_emails(gmail_thread_id);
            CREATE INDEX IF NOT EXISTS idx_sent_emails_domain ON sent_emails(company_domain);

            CREATE TABLE IF NOT EXISTS email_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sent_email_id INTEGER REFERENCES sent_emails(id) ON DELETE CASCADE,
                job_id INTEGER REFERENCES jobs(id) ON DELETE CASCADE,
                imap_uid TEXT,
                gmail_thread_id TEXT DEFAULT '',
                event_type TEXT NOT NULL,
                from_email TEXT DEFAULT '',
                subject TEXT DEFAULT '',
                snippet TEXT DEFAULT '',
                received_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(imap_uid, event_type)
            );
            CREATE INDEX IF NOT EXISTS idx_email_events_job ON email_events(job_id, received_at DESC);

            CREATE TABLE IF NOT EXISTS source_runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id INTEGER REFERENCES runs(id) ON DELETE CASCADE,
                source TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'healthy',
                discovered_count INTEGER DEFAULT 0,
                new_count INTEGER DEFAULT 0,
                error_text TEXT DEFAULT '',
                checked_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_source_runs_src ON source_runs(source, checked_at DESC);

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS schema_migrations (name TEXT PRIMARY KEY);

            CREATE TABLE IF NOT EXISTS email_verifications (
                id INTEGER PRIMARY KEY,
                job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
                force_override INTEGER NOT NULL,
                evidence_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )

        # Idempotent column additions on jobs
        conn.execute("BEGIN IMMEDIATE")
        existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(jobs)").fetchall()}
        add_cols = [
            ("external_id", "TEXT"),
            ("channel", "TEXT DEFAULT 'unknown'"),
            ("captcha_gated", "INTEGER DEFAULT 0"),
            ("company_domain", "TEXT DEFAULT ''"),
            ("apply_subject_hint", "TEXT DEFAULT ''"),
            ("ocr_text", "TEXT DEFAULT ''"),
            ("detail_fetched_at", "TEXT"),
            ("submitted_at", "TEXT"),
            ("vacancy_group_id", "INTEGER"),
            ("duplicate_of", "INTEGER"),
            ("employer_domain", "TEXT DEFAULT ''"),
            ("application_url", "TEXT DEFAULT ''"),
            ("email_verified", "INTEGER DEFAULT 0"),
            ("email_evidence_json", "TEXT DEFAULT ''"),
        ]
        for col, col_type in add_cols:
            if col not in existing_cols:
                conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} {col_type}")

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_source_extid ON jobs(source, external_id)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_jobs_channel_score ON jobs(channel, captcha_gated, COALESCE(llm_score, pre_score) DESC)"
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_company_domain ON jobs(company_domain)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_vacancy_group ON jobs(vacancy_group_id)")

        # Seed default settings if absent
        ts = now_iso()
        for key, val in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings (key, value_json, updated_at) VALUES (?, ?, ?)",
                (key, json.dumps(val), ts),
            )

        migration = conn.execute(
            "INSERT OR IGNORE INTO schema_migrations(name) VALUES ('remove-scheduled-xpress')"
        )
        if migration.rowcount:
            raw = conn.execute("SELECT value_json FROM settings WHERE key='enabled_sources'").fetchone()[0]
            try:
                sources = json.loads(raw)
            except ValueError:
                sources = None
            if isinstance(sources, list) and "xpress.jobs" in sources:
                conn.execute(
                    "UPDATE settings SET value_json=?, updated_at=? WHERE key='enabled_sources'",
                    (json.dumps([s for s in sources if s != "xpress.jobs"]), ts),
                )


_PRIORITY = {"applied": 6, "interview": 6, "replied": 6, "needs_review": 5,
             "drafted": 4, "shortlisted": 3, "new": 2, "skipped": 1, "rejected": 0}


def _application_url(job: dict) -> str:
    for value in (job.get("application_url"), job.get("apply_target"), job.get("url")):
        if value and value.lower().startswith(("https://", "http://")):
            return value.strip()
    return ""


def _canonical_url(value: str) -> str:
    if not value:
        return ""
    try:
        url = urlparse(value)
        host = (url.hostname or "").lower().removeprefix("www.")
        if not host or url.username:
            return ""
        if url.port and (url.scheme, url.port) not in {("https", 443), ("http", 80)}:
            host += f":{url.port}"
    except ValueError:
        return ""
    query = sorted((key, val) for key, val in parse_qsl(url.query, keep_blank_values=True)
                   if not key.lower().startswith("utm_") and key.lower() not in {"fbclid", "gclid"})
    # Keep fragment-based SPA routes and job identifiers in query parameters.
    fragment = url.fragment if url.fragment.startswith(("/", "!")) else ""
    return url._replace(netloc=host, path=url.path.rstrip("/"), query=urlencode(query), fragment=fragment).geturl()


def assign_vacancy_groups(db_path: Path = DB_PATH) -> dict:
    """Link listings by vacancy URL or by a cross-board company, role and location match."""
    init_db(db_path)
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        return refresh_vacancy_groups(conn)


def refresh_vacancy_groups(conn: sqlite3.Connection, preserve_applied: bool = False) -> dict:
    """Refresh within the caller's write transaction, including just-imported jobs."""
    rows = conn.execute(
        """SELECT id, source, company, title, location, status, first_seen_at, url,
                  application_url, apply_target, vacancy_group_id, duplicate_of
           FROM jobs ORDER BY id"""
    )
    return _group_rows(conn, [dict(r) for r in rows], preserve_applied)


def _group_rows(conn: sqlite3.Connection, jobs: list[dict], preserve_applied: bool = False) -> dict:
    # Union both kinds of matches so an indirect match also shares one primary.
    parent = {j["id"]: j["id"] for j in jobs}

    def root(key):
        while key != parent[key]:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    urls = {}
    roles = {}
    for job in jobs:
        company = normalize_company_name(job["company"])
        if not company:
            continue
        jid = job["id"]
        url = _canonical_url(_application_url(job))
        if url:
            parent[root(jid)] = root(urls.setdefault(url, jid))
        title = normalize_title(job["title"])
        if title:
            key = (company, title, normalize_title(job["location"]))
            roles.setdefault(key, []).append(job)

    for matches in roles.values():
        boards = {j["source"].casefold().split(":")[0] for j in matches}
        if len(boards) > 1:
            primary = root(matches[0]["id"])
            for match in matches[1:]:
                parent[root(match["id"])] = primary

    groups = {}
    for job in jobs:
        groups.setdefault(root(job["id"]), []).append(job)
    changes = []
    for members in groups.values():
        primary = min(members, key=lambda j: (-_PRIORITY.get(j["status"], 0), j["first_seen_at"], j["id"]))
        gid = primary["id"]
        for job in members:
            if preserve_applied and job["status"] in ("applied", "replied", "interview"):
                continue
            duplicate = None if job["id"] == gid else gid
            if (job["vacancy_group_id"], job["duplicate_of"]) != (gid, duplicate):
                changes.append((gid, duplicate, job["id"]))
    conn.executemany("UPDATE jobs SET vacancy_group_id=?, duplicate_of=? WHERE id=?", changes)
    return {"groups": len(groups), "duplicates": len(jobs) - len(groups), "updated": len(changes)}


def _route_fields(job: dict) -> dict:
    target = (job.get("apply_target") or "").strip()
    evidence = evaluate_email_evidence(job, target if "@" in target and "://" not in target else None)
    if digest := verified_ocr_digest(job):
        evidence["verified_ocr_sha256"] = digest
    # A portal may mention a valid email alternative. Keep the selected route until
    # that particular recipient is explicitly selected by the collector or user.
    verified = int(evidence["email_verified"] and target.lower() == evidence["recipient"])
    channel, gated, domain = infer_channel({**job, "email_verified": verified})
    return {"email_verified": verified, "email_evidence_json": json.dumps(evidence),
            "channel": channel, "captcha_gated": gated, "company_domain": domain,
            "application_url": _application_url(job)}


def backfill_metadata(db_path: Path = DB_PATH) -> dict:
    """Backfill external_id, channel, captcha_gated, company_domain on legacy rows and suppress TopJobs rid= dupes."""
    init_db(db_path)
    updated = 0
    dupes_marked = 0
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = [dict(r) for r in conn.execute("SELECT * FROM jobs ORDER BY id ASC")]
        seen_topjobs_jc: dict[str, dict] = {}
        for d in rows:
            ext_id = d.get("external_id") or extract_external_id(d["source"], d["url"])
            if d["status"] not in ("applied", "replied", "interview"):
                fields = {**_route_fields(d), "external_id": ext_id}
                if not d.get("detail_fetched_at") and (d.get("description") or "").strip():
                    fields["detail_fetched_at"] = d["updated_at"]
                if any(d[k] != v for k, v in fields.items()):
                    cols = ", ".join(f"{key}=?" for key in fields)
                    conn.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*fields.values(), d["id"]))
                    updated += 1

            # Mark lower-priority duplicate TopJobs jc= rows as skipped if still 'new'
            if d["source"] == "topjobs.lk" and ext_id:
                prev = seen_topjobs_jc.get(ext_id)
                if prev is None:
                    seen_topjobs_jc[ext_id] = d
                else:
                    if _PRIORITY.get(d["status"], 0) > _PRIORITY.get(prev["status"], 0):
                        if prev["status"] == "new":
                            conn.execute(
                                "UPDATE jobs SET status='skipped', reject_reason='Duplicate TopJobs listing (rid drift)' WHERE id=?",
                                (prev["id"],),
                            )
                            dupes_marked += 1
                            prev["status"] = "skipped"
                        seen_topjobs_jc[ext_id] = d
                    elif d["status"] == "new":
                        conn.execute(
                            "UPDATE jobs SET status='skipped', reject_reason='Duplicate TopJobs listing (rid drift)' WHERE id=?",
                            (d["id"],),
                        )
                        dupes_marked += 1
                        d["status"] = "skipped"
        _group_rows(conn, rows, preserve_applied=True)
    return {"updated": updated, "topjobs_dupes_marked_skipped": dupes_marked}


def get_settings(db_path: Path = DB_PATH) -> dict:
    init_db(db_path)
    out = dict(DEFAULT_SETTINGS)
    with get_conn(db_path) as conn:
        for r in conn.execute("SELECT key, value_json FROM settings").fetchall():
            try:
                out[r["key"]] = json.loads(r["value_json"])
            except Exception:
                pass
    return out


def set_setting(key: str, value, db_path: Path = DB_PATH) -> None:
    ts = now_iso()
    with get_conn(db_path) as conn:
        conn.execute(
            """INSERT INTO settings (key, value_json, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at""",
            (key, json.dumps(value), ts),
        )


def save_settings(patch: dict, db_path: Path = DB_PATH) -> dict:
    ts = now_iso()
    cur = get_settings(db_path)
    new_version = int(cur.get("version", 1)) + 1
    patch = dict(patch)
    patch["version"] = new_version
    with get_conn(db_path) as conn:
        for k, v in patch.items():
            if k in ("GMAIL_USER", "GMAIL_APP_PASSWORD"):
                continue
            conn.execute(
                """INSERT INTO settings (key, value_json, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, updated_at=excluded.updated_at""",
                (k, json.dumps(v), ts),
            )
    return get_settings(db_path)


def upsert_job(job: dict, db_path: Path = DB_PATH) -> tuple[bool, int]:
    """Insert job if neither URL nor (source, external_id) is seen. Returns (is_new, job_id)."""
    ts = now_iso()
    ext_id = job.get("external_id") or extract_external_id(job.get("source", ""), job.get("url", ""))
    with get_conn(db_path) as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM jobs WHERE url = ?", (job["url"],)).fetchone()
        if not row and ext_id:
            row = conn.execute(
                "SELECT * FROM jobs WHERE source = ? AND external_id = ? ORDER BY id LIMIT 1",
                (job["source"], ext_id),
            ).fetchone()
        if row:
            if row["status"] in ("applied", "replied", "interview"):
                return False, int(row["id"])
            current = dict(row)
            updates = {}
            placeholder = (row["description"] or "").strip().casefold().startswith("spa listing")
            incoming = (job.get("description") or "").strip()
            has_detail = incoming and not incoming.casefold().startswith("spa listing")
            target = (job.get("apply_target") or "").strip()
            email_candidate = target and (job.get("apply_type") == "email" or EMAIL_RE.fullmatch(target))
            # A newly scraped contact must not erase an existing no-email instruction.
            conflict = (email_candidate and not placeholder
                        and evaluate_email_evidence(current, target)["decision"] == "prohibited")
            if (has_detail and incoming != row["description"] and not conflict
                    and (placeholder or not row["description"] or email_candidate or row["apply_type"] == "email")):
                updates.update(description=incoming, detail_fetched_at=ts)
            for key in ("company", "title", "location", "image_url", "employer_domain"):
                if job.get(key) and (placeholder or not row[key]):
                    updates[key] = job[key]
            for key in ("ocr_text", "apply_subject_hint", "application_url"):
                if job.get(key):
                    updates[key] = job[key]
            if not row["external_id"] and ext_id:
                updates["external_id"] = ext_id

            merged = {**current, **updates}
            if "ocr_verified" in job and job.get("ocr_text"):
                merged["ocr_verified"] = job["ocr_verified"]
            if email_candidate:
                evidence = evaluate_email_evidence(merged, target)
                if evidence["email_verified"] or not row["apply_target"]:
                    updates.update(apply_type="email", apply_target=target)
            elif target.startswith(("https://", "http://")) and (placeholder or not row["apply_target"]):
                updates.update(apply_type="portal", apply_target=target,
                               application_url=job.get("application_url") or target)
            updates.update(_route_fields({**merged, **updates}))
            updates = {k: v for k, v in updates.items() if v != row[k]}
            if updates:
                if updates.keys() & {"company", "title", "location", "application_url"}:
                    updates.update(vacancy_group_id=None, duplicate_of=None)
                updates["updated_at"] = ts
                cols = ", ".join(f"{k} = ?" for k in updates)
                conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?", (*updates.values(), row["id"]))
            return False, int(row["id"])

        route = _route_fields(job)
        if job.get("channel") and job["channel"] != "direct_email" and route["channel"] != "manual_one_shot":
            route["channel"] = job["channel"]
        if job.get("captcha_gated"):
            route["captcha_gated"] = 1
        if job.get("company_domain"):
            route["company_domain"] = job["company_domain"]

        fields = {
            "url": job["url"], "source": job["source"], "title": job["title"],
            "notes": job.get("notes") or "",
            "company": job.get("company") or "", "location": job.get("location") or "",
            "posted_at": job.get("posted_at") or "", "description": job.get("description") or "",
            "image_url": job.get("image_url") or "", "apply_type": job.get("apply_type") or "unknown",
            "apply_target": job.get("apply_target") or "", "pre_score": float(job.get("pre_score") or 0),
            "track": job.get("track") or "", "status": job.get("status") or "new",
            "reject_reason": job.get("reject_reason") or "", "external_id": ext_id,
            "apply_subject_hint": job.get("apply_subject_hint") or "", "ocr_text": job.get("ocr_text") or "",
            "employer_domain": job.get("employer_domain") or "",
            "detail_fetched_at": ts if job.get("description") or job.get("ocr_text") else None,
            "first_seen_at": ts, "updated_at": ts, **route,
        }
        cur = conn.execute(
            f"INSERT INTO jobs ({', '.join(fields)}) VALUES ({', '.join('?' for _ in fields)})",
            tuple(fields.values()),
        )
        return True, int(cur.lastrowid)


def update_job(job_id: int, fields: dict, db_path: Path = DB_PATH) -> None:
    if not fields:
        return
    fields = dict(fields)
    if fields.keys() & {"company", "title", "location", "application_url"}:
        fields.update(vacancy_group_id=None, duplicate_of=None)
    fields["updated_at"] = now_iso()
    with get_conn(db_path) as conn:
        if fields.keys() & {"description", "ocr_text", "ocr_verified", "apply_target", "apply_type",
                            "channel", "email_verified", "email_evidence_json"}:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if not row:
                return
            fields.pop("email_evidence_json", None)
            route = _route_fields({**dict(row), **fields})
            fields.pop("ocr_verified", None)
            if fields.get("channel") and fields["channel"] != "direct_email":
                route["channel"] = fields["channel"]
            fields.update(route)
        cols = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE jobs SET {cols} WHERE id = ?", (*fields.values(), job_id))


def get_jobs_by_status(statuses: list[str], limit: int = 50, db_path: Path = DB_PATH) -> list[dict]:
    placeholders = ",".join("?" for _ in statuses)
    with get_conn(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT * FROM jobs
            WHERE status IN ({placeholders})
            ORDER BY COALESCE(llm_score, pre_score) DESC, id DESC
            LIMIT ?
            """,
            (*statuses, limit),
        ).fetchall()
    return [dict(r) for r in rows]


def summary_counts(db_path: Path = DB_PATH) -> dict:
    with get_conn(db_path) as conn:
        rows = conn.execute("SELECT status, COUNT(*) as cnt FROM jobs GROUP BY status").fetchall()
    return {r["status"]: r["cnt"] for r in rows}


def create_run(run_type: str, trigger: str = "manual", db_path: Path = DB_PATH) -> int:
    ts = now_iso()
    with get_conn(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO runs (run_type, trigger, status, stage, started_at, stats_json) VALUES (?, ?, 'running', 'collect', ?, '{}')",
            (run_type, trigger, ts),
        )
        return int(cur.lastrowid)


def update_run(run_id: int, stage: str | None = None, status: str | None = None, stats: dict | None = None, error_text: str | None = None, finished: bool = False, db_path: Path = DB_PATH) -> None:
    fields: dict = {}
    if stage is not None:
        fields["stage"] = stage
    if status is not None:
        fields["status"] = status
    if stats is not None:
        fields["stats_json"] = json.dumps(stats)
    if error_text is not None:
        fields["error_text"] = error_text
    if finished:
        fields["finished_at"] = now_iso()
    if not fields:
        return
    cols = ", ".join(f"{k} = ?" for k in fields)
    with get_conn(db_path) as conn:
        conn.execute(f"UPDATE runs SET {cols} WHERE id = ?", (*fields.values(), run_id))


def log_run_event(run_id: int, stage: str, message: str, outcome: str = "info", source: str = "", job_id: int | None = None, job_label: str = "", db_path: Path = DB_PATH) -> dict:
    ts = now_iso()
    with get_conn(db_path) as conn:
        cur = conn.execute(
            """INSERT INTO run_events (run_id, timestamp, stage, source, job_id, job_label, message, outcome)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (run_id, ts, stage, source, job_id, job_label, message, outcome),
        )
        eid = int(cur.lastrowid)
    return {
        "id": eid,
        "run_id": run_id,
        "timestamp": ts,
        "stage": stage,
        "source": source,
        "job_id": job_id,
        "job_label": job_label,
        "message": message,
        "outcome": outcome,
    }


def record_source_run(run_id: int | None, source: str, status: str, discovered: int, new_count: int, error_text: str = "", db_path: Path = DB_PATH) -> None:
    with get_conn(db_path) as conn:
        conn.execute(
            """INSERT INTO source_runs (run_id, source, status, discovered_count, new_count, error_text, checked_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (run_id, source, status, discovered, new_count, error_text, now_iso()),
        )


if __name__ == "__main__":
    init_db()
    res = backfill_metadata()
    print("Migrated & backfilled:", json.dumps(res), "counts:", summary_counts())
