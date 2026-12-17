"""Universal 1-page ATS PDF CV generator (profile.json -> tailored HTML -> headless Chromium PDF -> PyMuPDF 1-page check).

Zero hardcoded personal details: works for any candidate profile parsed from any CV.
Dynamically ranks experience, projects, open-source work, and skills against each job's requirements.
"""
import argparse
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pymupdf

ROOT = Path(__file__).parent
OUT_DIR = ROOT / "generated_cvs"
TEMPLATE_PATH = ROOT / "templates" / "universal_cv.html"
PROFILE_PATH = ROOT / "profile.json"

BROWSER_CANDIDATES = [
    # Windows
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    # macOS
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    # Linux
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
]


def find_browser() -> str:
    env_bin = (os.environ.get("CHROME_BIN") or "").strip()
    if env_bin and Path(env_bin).exists():
        return env_bin
    for p in BROWSER_CANDIDATES:
        if Path(p).exists():
            return p
    for name in ("google-chrome", "chromium", "chromium-browser", "chrome", "msedge"):
        found = shutil.which(name)
        if found:
            return found
    raise FileNotFoundError(
        "Chrome, Chromium, or Microsoft Edge executable not found. Install Chrome/Edge or set CHROME_BIN."
    )


def slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", (text or "").strip()).strip("_")
    return s[:60] or "role"


def _esc(val: Any) -> str:
    return html_lib.escape(str(val or "").strip())


def _display_url(url: str) -> str:
    u = re.sub(r"^https?://(www\.)?", "", (url or "").strip())
    return u.rstrip("/")


def _relevance_score(item_text: str, job_tokens: set[str]) -> int:
    if not job_tokens:
        return 0
    low = (item_text or "").lower()
    return sum(1 for tok in job_tokens if len(tok) >= 2 and re.search(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])", low))


def _extract_job_tokens(job: dict[str, Any] | None) -> set[str]:
    if not job:
        return set()
    blob = f"{job.get('title') or ''} {job.get('description') or ''} {job.get('ocr_text') or ''}".lower()
    words = re.findall(r"[a-z][a-z0-9+#.-]{1,24}", blob)
    stop = {
        "the", "and", "for", "with", "that", "this", "from", "your", "will", "are", "you",
        "our", "have", "has", "not", "but", "all", "can", "who", "role", "team", "work",
        "experience", "skills", "required", "preferred", "job", "position", "company",
    }
    return {w for w in words if w not in stop and len(w) >= 2}


