"""Sri Lankan employer listings from the public finder linked by Jobs and Interns."""
from datetime import datetime, timedelta, timezone
import ipaddress
import re
from urllib.parse import urlsplit

import requests

BASE = "https://vacancyfinder.github.io/data/"
TOPIC = re.compile(
    r"\b(?:software|developer|full[ -]?stack|back[ -]?end|front[ -]?end|machine learning|"
    r"data (?:analytics|science|engineer\w*|analyst)|artificial intelligence|AI|LLM|"
    r"business analyst|project (?:management|manager|coordinator)|technical project|"
    r"QA automation|test automation|quality engineering|intelligent automation|devops)\b", re.I)
LEVEL = re.compile(r"\b(?:intern(?:ship)?|associate|trainee|junior|graduate|entry[ -]level)\b", re.I)
NAMES = {"keells": "Keells", "octave": "Octave", "dialog": "Dialog",
         "brownsgroup": "Brown & Company PLC", "hayleys-group": "Hayleys Group"}


def public_url(url):
    if not isinstance(url, str) or re.search(r"[\x00-\x20\\]", url):
        return False
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (parts.scheme != "https" or parts.username is not None or parts.port not in (None, 443)
                or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,}", host)
                or host.endswith((".internal", ".local", ".localhost")) or parts.path in ("", "/")):
            return False
        try:
            ipaddress.ip_address(host)
            return False
        except ValueError:
            return True
    except ValueError:
        return False


def candidates(rows, companies, prefs, classify, now):
    seen = set()
    jobs = []
    recent = 0
    for item in rows:
        if not isinstance(item, dict) or item.get("status") != "open" or item.get("missedRuns") != 0:
            continue
        try:
            age = now - datetime.fromisoformat(item["lastSeenAt"])
        except (KeyError, TypeError, ValueError):
            continue
        if age < -timedelta(hours=1) or age > timedelta(days=2):
            continue
        recent += 1
        key, url = item.get("id"), item.get("url")
        if not key or not public_url(url) or url in seen:
            continue
        title = (item.get("title") or "").strip()
        level = item.get("seniority")
        if not TOPIC.search(title) or level in {"senior", "lead", "manager", "principal", "mid"}:
            continue
        if level not in {"intern", "trainee", "junior"} and not LEVEL.search(title) and not re.search(
                r"\b(?:AI|LLM|automation|machine learning)\b", title, re.I):
            continue
        slug = item.get("company") or ""
        name = companies.get(slug) or NAMES.get(slug) or slug.replace("-", " ").title()
        if not name:
            continue
        # Summaries are hints, never evidence of an authorized application recipient.
        snippet = (item.get("snippet") or "")[:1200]
        location = item.get("location") or "Sri Lanka"
        score, track, status, reason = classify(title, snippet, location, prefs, title_only=True)
        if status == "rejected" and LEVEL.search(title) and reason in {
                "Title mismatch: 'manager'", "Title mismatch: 'project manager'"}:
            # Preserve the rest of the experience, region and stack exclusions.
            score, track, status, reason = classify(
                title, snippet, location, {**prefs, "allow_title_exceptions": [title.lower()]}, title_only=True)
        if "project management" in title.lower():
            track = "associate_pm"
        seen.add(url)
        jobs.append(dict(source="rekiya", external_id=f"rekiya:{key}", url=url,
                         company=name, title=title, location=location, description="",
                         notes="Rekiya preview (verify against employer): " + snippet,
                         posted_at=item.get("postedAt") or "", apply_type="portal",
                         apply_target=url, application_url=url, pre_score=score,
                         track=track, status=status, reject_reason=reason))
    return (jobs, "") if recent else ([], "Rekiya returned no recently verified open listings.")


def _get(name):
    response = requests.get(BASE + name + ".json", timeout=(5, 18), allow_redirects=False)
    if response.status_code != 200:
        raise ValueError(f"HTTP {response.status_code}")
    return response.json()


def fetch_rekiya(prefs, classify):
    try:
        rows = _get("jobs")
        if not isinstance(rows, list):
            raise ValueError("Unexpected jobs format")
        directory = _get("directory")
        companies = {c["slug"]: c["name"] for c in directory["companies"]}
        return candidates(rows, companies, prefs, classify, datetime.now(timezone.utc))
    except (requests.RequestException, KeyError, TypeError, AttributeError, ValueError) as exc:
        return [], f"Rekiya unavailable ({type(exc).__name__})"
