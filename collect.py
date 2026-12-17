"""Multi-source job collector + poster OCR + Cloudflare email decode + word-boundary pre-scorer."""
import argparse
import html as html_lib
import json
import re
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from rekiya import fetch_rekiya

from db import (
    get_conn,
    extract_domain,
    extract_external_id,
    get_settings,
    infer_channel,
    init_db,
    record_source_run,
    summary_counts,
    upsert_job,
)

ROOT = Path(__file__).parent
PROFILE_PATH = ROOT / "profile.json"
TMP_DIR = ROOT / "tmp"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}
EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
IGNORE_EMAIL_DOMAINS = {
    "itpro.lk",
    "topjobs.lk",
    "xpress.jobs",
    "example.com",
    "sentry.io",
    "wixpress.com",
    "w3.org",
    "schema.org",
}

_OCR_ENGINE = None


def _get_ocr():
    global _OCR_ENGINE
    if _OCR_ENGINE is None:
        try:
            from rapidocr_onnxruntime import RapidOCR

            _OCR_ENGINE = RapidOCR()
        except Exception:
            _OCR_ENGINE = False
    return _OCR_ENGINE if _OCR_ENGINE is not False else None


def ocr_image_bytes(img_bytes: bytes) -> str:
    engine = _get_ocr()
    if not engine or not img_bytes:
        return ""
    try:
        result, _ = engine(img_bytes)
        if not result:
            return ""
        return "\n".join(line[1] for line in result if len(line) >= 2 and line[1])
    except Exception:
        return ""


def decode_cfemail(hex_str: str) -> str:
    try:
        r = int(hex_str[:2], 16)
        return "".join(chr(int(hex_str[i : i + 2], 16) ^ r) for i in range(2, len(hex_str), 2))
    except Exception:
        return ""


def decode_cfemails_in_soup(soup: BeautifulSoup) -> list[str]:
    decoded = []
    for el in soup.select("[data-cfemail]"):
        addr = decode_cfemail(el.get("data-cfemail", ""))
        if addr:
            el.replace_with(addr)
            decoded.append(addr.lower())
    for a in soup.select('a[href^="mailto:"]'):
        raw = a.get("href", "")[7:].split("?")[0].strip().lower()
        if raw and "@" in raw:
            decoded.append(raw)
    return decoded


def load_profile() -> dict:
    from cv_parser import empty_profile
    if not PROFILE_PATH.exists():
        return empty_profile()
    try:
        data = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "candidate" in data:
            return data
    except Exception:
        pass
    return empty_profile()


def extract_apply_emails(text: str) -> list[str]:
    found = []
    for email in EMAIL_RE.findall(text or ""):
        low = email.lower().strip(".,;:")
        domain = low.split("@", 1)[-1]
        if domain in IGNORE_EMAIL_DOMAINS or low.endswith((".png", ".jpg", ".jpeg", ".svg", ".webp", ".gif")):
            continue
        if low not in found:
            found.append(low)
    return found


def extract_subject_hint(text: str) -> str:
    if not text:
        return ""
    patterns = [
        r'subject\s*(?:line)?\s*(?:as|:)\s*["“\']([^"”\'\n]{4,80})["”\']',
        r'mention\s+["“\']([^"”\'\n]{4,80})["”\']\s+(?:in|as)\s+the\s+subject',
    ]
    for pat in patterns:
        m = re.search(pat, text, re.I)
        if m:
            return m.group(1).strip()
    return ""


def _kw_match(kw: str, text: str) -> bool:
    clean = kw.strip().lower()
    if not clean:
        return False
    # Use word boundaries so 'go' doesn't match 'ago' and 'rag' doesn't match 'leverage'
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(clean)}(?![a-z0-9])", text))


def _allowed_location_tokens(prefs: dict) -> list[str]:
    locs = [str(x).strip().lower() for x in (prefs.get("target_locations") or []) if str(x).strip()]
    base = ["worldwide", "global", "anywhere", "remote global"]
    return list(dict.fromkeys(locs + base))