def render_universal_cv_html(
    profile: dict[str, Any],
    company: str = "",
    role: str = "",
    job: dict[str, Any] | None = None,
    custom_headline: str | None = None,
    custom_summary: str | None = None,
) -> str:
    """Build a tailored 1-page ATS HTML CV strictly from the candidate's profile.json."""
    cand = profile.get("candidate") or {}
    full_name = (cand.get("full_name") or "Candidate").strip()
    job_tokens = _extract_job_tokens(job)

    # Headline
    headline = (custom_headline or "").strip()
    if not headline:
        base_hl = (cand.get("headline") or "").strip()
        if role and base_hl:
            headline = f"{role} · {base_hl}" if role.lower() not in base_hl.lower() else base_hl
        else:
            headline = role or base_hl

    # Contact line
    contact_parts: list[str] = []
    if cand.get("location"):
        contact_parts.append(_esc(cand["location"]))
    phone = cand.get("phone") or cand.get("whatsapp") or ""
    if phone:
        contact_parts.append(_esc(phone))
    if cand.get("email"):
        em = _esc(cand["email"])
        contact_parts.append(f'<a href="mailto:{em}">{em}</a>')
    if cand.get("linkedin"):
        li = _esc(cand["linkedin"])
        contact_parts.append(f'<a href="{li}">{_esc(_display_url(cand["linkedin"]))}</a>')
    if cand.get("github"):
        gh = _esc(cand["github"])
        contact_parts.append(f'<a href="{gh}">{_esc(_display_url(cand["github"]))}</a>')
    if cand.get("portfolio"):
        pf = _esc(cand["portfolio"])
        contact_parts.append(f'<a href="{pf}">{_esc(_display_url(cand["portfolio"]))}</a>')

    contact_html = '\n    <span class="sep">|</span>\n    '.join(contact_parts)
    sections_html: list[str] = []

    # 1. Summary
    summary = (custom_summary or cand.get("summary") or "").strip()
    if summary:
        sections_html.append(
            f'<section>\n  <h2>Professional Summary</h2>\n  <p class="summary">{_esc(summary)}</p>\n</section>'
        )

    # 2. Experience (ranked by job relevance while keeping most recent prominent)
    experience = list(cand.get("experience") or [])
    if experience:
        ranked_exp = sorted(
            enumerate(experience),
            key=lambda pair: (
                _relevance_score(
                    f"{pair[1].get('title','')} {' '.join(pair[1].get('stack') or [])} {' '.join(pair[1].get('highlights') or [])}",
                    job_tokens,
                ) + (2 if pair[0] == 0 else 0),
                -pair[0],
            ),
            reverse=True,
        )
        blocks = []
        for _, exp in ranked_exp[:4]:
            title_s = _esc(exp.get("title") or "")
            comp_s = _esc(exp.get("company") or "")
            type_s = f" ({_esc(exp['type'])})" if exp.get("type") else ""
            subtitle = f' — <span class="entry-subtitle">{comp_s}{type_s}</span>' if comp_s else ""
            meta = _esc(exp.get("period") or "")
            stack = exp.get("stack") or []
            tech_line = f'\n    <div class="tech-line">Stack: {_esc(", ".join(stack[:10]))}</div>' if stack else ""
            hl_items = exp.get("highlights") or []
            if job_tokens and len(hl_items) > 1:
                hl_items = sorted(hl_items, key=lambda h: _relevance_score(h, job_tokens), reverse=True)
            bullets = "".join(f"<li>{_esc(b)}</li>" for b in hl_items[:4])
            ul_html = f"\n    <ul>{bullets}</ul>" if bullets else ""
            blocks.append(
                f'  <div class="entry">\n'
                f'    <div class="entry-header"><div class="entry-title">{title_s}{subtitle}</div><div class="entry-meta">{meta}</div></div>'
                f'{tech_line}{ul_html}\n  </div>'
            )
        sections_html.append(f'<section>\n  <h2>Experience</h2>\n' + "\n".join(blocks) + "\n</section>")

    # 3. Projects (ranked by relevance to target job)
    projects = list(cand.get("projects") or [])
    if projects:
        ranked_proj = sorted(
            enumerate(projects),
            key=lambda pair: (
                _relevance_score(
                    f"{pair[1].get('name','')} {' '.join(pair[1].get('stack') or [])} {pair[1].get('summary','')}",
                    job_tokens,
                ),
                -pair[0],
            ),
            reverse=True,
        )
        max_proj = 3 if len(experience) >= 2 else 4
        blocks = []
        for _, proj in ranked_proj[:max_proj]:
            pname = _esc(proj.get("name") or "")
            purl = (proj.get("url") or "").strip()
            title_part = f'<a href="{_esc(purl)}">{pname}</a>' if purl.startswith("http") else pname
            yr = _esc(proj.get("year") or "")
            stack = proj.get("stack") or []
            tech_line = f'\n    <div class="tech-line">{_esc(", ".join(stack[:9]))}</div>' if stack else ""
            summ = (proj.get("summary") or "").strip()
            summ_html = f"\n    <ul><li>{_esc(summ)}</li></ul>" if summ else ""
            blocks.append(
                f'  <div class="entry">\n'
                f'    <div class="entry-header"><div class="entry-title">{title_part}</div><div class="entry-meta">{yr}</div></div>'
                f'{tech_line}{summ_html}\n  </div>'
            )
        sections_html.append(f'<section>\n  <h2>Selected Projects</h2>\n' + "\n".join(blocks) + "\n</section>")

    # 4. Open Source / Publications (optional)
    open_source = list(cand.get("open_source") or [])
    if open_source:
        items = []
        for os_item in open_source[:3]:
            org = _esc(os_item.get("org") or "")
            repo = _esc(os_item.get("repo") or "")
            ref = _esc(os_item.get("ref") or "")
            url = (os_item.get("url") or "").strip()
            summ = _esc(os_item.get("summary") or "")
            label = f"{org} ({repo} {ref})".strip()
            if url.startswith("http"):
                label = f'<a href="{_esc(url)}">{label}</a>'
            items.append(f"<li><strong>{label}:</strong> {summ}</li>")
        sections_html.append(f'<section>\n  <h2>Open Source &amp; Contributions</h2>\n  <ul>' + "".join(items) + "</ul>\n</section>")

    # 5. Technical Skills (ordered so job-matching skills appear first)
    skills = cand.get("skills")
    if skills:
        rows = []
        if isinstance(skills, dict):
            for cat, vals in skills.items():
                if not vals:
                    continue
                ordered = sorted(vals, key=lambda s: _relevance_score(str(s), job_tokens), reverse=True) if job_tokens else list(vals)
                rows.append(
                    f'    <div class="skill-row"><span class="skill-label">{_esc(cat)}:</span> {_esc(", ".join(str(x) for x in ordered))}</div>'
                )
        elif isinstance(skills, list):
            ordered = sorted(skills, key=lambda s: _relevance_score(str(s), job_tokens), reverse=True) if job_tokens else list(skills)
            rows.append(f'    <div class="skill-row">{_esc(", ".join(str(x) for x in ordered))}</div>')
        if rows:
            sections_html.append('<section>\n  <h2>Skills</h2>\n  <div class="skills-grid">\n' + "\n".join(rows) + "\n  </div>\n</section>")

    # 6. Education (supports either list or legacy single dict)
    raw_edu = cand.get("education")
    edu_list = raw_edu if isinstance(raw_edu, list) else ([raw_edu] if isinstance(raw_edu, dict) and raw_edu.get("degree") else [])
    if edu_list:
        blocks = []
        for ed in edu_list[:2]:
            deg = _esc(ed.get("degree") or "")
            inst = _esc(ed.get("institution") or "")
            per = _esc(ed.get("period") or "")
            det = _esc(ed.get("details") or ed.get("thesis") or "")
            sub = f' — <span class="entry-subtitle">{inst}</span>' if inst else ""
            det_html = f'\n    <div class="edu-detail">{det}</div>' if det else ""
            blocks.append(
                f'  <div class="entry">\n'
                f'    <div class="entry-header"><div class="entry-title">{deg}{sub}</div><div class="entry-meta">{per}</div></div>'
                f'{det_html}\n  </div>'
            )
        sections_html.append('<section>\n  <h2>Education</h2>\n' + "\n".join(blocks) + "\n</section>")

    # 7. Certifications & Languages (optional)
    certs = list(cand.get("certifications") or [])
    langs = list(cand.get("languages") or [])
    if certs or langs:
        extra_lines = []
        if certs:
            extra_lines.append(f'<div class="inline-list"><strong>Certifications &amp; Awards:</strong> {_esc(" · ".join(str(c) for c in certs[:5]))}</div>')
        if langs:
            extra_lines.append(f'<div class="inline-list"><strong>Languages:</strong> {_esc(", ".join(str(l) for l in langs[:5]))}</div>')
        sections_html.append('<section>\n  <h2>Additional</h2>\n  ' + "\n  ".join(extra_lines) + "\n</section>")

    doc_title = f"{full_name} — CV" + (f" ({role} — {company})" if role or company else "")
    tpl = TEMPLATE_PATH.read_text(encoding="utf-8")
    html = (
        tpl.replace("{{DOCUMENT_TITLE}}", _esc(doc_title))
        .replace("{{FULL_NAME}}", _esc(full_name))
        .replace("{{HEADLINE_BLOCK}}", f'<div class="headline">{_esc(headline)}</div>' if headline else "")
        .replace("{{CONTACT_LINE}}", contact_html)
        .replace("{{SECTIONS}}", "\n\n  ".join(sections_html))
    )
    return html


