"""End-to-end verification tests for Job Hunter Universal (CV parsing, auto-adaptation, 1-page PDF, API, PII check)."""
import io
import json
import os
import re
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).parent

SAMPLE_SWE_CV = """
Maya Chen
Full-Stack Software Engineer
San Francisco, United States | maya.chen@example.org | +1 (415) 555-0192
https://github.com/mayachen-demo | https://www.linkedin.com/in/maya-chen-demo | https://mayachen.example.dev

SUMMARY
Full-stack software engineer with 4 years of experience building React, TypeScript, Node.js, and FastAPI services on AWS.

EXPERIENCE
Software Engineer | CloudSpark Inc | Jan 2022 - Present
- Built multi-tenant React and TypeScript dashboards used by 35,000 weekly users.
- Designed Python FastAPI and PostgreSQL microservices deployed with Docker and Kubernetes on AWS.
- Implemented automated Playwright and Pytest test suites in GitHub Actions CI/CD.

PROJECTS
TraceLite 2025
- Open-source distributed request tracer built with Go, Redis, and React. https://github.com/mayachen-demo/tracelite

SKILLS
TypeScript, Python, Go, React, Next.js, Node.js, FastAPI, PostgreSQL, Redis, Docker, Kubernetes, AWS, Playwright, Pytest

EDUCATION
B.S. in Computer Science
University of California, Berkeley | 2018 - 2022
"""

SAMPLE_SL_AI_INTERN_CV = """
Kavindu Perera
AI & Software Engineering Undergraduate
Colombo, Sri Lanka | kavindu.perera@example.lk | +94 77 555 0144
https://github.com/kavindu-demo | https://www.linkedin.com/in/kavindu-perera-demo

SUMMARY
Final-year Computer Science student passionate about Applied AI, LLM agents, RAG pipelines, and Python backend development.

EXPERIENCE
Software Engineering Intern | LankaAI Labs | Jun 2025 - Dec 2025
- Built a LangGraph document extraction workflow using Python, FastAPI, and ChromaDB embeddings.
- Created evaluation scripts with Pytest and React monitoring views.

PROJECTS
DocuAgent 2026
- Retrieval-augmented Q&A assistant built with Python, LangChain, RAG, OpenCV, and SQLite.

SKILLS
Python, LangChain, LangGraph, RAG, PyTorch, OpenCV, FastAPI, React, TypeScript, SQLite, Docker

EDUCATION
B.Sc. (Hons) in Computer Science
University of Moratuwa | 2022 - 2026
"""

SAMPLE_SENIOR_PM_CV = """
Priya Nair
Senior Product Manager
London, United Kingdom | priya.nair@example.co.uk | +44 20 7946 0912
https://www.linkedin.com/in/priya-nair-demo

SUMMARY
Senior Product Manager with 7 years of experience leading B2B SaaS roadmaps, agile delivery, SQL analytics, and cross-functional teams.

EXPERIENCE
Senior Product Manager | FinFlow UK | Mar 2021 - Present
- Owned core billing roadmap across 3 engineering squads using Jira, Confluence, and Scrum.
- Drove A/B testing and SQL analytics in Snowflake and Tableau, increasing enterprise retention by 18%.

Product Manager | PayBridge | Jan 2019 - Feb 2021
- Launched onboarding redesign with Figma prototypes and stakeholder alignment across Europe.

SKILLS
Product Management, Roadmapping, Agile, Scrum, Jira, SQL Analytics, A/B Testing, Snowflake, Tableau, Figma, Stakeholder Management

EDUCATION
M.Sc. in Management and Strategy
London School of Economics | 2017 - 2018
"""


def _make_docx_bytes(text: str) -> bytes:
    buf = io.BytesIO()
    paras = "".join(
        f"<w:p><w:r><w:t>{line.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')}</w:t></w:r></w:p>"
        for line in text.splitlines()
        if line.strip()
    )
    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{paras}</w:body></w:document>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)
    return buf.getvalue()