def classify_and_score(title: str, description: str, location: str, prefs: dict, title_only: bool = False) -> tuple[float, str, str, str]:
    """
    Universal deterministic first-pass filter driven 100% by the candidate's profile.json preferences.
    Returns (score_0_to_10, track, status, reject_reason).
    """
    from cv_parser import SENIORITY_CONFIG, TRACK_CATALOG

    t = (title or "").lower()
    body = (description or "").lower()
    loc = (location or "").lower()
    combined = f"{t}\n{body}"
    allowed_locs = _allowed_location_tokens(prefs)

    exceptions = [ex.lower() for ex in prefs.get("allow_title_exceptions", [])]
    is_exception = any(ex in t for ex in exceptions)

    # 1. Hard title rejects (generated dynamically for the candidate's seniority & domain)
    if not is_exception:
        for kw in prefs.get("hard_reject_title_keywords", []):
            if _kw_match(kw, t):
                return 1.0, "reject", "rejected", f"Title mismatch: '{kw.strip()}'"
        if "unpaid" in t:
            return 1.0, "reject", "rejected", "Title mismatch: 'unpaid'"

    # 2. Hard body/location rejects
    body_patterns = list(prefs.get("hard_reject_body_patterns", [])) + ["unpaid internship", "unpaid position", "no stipend"]
    for pat in body_patterns:
        pl = pat.lower()
        if pl in combined or pl in loc:
            if pl in ("us only", "united states only", "uk only", "eu only") and any(g in loc for g in allowed_locs):
                continue
            return 2.0, "reject", "rejected", f"Requirement/location mismatch: '{pat}'"

    # 3. Positive keyword scoring from candidate's extracted skills & target tracks
    score = 4.0
    hits = []
    hv_kws = list(prefs.get("high_value_keywords", []))
    target_tracks = list(prefs.get("target_tracks", []))
    track_lookup = {tr["id"]: tr for tr in TRACK_CATALOG}
    extra_track_kws: list[str] = []
    for tid in target_tracks:
        if tid in track_lookup:
            extra_track_kws.extend(track_lookup[tid]["keywords"])

    all_kws = list(dict.fromkeys(hv_kws + extra_track_kws))
    for kw in all_kws:
        if _kw_match(kw, t):
            score += 1.45
            hits.append(kw.strip())
        elif not title_only and _kw_match(kw, body):
            score += 0.5
            hits.append(kw.strip())

    if any(k in combined or k in loc for k in allowed_locs):
        score += 0.6

    seniority = (prefs.get("seniority") or "junior").lower()
    boost_titles = SENIORITY_CONFIG.get(seniority, SENIORITY_CONFIG["junior"])["boost_titles"]
    if any(_kw_match(k, t) for k in boost_titles):
        score += 0.9

    score = round(min(score, 10.0), 2)

    # Dynamic track assignment from candidate's tracks + TRACK_CATALOG
    best_track = target_tracks[0] if target_tracks else "fullstack_swe"
    best_hits = 0
    candidate_tracks = [track_lookup[tid] for tid in target_tracks if tid in track_lookup] or TRACK_CATALOG
    for tr in candidate_tracks:
        thits = sum(1 for trig in tr["triggers"] + tr["keywords"] if _kw_match(trig, combined))
        if thits > best_hits:
            best_hits = thits
            best_track = tr["id"]

    min_threshold = 4.8 if title_only else 5.4
    if score < min_threshold:
        return score, "reject", "rejected", f"Low relevance score ({score}); hits={hits[:4]}"
    return score, best_track, "new", ""


def _is_safe_external_redirect(url: str) -> bool:
    try:
        u = urlparse(url)
        if u.scheme.lower() not in ("http", "https"):
            return False
        host = (u.hostname or "").lower()
        if not host or host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.startswith(("127.", "10.", "192.168.")):
            return False
        return True
    except Exception:
        return False


def _resolve_itpro_external(ext_url: str, job_num_id: str) -> str:
    """Resolve ITPro /apply-external/{id} safely without following arbitrary redirects."""
    if not ext_url or f"/apply-external/{job_num_id}" not in ext_url:
        return ext_url
    try:
        r = requests.get(ext_url, headers=HEADERS, timeout=8, allow_redirects=False)
        loc = (r.headers.get("Location") or "").strip()
        if loc and _is_safe_external_redirect(loc):
            return loc
    except Exception:
        pass
    return ext_url


def _parse_json_lenient(resp: requests.Response):
    """ITPro's official /api/v1/jobs returns JSON with text/html Content-Type; parse text cleanly."""
    return json.loads(resp.text)