def render_html_to_pdf(html_path: Path, pdf_path: Path) -> tuple[int, list[str]]:
    browser = find_browser()
    pdf_path.parent.mkdir(parents=True, exist_ok=True)
    file_url = html_path.resolve().as_uri()
    cmd = [
        browser,
        "--headless=new",
        "--disable-gpu",
        "--no-pdf-header-footer",
        f"--print-to-pdf={pdf_path.resolve()}",
        file_url,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
    time.sleep(0.35)
    doc = pymupdf.open(str(pdf_path))
    pages = len(doc)
    links = [l.get("uri") for l in doc[0].get_links() if l.get("uri")] if pages else []
    doc.close()
    return pages, links


def build_tailored_cv(
    html_content: str,
    company: str,
    role: str,
    candidate_name: str = "Candidate",
    job_id: int | None = None,
) -> dict[str, Any]:
    """Save tailored HTML and render to a verified 1-page PDF (auto-tightening font/margins if needed)."""
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    prefix = f"job{job_id}_" if job_id is not None else ""
    stem = f"{slugify(candidate_name)}_{prefix}{slugify(company)}_{slugify(role)}"
    html_path = OUT_DIR / f"{stem}.html"
    pdf_path = OUT_DIR / f"{stem}.pdf"

    current_html = html_content
    pages = 99
    links: list[str] = []
    for attempt in range(4):
        html_path.write_text(current_html, encoding="utf-8")
        pages, links = render_html_to_pdf(html_path, pdf_path)
        if pages == 1:
            break
        scale_pt = 8.4 - attempt * 0.4
        current_html = re.sub(
            r"(body\s*\{[^}]*?font-size:\s*)[\d.]+pt;",
            rf"\g<1>{scale_pt:.2f}pt;",
            current_html,
            count=1,
            flags=re.S,
        )
        current_html = re.sub(
            r"margin:\s*[\d.]+mm\s+[\d.]+mm\s+[\d.]+mm\s+[\d.]+mm;",
            "margin: 7.5mm 11.5mm 7.5mm 11.5mm;",
            current_html,
            count=1,
        )

    return {
        "html_path": str(html_path),
        "pdf_path": str(pdf_path),
        "pages": pages,
        "links_count": len(links),
    }


def build_universal_cv(
    profile: dict[str, Any],
    company: str = "General",
    role: str = "Application",
    job_id: int | None = None,
    job: dict[str, Any] | None = None,
    custom_headline: str | None = None,
    custom_profile: str | None = None,
) -> dict[str, Any]:
    """Generate a tailored 1-page ATS PDF directly from any candidate's profile.json."""
    cand_name = (profile.get("candidate") or {}).get("full_name") or "Candidate"
    html_content = render_universal_cv_html(
        profile=profile,
        company=company,
        role=role,
        job=job,
        custom_headline=custom_headline,
        custom_summary=custom_profile,
    )
    return build_tailored_cv(
        html_content=html_content,
        company=company,
        role=role,
        candidate_name=cand_name,
        job_id=job_id,
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Render a tailored 1-page ATS PDF CV from profile.json.")
    ap.add_argument("--company", default="Sample Company")
    ap.add_argument("--role", default="Software Engineer")
    ap.add_argument("--job-id", type=int, default=None)
    ap.add_argument("--headline", default=None)
    ap.add_argument("--profile-path", default=str(PROFILE_PATH))
    args = ap.parse_args()
    prof = json.loads(Path(args.profile_path).read_text(encoding="utf-8"))
    out = build_universal_cv(prof, company=args.company, role=args.role, job_id=args.job_id, custom_headline=args.headline)
    print(json.dumps(out, indent=2))