def test_parse_diverse_cvs_adapts_system():
    from cv_parser import parse_cv

    # 1. US Mid-level Full-Stack SWE
    swe = parse_cv(raw_text=SAMPLE_SWE_CV)
    assert swe["ok"] is True
    c1 = swe["profile"]["candidate"]
    p1 = swe["profile"]["preferences"]
    assert c1["full_name"] == "Maya Chen"
    assert c1["email"] == "maya.chen@example.org"
    assert c1["country"] == "United States"
    assert swe["region_pack"] == "global"
    assert "itpro.lk" not in swe["suggested_sources"]
    assert "ashby" in swe["suggested_sources"]
    assert p1["seniority"] in ("mid", "senior")
    assert "fullstack_swe" in p1["target_tracks"]
    assert "intern" in p1["hard_reject_title_keywords"]

    # 2. Sri Lanka AI Intern (auto-enables Sri Lanka regional pack!)
    sl = parse_cv(raw_text=SAMPLE_SL_AI_INTERN_CV)
    c2 = sl["profile"]["candidate"]
    p2 = sl["profile"]["preferences"]
    assert c2["full_name"] == "Kavindu Perera"
    assert c2["country"] == "Sri Lanka"
    assert sl["suggested_timezone"] == "Asia/Colombo"
    assert sl["region_pack"] == "sri_lanka"
    assert "itpro.lk" in sl["suggested_sources"]
    assert "topjobs.lk" in sl["suggested_sources"]
    assert p2["seniority"] in ("intern", "junior")
    assert "applied_ai" in p2["target_tracks"]
    assert "senior" in p2["hard_reject_title_keywords"]

    # 3. UK Senior Product Manager (via DOCX bytes! Does NOT reject "senior" or "manager"!)
    docx_bytes = _make_docx_bytes(SAMPLE_SENIOR_PM_CV)
    pm = parse_cv(file_bytes=docx_bytes, filename="priya_nair_cv.docx")
    c3 = pm["profile"]["candidate"]
    p3 = pm["profile"]["preferences"]
    assert c3["full_name"] == "Priya Nair"
    assert c3["country"] == "United Kingdom"
    assert pm["suggested_timezone"] == "Europe/London"
    assert p3["seniority"] in ("senior", "lead")
    assert "product_pm" in p3["target_tracks"]
    assert "senior" not in p3["hard_reject_title_keywords"]
    assert "manager" not in p3["hard_reject_title_keywords"]


def test_dynamic_scoring_and_cover_email_adapt_per_persona():
    from autopilot import build_cover_email, score_job_deep
    from collect import classify_and_score
    from cv_parser import parse_cv
    from db import init_db

    init_db()
    swe_prof = parse_cv(raw_text=SAMPLE_SWE_CV)["profile"]
    pm_prof = parse_cv(raw_text=SAMPLE_SENIOR_PM_CV)["profile"]

    senior_pm_job = {
        "id": 9991,
        "company": "FinTech Corp",
        "title": "Senior Product Manager",
        "location": "London, United Kingdom (Remote)",
        "description": "Own B2B SaaS roadmaps, Agile Scrum delivery, SQL analytics in Snowflake and Tableau, and A/B testing with 5+ years experience.",
        "channel": "direct_email",
        "email_verified": 1,
    }
    swe_score, _, swe_dec, _ = score_job_deep(senior_pm_job, swe_prof)
    pm_score, pm_track, pm_dec, _ = score_job_deep(senior_pm_job, pm_prof)

    assert pm_dec in ("approve", "shortlist")
    assert pm_track == "product_pm"
    assert pm_score > swe_score

    # Cover email must belong 100% to Priya Nair with zero leaks
    subj, body = build_cover_email(senior_pm_job, pm_prof)
    assert "Priya Nair" in subj
    assert "Priya Nair" in body
    assert "FinFlow UK" in body
    assert "Tharusha" not in body
    assert "SLIIT" not in body

    # Verify US remote job is allowed for Maya (US)
    _, _, us_status, _ = classify_and_score(
        "Full-Stack Software Engineer",
        "React, TypeScript, Python FastAPI, AWS, Docker. US Only.",
        "United States (Remote)",
        swe_prof["preferences"],
    )
    assert us_status == "new"


def test_universal_1_page_pdf_generation(tmp_path, monkeypatch):
    import build_cv
    from cv_parser import parse_cv

    monkeypatch.setattr(build_cv, "OUT_DIR", tmp_path)
    pm_prof = parse_cv(raw_text=SAMPLE_SENIOR_PM_CV)["profile"]
    res = build_cv.build_universal_cv(
        profile=pm_prof,
        company="FinTech Corp",
        role="Senior Product Manager",
        job_id=42,
    )
    assert res["pages"] == 1
    pdf_path = Path(res["pdf_path"])
    assert pdf_path.exists()
    assert "Priya_Nair_" in pdf_path.name
    assert "Tharusha" not in pdf_path.name

    import pymupdf
    doc = pymupdf.open(str(pdf_path))
    pdf_text = doc[0].get_text()
    doc.close()
    assert "Priya Nair" in pdf_text
    assert "FinFlow UK" in pdf_text
    assert "Tharusha" not in pdf_text