def fetch_itpro(prefs: dict, max_details: int = 25, log_cb: Callable | None = None) -> tuple[list[dict], str]:
    """Use ITPro.lk official Developer API (/api/v1/jobs & /api/v1/search), fetching HTML only for shortlisted route verification."""
    raw_items: dict[str, dict] = {}
    err = ""

    # 1. Official recent jobs feed (limit=100)
    try:
        r = requests.get("https://itpro.lk/api/v1/jobs?limit=100", headers=HEADERS, timeout=15)
        if r.status_code == 200:
            arr = _parse_json_lenient(r)
            if isinstance(arr, list):
                for item in arr:
                    jid = str(item.get("id") or "").strip()
                    if jid:
                        raw_items[jid] = item
    except Exception as e:
        err = f"jobs API: {e}"

    # 2. Targeted official search queries for AI / ML / Intern / Software roles
    for q in ("ai engineer", "machine learning", "software engineer intern", "fullstack intern"):
        try:
            r = requests.get(
                f"https://itpro.lk/api/v1/search?q={requests.utils.quote(q)}&page=1&order_by=date",
                headers=HEADERS,
                timeout=12,
            )
            if r.status_code == 200:
                payload = _parse_json_lenient(r)
                for item in (payload.get("jobs") or []) if isinstance(payload, dict) else []:
                    jid = str(item.get("id") or "").strip()
                    if jid and jid not in raw_items:
                        raw_items[jid] = item
        except Exception:
            pass

    jobs = []
    detail_fetches = 0
    for jid, item in raw_items.items():
        title = (item.get("title") or "").strip()
        if not title:
            continue
        company = (item.get("company") or "").strip()
        website = (item.get("website") or "").strip()
        created_on = (item.get("created_on") or "")[:10]
        raw_desc_html = item.get("description") or ""
        desc_soup = BeautifulSoup(raw_desc_html, "html.parser")
        desc = re.sub(r"\n{3,}", "\n\n", desc_soup.get_text("\n", strip=True))[:5500]

        canonical_url = f"https://itpro.lk/job/{jid}/"
        ext_id = f"itpro:{jid}"
        score, track, status, reason = classify_and_score(title, desc, "Sri Lanka", prefs, title_only=False)

        # Check explicit emails inside the API's own plaintext vacancy description first
        api_emails = extract_apply_emails(desc)
        subj_hint = extract_subject_hint(desc)
        apply_type = "portal"
        apply_target = canonical_url

        if api_emails:
            apply_type, apply_target = "email", api_emails[0]
        elif status != "rejected" and detail_fetches < max_details:
            # Fetch individual ITPro HTML page ONLY for shortlisted candidates needing application-route verification
            detail_fetches += 1
            try:
                d = requests.get(canonical_url, headers=HEADERS, timeout=12)
                if d.url and "itpro.lk/job/" in d.url:
                    canonical_url = d.url
                ds = BeautifulSoup(d.text, "html.parser")
                # Restrict cfemail decoding & mailto extraction strictly to #job-description section!
                jd_sec = ds.select_one("section#job-description") or ds.select_one("#job-description")
                sec_emails = []
                if jd_sec:
                    sec_emails = decode_cfemails_in_soup(jd_sec)
                    sec_text = jd_sec.get_text("\n", strip=True)
                    sec_emails = list(dict.fromkeys(sec_emails + extract_apply_emails(sec_text)))
                    sec_emails = [e for e in sec_emails if extract_domain(e) not in IGNORE_EMAIL_DOMAINS]
                    if not subj_hint:
                        subj_hint = extract_subject_hint(sec_text)

                apply_btn = ds.select_one("button.apply-btn[data-external-url]")
                ext_url = (apply_btn.get("data-external-url") or "").strip() if apply_btn else ""
                if ext_url:
                    resolved = _resolve_itpro_external(ext_url, jid)
                    if resolved:
                        apply_target = resolved
                if sec_emails:
                    apply_type, apply_target = "email", sec_emails[0]
            except Exception as e:
                if log_cb:
                    log_cb("collect", f"ITPro route check error on #{jid}: {e}", "warning", "itpro.lk")

        jobs.append(
            {
                "url": canonical_url,
                "external_id": ext_id,
                "source": "itpro.lk",
                "company": company,
                "employer_domain": extract_domain(website) if website else "",
                "title": title,
                "location": "Sri Lanka / Remote",
                "posted_at": created_on,
                "description": desc,
                "apply_type": apply_type,
                "apply_target": apply_target,
                "application_url": apply_target if apply_target.startswith("http") else canonical_url,
                "apply_subject_hint": subj_hint,
                "pre_score": score,
                "track": track,
                "status": status,
                "reject_reason": reason,
            }
        )
    return jobs, err


def fetch_topjobs(prefs: dict, max_details: int = 25, log_cb: Callable | None = None) -> tuple[list[dict], str]:
    areas = [
        "https://www.topjobs.lk/applicant/vacancybyfunctionalarea.jsp?FA=SDQ&jst=OPEN",
        "https://www.topjobs.lk/applicant/vacancybyfunctionalarea.jsp?FA=HNS&jst=OPEN",
    ]
    jobs = []
    detail_fetches = 0
    seen_jcs = set()
    err = ""

    for area_url in areas:
        try:
            r = requests.get(area_url, headers=HEADERS, timeout=15)
            soup = BeautifulSoup(r.text, "html.parser")
            for row in soup.select('tr[id^="tr"]'):
                oc = row.get("onclick", "")
                m = re.search(r"createAlert\('([^']+)','([^']+)','([^']+)','([^']+)'", oc)
                if not m:
                    continue
                rid, ac, jc, ec = m.groups()
                ext_id = f"jc:{jc}"
                if ext_id in seen_jcs:
                    continue
                seen_jcs.add(ext_id)

                # Canonical URL without volatile rid= drift while staying directly clickable!
                detail_url = (
                    f"https://www.topjobs.lk/employer/JobAdvertismentServlet"
                    f"?rid={rid}&ac={ac}&jc={jc}&ec={ec}&pg=applicant/vacancybyfunctionalarea.jsp"
                )
                h2 = row.find("h2")
                h1 = row.find("h1")
                title = h2.get_text(" ", strip=True) if h2 else ""
                company = h1.get_text(" ", strip=True) if h1 else ""
                if not title:
                    continue
                tds = [td.get_text(" ", strip=True) for td in row.select("td")]
                posted = tds[4] if len(tds) > 4 else ""

                s0, tr0, st0, rr0 = classify_and_score(title, "", "Sri Lanka", prefs, title_only=True)
                if st0 == "rejected":
                    jobs.append(
                        {
                            "url": detail_url,
                            "external_id": ext_id,
                            "source": "topjobs.lk",
                            "company": company,
                            "title": title,
                            "location": "Sri Lanka",
                            "posted_at": posted,
                            "apply_type": "portal",
                            "apply_target": detail_url,
                            "pre_score": s0,
                            "track": tr0,
                            "status": "rejected",
                            "reject_reason": rr0,
                        }
                    )
                    continue

                desc = ""
                img_url = ""
                ocr_text = ""
                subj_hint = ""
                apply_type, apply_target = "portal", detail_url

                if detail_fetches < max_details:
                    detail_fetches += 1
                    try:
                        d = requests.get(detail_url, headers=HEADERS, timeout=12)
                        ds = BeautifulSoup(d.text, "html.parser")
                        # Check embedded company email input field on TopJobs form (often pre-populated!)
                        hidden_email_el = ds.select_one("#txtAVECompanyEmail")
                        form_email = (hidden_email_el.get("value") or "").strip().lower() if hidden_email_el else ""
                        # Clean body text inside #remark (not TopJobs modal chrome!)
                        remark = ds.select_one("#remark")
                        remark_text = remark.get_text("\n", strip=True) if remark else ""

                        # Find main advert poster image (exclude *_small.* logos and UI icons)
                        for img in ds.select("img"):
                            src = (img.get("src") or "").strip()
                            low_s = src.lower()
                            if not src or "_small" in low_s or "flag" in low_s or "icon" in low_s or "banner/" in low_s:
                                continue
                            if "/logo/" in low_s and any(low_s.endswith(ext) for ext in (".png", ".jpg", ".jpeg")):
                                img_url = urljoin(detail_url, src)
                                break

                        if img_url:
                            try:
                                ir = requests.get(img_url, headers=HEADERS, timeout=12)
                                if ir.status_code == 200 and len(ir.content) > 5000:
                                    ocr_text = ocr_image_bytes(ir.content)
                            except Exception:
                                pass

                        desc = "\n".join(x for x in (remark_text, ocr_text) if x).strip()[:5500]
                        emails = extract_apply_emails(f"{form_email}\n{desc}")
                        subj_hint = extract_subject_hint(desc)

                        # Check external apply URL (e.g. Oracle Cloud / Greenhouse)
                        ext_links = [
                            a.get("href", "")
                            for a in ds.select('a[href^="http"]')
                            if not any(x in (a.get("href") or "").lower() for x in ("topjobs.lk", "facebook", "twitter", "linkedin.com/cws", "whatsapp", "t.me", "google", "bootstrapcdn", "cloudflare"))
                        ]
                        if emails:
                            apply_type, apply_target = "email", emails[0]
                        elif ext_links:
                            apply_type, apply_target = "portal", ext_links[0]
                    except Exception as e:
                        err = str(e)

                score, track, status, reason = classify_and_score(title, desc, "Sri Lanka", prefs)
                if img_url and not ocr_text and status == "rejected" and "Low relevance" in reason and s0 >= 4.8:
                    status, reason, score, track = "new", "", s0, tr0

                jobs.append(
                    {
                        "url": detail_url,
                        "external_id": ext_id,
                        "source": "topjobs.lk",
                        "company": company,
                        "title": title,
                        "location": "Sri Lanka",
                        "posted_at": posted,
                        "description": desc,
                        "image_url": img_url,
                        "ocr_text": ocr_text,
                        "apply_type": apply_type,
                        "apply_target": apply_target,
                        "apply_subject_hint": subj_hint,
                        "pre_score": score,
                        "track": track,
                        "status": status,
                        "reject_reason": reason,
                    }
                )
        except Exception as e:
            err = str(e)
            if log_cb:
                log_cb("collect", f"TopJobs error: {e}", "warning", "topjobs.lk")
    return jobs, err