def test_onboarding_api_endpoints(tmp_path, monkeypatch):
    import db
    import server
    import collect

    test_db = tmp_path / "test_jobs.db"
    test_profile = tmp_path / "profile.json"
    monkeypatch.setattr(db, "DB_PATH", test_db)
    monkeypatch.setattr(db, "PROFILE_PATH", test_profile)
    monkeypatch.setattr(server, "DB_PATH", test_db)
    monkeypatch.setattr(server, "PROFILE_PATH", test_profile)
    monkeypatch.setattr(collect, "PROFILE_PATH", test_profile)
    db.init_db(test_db)

    client = TestClient(server.app)

    # Unconfigured initially
    st = client.get("/api/onboarding/status")
    assert st.status_code == 200
    assert st.json()["configured"] is False

    # Parse CV via multipart upload (.docx)
    docx_bytes = _make_docx_bytes(SAMPLE_SWE_CV)
    r = client.post(
        "/api/onboarding/parse-cv",
        files={"file": ("maya_chen.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")},
    )
    assert r.status_code == 200
    parsed = r.json()
    assert parsed["profile"]["candidate"]["full_name"] == "Maya Chen"

    # Apply reviewed profile
    apply_r = client.post(
        "/api/onboarding/apply",
        json={
            "candidate": parsed["profile"]["candidate"],
            "preferences": parsed["profile"]["preferences"],
            "enabled_sources": parsed["suggested_sources"],
            "timezone": parsed["suggested_timezone"],
        },
    )
    assert apply_r.status_code == 200
    assert apply_r.json()["status"]["configured"] is True
    assert apply_r.json()["status"]["candidate_name"] == "Maya Chen"

    # Sources include region metadata
    src_r = client.get("/api/sources")
    assert src_r.status_code == 200
    regions = {s["id"]: s["region"] for s in src_r.json()["sources"]}
    assert regions["ashby"] == "global"
    assert regions["itpro.lk"] == "sri_lanka"


def test_agent_cli_end_to_end(tmp_path, monkeypatch, capsys):
    import agent_cli
    import build_cv
    import collect
    import db

    test_db = tmp_path / "agent_jobs.db"
    test_profile = tmp_path / "profile.json"
    test_cvs = tmp_path / "generated_cvs"
    test_outbox = tmp_path / "outbox_drafts"
    cv_file = tmp_path / "maya_chen.docx"
    cv_file.write_bytes(_make_docx_bytes(SAMPLE_SWE_CV))

    monkeypatch.setattr(db, "DB_PATH", test_db)
    monkeypatch.setattr(db, "PROFILE_PATH", test_profile)
    monkeypatch.setattr(agent_cli, "DB_PATH", test_db)
    monkeypatch.setattr(agent_cli, "PROFILE_PATH", test_profile)
    monkeypatch.setattr(collect, "PROFILE_PATH", test_profile)
    monkeypatch.setattr(build_cv, "OUT_DIR", test_cvs)
    import autopilot
    monkeypatch.setattr(autopilot, "OUTBOX_DIR", test_outbox)

    def run_cli(*argv):
        monkeypatch.setattr("sys.argv", ["agent_cli.py", *argv])
        agent_cli.main()
        return json.loads(capsys.readouterr().out)

    # 1. Status starts unconfigured
    st = run_cli("status")
    assert st["ok"] is True and st["configured"] is False

    # 2. Onboard CV via CLI --apply
    ob = run_cli("onboard", str(cv_file), "--apply")
    assert ob["ok"] is True and ob["applied"] is True
    assert ob["profile"]["candidate"]["full_name"] == "Maya Chen"

    # 3. Status is now configured
    st2 = run_cli("status")
    assert st2["configured"] is True
    assert st2["candidate"]["full_name"] == "Maya Chen"

    # 4. Import URL -> inspect -> decide -> build-cv -> draft-email
    imp = run_cli("import-url", "https://jobs.ashbyhq.com/exampleco/12345", "--title", "Full-Stack Software Engineer", "--company", "ExampleCo", "--location", "Remote")
    assert imp["ok"] is True
    jid = imp["job_id"]

    q = run_cli("queue", "--status", "needs_review")
    assert q["count"] == 1 and q["items"][0]["id"] == jid

    ins = run_cli("inspect", str(jid))
    assert ins["ok"] is True and ins["prefill"]["available"] is True

    dec = run_cli("decide", str(jid), "--status", "shortlisted", "--score", "8.9", "--reason", "Strong React + FastAPI match")
    assert dec["ok"] is True

    cv_res = run_cli("build-cv", str(jid))
    assert cv_res["ok"] is True and cv_res["pages"] == 1

    dr = run_cli("draft-email", str(jid))
    assert dr["ok"] is True
    assert "Maya Chen" in dr["subject"]
    assert "Maya Chen" in dr["body"]


def test_zero_personal_data_leak_in_repo():
    """Guardrail test ensuring zero personal identifiers ever enter the open-source repo."""
    forbidden = re.compile(r"tharusha|nayanajith|701726450|storyniche|revtheory|kanchayudha|cricai", re.I)
    skip_dirs = {".git", "node_modules", "dist", "__pycache__", ".pytest_cache", "generated_cvs", "tmp", "chrome_profile"}
    leaks = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        for fn in filenames:
            if fn == "test_universal.py" or fn == "package-lock.json":
                continue
            if not fn.endswith((".py", ".ts", ".tsx", ".html", ".json", ".md", ".ps1", ".sh", ".css", ".example")):
                continue
            fp = Path(dirpath) / fn
            txt = fp.read_text(encoding="utf-8", errors="ignore")
            if fn == "README.md":
                txt = txt.replace("github.com/tharusha-nayanajith/job-hunter-universal", "github.com/<owner>/job-hunter-universal")
            m = forbidden.search(txt)
            if m:
                leaks.append(f"{fp.relative_to(ROOT)}: matched '{m.group(0)}'")
    assert not leaks, f"Personal data leaked in repo files: {leaks}"