def fetch_xpressjobs(prefs: dict, max_candidates: int = 25) -> tuple[list[dict], str]:
    jobs = []
    try:
        r = requests.get("https://xpress.jobs/sitemap.xml", headers=HEADERS, timeout=15)
        locs = re.findall(r"<loc>(https://xpress\.jobs/jobs/view/[^<]+)</loc>", r.text)
        sample = list(dict.fromkeys(locs[-350:] + locs[:100]))
        kept = 0
        for url in sample:
            slug = url.rsplit("/", 1)[-1].replace("-", " ")
            s0, tr0, st0, rr0 = classify_and_score(slug, "", "Sri Lanka", prefs, title_only=True)
            if st0 == "rejected":
                continue
            kept += 1
            jobs.append(
                {
                    "url": url,
                    "source": "xpress.jobs",
                    "company": "",
                    "title": slug.title(),
                    "location": "Sri Lanka",
                    "description": "SPA listing on xpress.jobs.",
                    "apply_type": "portal",
                    "apply_target": url,
                    "pre_score": s0,
                    "track": tr0,
                    "status": "new",
                    "reject_reason": "",
                }
            )
            if kept >= max_candidates:
                break
        return jobs, ""
    except Exception as e:
        return jobs, str(e)


def _is_region_blocked(loc: str, prefs: dict | None = None) -> bool:
    """Block location-restricted remote jobs ONLY when they conflict with the candidate's own target locations."""
    low = (loc or "").lower()
    if not low:
        return False
    allowed = _allowed_location_tokens(prefs or {})
    if any(a in low for a in allowed if len(a) >= 2):
        return False

    region_buckets = (
        ("united states", "usa", "us only", "new york", "san francisco", "amer"),
        ("united kingdom", "uk only", "london"),
        ("europe", "emea", "germany", "france", "sweden", "dublin", "warsaw", "netherlands"),
        ("canada",),
        ("latam", "mexico", "colombia", "brazil"),
        ("japan",),
        ("australia",),
    )
    for bucket in region_buckets:
        if any(b in low for b in bucket):
            # If the candidate's target locations match anything in this region bucket, allow it!
            if any(b in " ".join(allowed) for b in bucket):
                return False
            return True
    return False


def fetch_ashby(prefs: dict) -> tuple[list[dict], str]:
    jobs = []
    err = ""
    boards = ["ElevenLabs", "PostHog", "supabase", "mimica", "linear", "resend", "modal", "vapi"]
    for co in boards:
        try:
            r = requests.get(f"https://api.ashbyhq.com/posting-api/job-board/{co}", headers=HEADERS, timeout=10)
            if r.status_code != 200:
                continue
            for j in r.json().get("jobs", []):
                title = j.get("title", "")
                loc = j.get("location") or ""
                if not j.get("isRemote") and "remote" not in loc.lower():
                    continue
                if _is_region_blocked(loc, prefs):
                    continue
                desc = re.sub(r"<[^>]+>", " ", j.get("descriptionHtml") or "")
                desc = re.sub(r"\s+", " ", html_lib.unescape(desc))[:5000]
                emails = extract_apply_emails(desc)
                apply_url = j.get("applyUrl") or j.get("jobUrl")
                apply_type, apply_target = ("email", emails[0]) if emails else ("portal", apply_url)
                score, track, status, reason = classify_and_score(title, desc, loc, prefs)
                jobs.append(
                    {
                        "url": j.get("jobUrl") or apply_url,
                        "source": f"ashby:{co.lower()}",
                        "company": co,
                        "title": title,
                        "location": loc or "Remote Global",
                        "posted_at": (j.get("publishedAt") or "")[:10],
                        "description": desc,
                        "apply_type": apply_type,
                        "apply_target": apply_target,
                        "pre_score": score,
                        "track": track,
                        "status": status,
                        "reject_reason": reason,
                    }
                )
        except Exception as e:
            err = str(e)
    return jobs, err


def fetch_greenhouse(prefs: dict) -> tuple[list[dict], str]:
    jobs = []
    err = ""
    boards = ["gitlab", "automattic", "zapier", "canonical", "remotecom", "huggingface"]
    for token in boards:
        try:
            r = requests.get(f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs?content=true", headers=HEADERS, timeout=10)
            if r.status_code != 200:
                continue
            for j in r.json().get("jobs", [])[:60]:
                title = j.get("title") or ""
                loc = (j.get("location") or {}).get("name") or ""
                if "remote" not in loc.lower() and "worldwide" not in loc.lower() and "global" not in loc.lower():
                    continue
                if _is_region_blocked(loc, prefs):
                    continue
                s0, _, st0, _ = classify_and_score(title, "", loc, prefs, title_only=True)
                if st0 == "rejected":
                    continue
                raw_html = html_lib.unescape(j.get("content") or "")
                desc = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw_html))[:5000]
                emails = extract_apply_emails(desc)
                url = j.get("absolute_url") or ""
                apply_type, apply_target = ("email", emails[0]) if emails else ("portal", url)
                score, track, status, reason = classify_and_score(title, desc, loc, prefs)
                jobs.append(
                    {
                        "url": url,
                        "external_id": f"gh:{token}:{j.get('id')}",
                        "source": f"greenhouse:{token}",
                        "company": token.title(),
                        "title": title,
                        "location": loc or "Remote Global",
                        "posted_at": (j.get("updated_at") or "")[:10],
                        "description": desc,
                        "apply_type": apply_type,
                        "apply_target": apply_target,
                        "pre_score": score,
                        "track": track,
                        "status": status,
                        "reject_reason": reason,
                    }
                )
        except Exception as e:
            err = str(e)
    return jobs, err


def fetch_lever(prefs: dict) -> tuple[list[dict], str]:
    jobs = []
    err = ""
    orgs = ["mistral", "cohere", "elevenlabs", "langchain"]
    for org in orgs:
        try:
            r = requests.get(f"https://api.lever.co/v0/postings/{org}?mode=json", headers=HEADERS, timeout=10)
            if r.status_code != 200:
                continue
            for j in r.json():
                title = j.get("text") or ""
                loc = (j.get("categories") or {}).get("location") or ""
                wtype = (j.get("workplaceType") or "").lower()
                if wtype != "remote" and "remote" not in loc.lower():
                    continue
                if _is_region_blocked(loc, prefs):
                    continue
                desc = re.sub(r"\s+", " ", (j.get("descriptionPlain") or ""))[:5000]
                emails = extract_apply_emails(desc)
                url = j.get("hostedUrl") or j.get("applyUrl") or ""
                apply_type, apply_target = ("email", emails[0]) if emails else ("portal", j.get("applyUrl") or url)
                score, track, status, reason = classify_and_score(title, desc, loc, prefs)
                jobs.append(
                    {
                        "url": url,
                        "external_id": f"lever:{org}:{j.get('id')}",
                        "source": f"lever:{org}",
                        "company": org.title(),
                        "title": title,
                        "location": loc or "Remote",
                        "description": desc,
                        "apply_type": apply_type,
                        "apply_target": apply_target,
                        "pre_score": score,
                        "track": track,
                        "status": status,
                        "reject_reason": reason,
                    }
                )
        except Exception as e:
            err = str(e)
    return jobs, err


def fetch_himalayas(prefs: dict) -> tuple[list[dict], str]:
    jobs = []
    try:
        r = requests.get("https://himalayas.app/jobs/api?limit=50&offset=0", headers=HEADERS, timeout=12)
        if r.status_code != 200:
            return jobs, f"HTTP {r.status_code}"
        for j in r.json().get("jobs", []):
            title = j.get("title") or ""
            restrictions = j.get("locationRestrictions") or []
            loc = ", ".join(restrictions) if restrictions else "Remote Worldwide"
            if restrictions and _is_region_blocked(loc, prefs):
                continue
            desc = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", j.get("description") or ""))[:4500]
            emails = extract_apply_emails(desc)
            url = j.get("guid") or j.get("applicationLink") or ""
            apply_type, apply_target = ("email", emails[0]) if emails else ("portal", j.get("applicationLink") or url)
            score, track, status, reason = classify_and_score(title, desc, loc, prefs)
            jobs.append(
                {
                    "url": url,
                    "source": "himalayas",
                    "company": j.get("companyName") or "",
                    "title": title,
                    "location": loc,
                    "description": desc,
                    "apply_type": apply_type,
                    "apply_target": apply_target,
                    "pre_score": score,
                    "track": track,
                    "status": status,
                    "reject_reason": reason,
                }
            )
        return jobs, ""
    except Exception as e:
        return jobs, str(e)


def fetch_remotive(prefs: dict) -> tuple[list[dict], str]:
    jobs = []
    try:
        r = requests.get("https://remotive.com/api/remote-jobs?category=software-dev&limit=80", headers=HEADERS, timeout=12)
        for j in r.json().get("jobs", []):
            loc = j.get("candidate_required_location") or ""
            if loc and _is_region_blocked(loc, prefs):
                continue
            title = j.get("title", "")
            desc = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", j.get("description") or ""))[:4500]
            emails = extract_apply_emails(desc)
            url = j.get("url") or ""
            apply_type, apply_target = ("email", emails[0]) if emails else ("portal", url)
            score, track, status, reason = classify_and_score(title, desc, loc, prefs)
            jobs.append(
                {
                    "url": url,
                    "source": "remotive",
                    "company": j.get("company_name") or "",
                    "title": title,
                    "location": loc,
                    "posted_at": (j.get("publication_date") or "")[:10],
                    "description": desc,
                    "apply_type": apply_type,
                    "apply_target": apply_target,
                    "pre_score": score,
                    "track": track,
                    "status": status,
                    "reject_reason": reason,
                }
            )
        return jobs, ""
    except Exception as e:
        return jobs, str(e)


def fetch_hn_hiring(prefs: dict) -> tuple[list[dict], str]:
    """Fetch latest Hacker News 'Who is Hiring' monthly thread comments containing direct founder/CTO emails!"""
    jobs = []
    try:
        sr = requests.get(
            "https://hn.algolia.com/api/v1/search_by_date?query=%22Ask+HN:+Who+is+hiring%22&tags=story,author_whoishiring&hitsPerPage=1",
            headers=HEADERS,
            timeout=12,
        )
        hits = sr.json().get("hits", [])
        if not hits:
            return jobs, ""
        story_id = hits[0]["objectID"]
        cr = requests.get(
            f"https://hn.algolia.com/api/v1/search_by_date?tags=comment,story_{story_id}&hitsPerPage=120",
            headers=HEADERS,
            timeout=15,
        )
        for c in cr.json().get("hits", []):
            if str(c.get("parent_id")) != str(story_id):
                continue
            raw = html_lib.unescape(c.get("comment_text") or "")
            text = re.sub(r"<[^>]+>", "\n", raw)
            text = re.sub(r"\n{2,}", "\n", text).strip()
            low_text = text.lower()
            if "remote" not in low_text:
                continue
            if any(bad in low_text[:250] for bad in ("applications closed", "position filled", "no longer hiring", "role filled", "seeking work", "for hire", "looking for work")):
                continue
            emails = extract_apply_emails(text)
            if not emails:
                continue  # Prioritize direct-email CAPTCHA-free HN posts!
            first_line = text.split("\n", 1)[0][:140]
            parts = [p.strip() for p in first_line.split("|")]
            company = parts[0][:60] if parts else "HN Startup"
            title = parts[1][:100] if len(parts) > 1 else "Software / AI Engineer (Remote)"
            loc = " | ".join(parts[2:4]) if len(parts) > 2 else "Remote"
            if _is_region_blocked(loc, prefs):
                continue
            url = f"https://news.ycombinator.com/item?id={c['objectID']}"
            score, track, status, reason = classify_and_score(title, text[:4500], loc, prefs)
            jobs.append(
                {
                    "url": url,
                    "external_id": f"hn:{c['objectID']}",
                    "source": "hn_hiring",
                    "company": company,
                    "title": title,
                    "location": loc,
                    "posted_at": (c.get("created_at") or "")[:10],
                    "description": text[:4500],
                    "apply_type": "email",
                    "apply_target": emails[0],
                    "pre_score": score,
                    "track": track,
                    "status": status,
                    "reject_reason": reason,
                }
            )
        return jobs, ""
    except Exception as e:
        return jobs, str(e)


# XpressJobs & Rooster restrict automated crawling in their Terms of Service;
# they are strictly manual-import sources (POST /api/jobs/import) rather than scheduled crawlers.
SOURCE_FETCHERS = {
    "rekiya": lambda prefs, max_d, cb: fetch_rekiya(prefs, classify_and_score),
    "itpro.lk": lambda prefs, max_d, cb: fetch_itpro(prefs, max_details=max_d, log_cb=cb),
    "topjobs.lk": lambda prefs, max_d, cb: fetch_topjobs(prefs, max_details=max_d, log_cb=cb),
    "ashby": lambda prefs, max_d, cb: fetch_ashby(prefs),
    "greenhouse": lambda prefs, max_d, cb: fetch_greenhouse(prefs),
    "lever": lambda prefs, max_d, cb: fetch_lever(prefs),
    "himalayas": lambda prefs, max_d, cb: fetch_himalayas(prefs),
    "remotive": lambda prefs, max_d, cb: fetch_remotive(prefs),
    "hn_hiring": lambda prefs, max_d, cb: fetch_hn_hiring(prefs),
}


def import_manual_job(url: str, title: str = "", company: str = "", location: str = "", notes: str = "") -> tuple[bool, int]:
    """Import a user-provided vacancy URL (e.g. rooster.jobs, xpress.jobs, itpro.lk) cleanly without crawling."""
    init_db()
    clean_url = (url or "").strip()
    u = urlparse(clean_url)
    host = (u.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]

    source = "manual"
    ext_id = None
    if "rooster.jobs" in host:
        source = "rooster.jobs"
        m = re.search(r"/jobs?/(\d+)", u.path)
        if m:
            ext_id = f"rooster:{m.group(1)}"
    elif "xpress.jobs" in host:
        source = "xpress.jobs"
        m = re.search(r"/jobs/(?:view|apply)/(\d+)", u.path)
        if m:
            ext_id = f"xpress:{m.group(1)}"
    elif "itpro.lk" in host:
        source = "itpro.lk"
        m = re.search(r"/job/(\d+)", u.path)
        if m:
            ext_id = f"itpro:{m.group(1)}"
    elif "ashbyhq.com" in host:
        parts = [p for p in u.path.split("/") if p]
        source = f"ashby:{parts[0].lower()}" if parts else "ashby"
        ext_id = f"ashby:{parts[-1]}" if parts else None

    final_title = title.strip() or f"Imported Role ({host})"
    final_company = company.strip()
    profile = load_profile()
    default_loc = (profile.get("candidate") or {}).get("location") or "Remote"
    final_loc = location.strip() or default_loc
    default_track = ((profile.get("preferences") or {}).get("target_tracks") or ["fullstack_swe"])[0]

    # If user imported an ITPro URL with no title, hydrate via ITPro's official API
    if source == "itpro.lk" and ext_id and (not title.strip() or not company.strip()):
        jid = ext_id.split(":", 1)[1]
        try:
            r = requests.get(f"https://itpro.lk/api/v1/jobs/{jid}", headers=HEADERS, timeout=10)
            if r.status_code == 200:
                it = _parse_json_lenient(r)
                if isinstance(it, dict):
                    final_title = title.strip() or (it.get("title") or final_title)
                    final_company = company.strip() or (it.get("company") or "")
        except Exception:
            pass

    job = {
        "url": clean_url,
        "external_id": ext_id,
        "source": source,
        "company": final_company,
        "title": final_title,
        "location": final_loc,
        "description": notes.strip() or f"User-imported vacancy from {host}.",
        "apply_type": "portal",
        "apply_target": clean_url,
        "application_url": clean_url,
        "pre_score": 8.0,
        "track": default_track,
        "status": "needs_review",
        "reject_reason": "",
    }
    is_new, job_id = upsert_job(job)
    return is_new, job_id


def run_collection(
    max_details: int = 25,
    include_gmail_alerts: bool = False,
    only_source: str | None = None,
    run_id: int | None = None,
    log_cb: Callable | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict:
    init_db()
    profile = load_profile()
    prefs = profile["preferences"]
    settings = get_settings()
    enabled = settings.get("enabled_sources") or list(SOURCE_FETCHERS.keys())

    if only_source:
        src_key = only_source.split(":")[0]
        sources_to_run = [src_key] if src_key in SOURCE_FETCHERS else []
    else:
        sources_to_run = [s for s in enabled if s in SOURCE_FETCHERS]

    new_kept = []
    new_rejected = 0
    seen_before = 0
    fetched_total = 0

    for src_name in sources_to_run:
        if cancel_check and cancel_check():
            break
        if log_cb:
            log_cb("collect", f"Scanning {src_name}...", "info", src_name)
        fetched, err = SOURCE_FETCHERS[src_name](prefs, max_details, log_cb)
        fetched_total += len(fetched)
        src_new = 0
        if src_name == "rekiya":
            # A board's listing URL often differs from its employer application URL.
            # Keep the original source and any application history untouched.
            conn = get_conn()
            try:
                known = {url.rstrip("/") for row in conn.execute(
                    "SELECT url,application_url,apply_target FROM jobs") for url in row
                    if url and url.startswith("https://")}
            finally:
                conn.close()
        for job in fetched:
            if not job.get("url"):
                continue
            if src_name == "rekiya" and job["url"].rstrip("/") in known:
                seen_before += 1
                continue
            is_new, jid = upsert_job(job)
            if not is_new:
                seen_before += 1
                continue
            src_new += 1
            if job["status"] == "rejected":
                new_rejected += 1
            else:
                job["id"] = jid
                new_kept.append(job)
        status = "failed" if (err and not fetched) else ("warning" if err else "healthy")
        record_source_run(run_id, src_name, status, len(fetched), src_new, err)
        if log_cb:
            log_cb("collect", f"{src_name}: {len(fetched)} found, {src_new} new" + (f" (warn: {err})" if err else ""), "success" if not err else "warning", src_name)

    if include_gmail_alerts and not only_source:
        try:
            from gmail_client import fetch_job_alert_links

            for job in fetch_job_alert_links(prefs, classify_and_score):
                is_new, jid = upsert_job(job)
                if is_new:
                    job["id"] = jid
                    new_kept.append(job)
        except Exception:
            pass

    new_kept.sort(key=lambda x: x["pre_score"], reverse=True)
    return {
        "fetched_total": fetched_total,
        "new_shortlist_candidates": len(new_kept),
        "new_auto_rejected": new_rejected,
        "already_seen": seen_before,
        "db_totals": summary_counts(),
        "top_new_candidates": [
            {
                "id": j["id"],
                "score": j["pre_score"],
                "track": j["track"],
                "source": j["source"],
                "company": j["company"],
                "title": j["title"],
                "apply_type": j["apply_type"],
                "apply_target": j["apply_target"],
                "image_url": j.get("image_url", ""),
                "url": j["url"],
            }
            for j in new_kept[:25]
        ],
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--max-details", type=int, default=25)
    ap.add_argument("--source", default=None)
    ap.add_argument("--no-gmail", action="store_true")
    args = ap.parse_args()
    report = run_collection(max_details=args.max_details, include_gmail_alerts=not args.no_gmail, only_source=args.source)
    print(json.dumps(report, indent=2, ensure_ascii=False))
