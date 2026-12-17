"""Universal CV Parser & System Auto-Adapter.

Accepts a candidate's CV (.pdf, .docx, .txt, .md, or raw text), extracts a structured
candidate profile, and automatically computes tailored search tracks, keywords,
seniority gates, hard-reject filters, timezone, and regional job board packs.

Works 100% offline with zero API keys, and automatically enhances extraction when an
OpenAI-compatible LLM (OpenAI / OpenRouter / Gemini / Ollama) is configured in .env.
"""
import argparse
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from llm_client import chat_json, is_llm_configured

ROOT = Path(__file__).parent
PROFILE_PATH = ROOT / "profile.json"

# Comprehensive multi-domain skill catalog for deterministic offline extraction
SKILL_CATALOG: dict[str, list[str]] = {
    "Languages": [
        "Python", "TypeScript", "JavaScript", "Java", "C#", "C++", "C", "Go", "Golang",
        "Rust", "Ruby", "PHP", "Swift", "Kotlin", "Dart", "Scala", "R", "SQL", "Bash",
        "PowerShell", "HTML", "CSS", "Solidity", "Elixir", "MATLAB",
    ],
    "Frontend & Mobile": [
        "React", "Next.js", "Vue", "Angular", "Svelte", "Tailwind CSS", "Redux", "Vite",
        "React Native", "Flutter", "Android", "iOS", "SwiftUI", "Jetpack Compose",
        "Electron", "Webpack", "GraphQL", "Storybook", "Figma", "WebGL", "Three.js",
    ],
    "Backend & Databases": [
        "Node.js", "Express", "FastAPI", "Django", "Flask", "Spring Boot", "ASP.NET",
        ".NET", "NestJS", "Ruby on Rails", "Laravel", "PostgreSQL", "MySQL", "MongoDB",
        "Redis", "SQLite", "Supabase", "Firebase", "DynamoDB", "Elasticsearch", "Prisma",
        "Kafka", "RabbitMQ", "gRPC", "REST API", "Microservices",
    ],
    "AI, ML & Data": [
        "PyTorch", "TensorFlow", "Scikit-learn", "Keras", "OpenCV", "Hugging Face",
        "LangChain", "LangGraph", "RAG", "LLM", "LLMs", "AI Agents", "Prompt Engineering",
        "MCP", "Embeddings", "Vector DB", "Pinecone", "ChromaDB", "Ollama", "OpenAI API",
        "Gemini API", "Pandas", "NumPy", "Spark", "Airflow", "dbt", "Snowflake",
        "BigQuery", "Power BI", "Tableau", "Computer Vision", "NLP", "MLOps",
        "Machine Learning", "Deep Learning", "Data Science", "Data Analytics", "n8n",
    ],
    "Cloud, DevOps & QA": [
        "AWS", "Azure", "GCP", "Docker", "Kubernetes", "Terraform", "CI/CD",
        "GitHub Actions", "Jenkins", "Linux", "Nginx", "Prometheus", "Grafana",
        "Playwright", "Cypress", "Selenium", "Pytest", "Jest", "Vitest", "JUnit",
        "Postman", "Git", "Serverless", "AWS Lambda", "Cloudflare",
    ],
    "Product, Business & Design": [
        "Agile", "Scrum", "Jira", "Confluence", "Product Management", "Project Management",
        "Business Analysis", "Stakeholder Management", "Roadmapping", "User Research",
        "UI/UX", "Wireframing", "Prototyping", "Design Systems", "SQL Analytics",
        "A/B Testing", "CRM", "Salesforce", "HubSpot", "SEO", "Content Strategy",
        "Financial Modeling", "Excel",
    ],
}

FLAT_SKILLS: list[str] = [s for group in SKILL_CATALOG.values() for s in group]

# Track definitions: (track_id, label, trigger_skills_or_terms, default_keywords)
TRACK_CATALOG: list[dict[str, Any]] = [
    {
        "id": "applied_ai",
        "label": "Applied AI & ML",
        "triggers": [
            "llm", "llms", "ai agents", "langchain", "langgraph", "rag", "pytorch",
            "tensorflow", "machine learning", "deep learning", "computer vision", "nlp",
            "hugging face", "prompt engineering", "mcp", "embeddings", "openai api", "gemini api", "mlops",
        ],
        "keywords": ["ai engineer", "applied ai", "machine learning", "llm", "ai agent", "rag", "python", "genai", "ml engineer"],
    },
    {
        "id": "fullstack_swe",
        "label": "Full-Stack Software Engineering",
        "triggers": [
            "react", "next.js", "vue", "angular", "typescript", "javascript", "node.js",
            "express", "fastapi", "django", "flask", "spring boot", "asp.net", ".net",
            "nestjs", "postgresql", "mongodb", "graphql", "rest api", "full stack", "fullstack",
        ],
        "keywords": ["software engineer", "software developer", "full-stack", "fullstack", "web developer", "typescript", "react", "node.js", "python"],
    },
    {
        "id": "backend_swe",
        "label": "Backend & Systems Engineering",
        "triggers": [
            "go", "golang", "rust", "java", "spring boot", "c#", "c++", "fastapi",
            "django", "microservices", "kafka", "grpc", "postgresql", "redis", "rabbitmq", "distributed",
        ],
        "keywords": ["backend engineer", "backend developer", "api developer", "systems engineer", "distributed systems", "microservices"],
    },
    {
        "id": "frontend_swe",
        "label": "Frontend Engineering",
        "triggers": [
            "react", "next.js", "vue", "angular", "svelte", "tailwind css", "css",
            "html", "redux", "storybook", "webgl", "three.js", "frontend",
        ],
        "keywords": ["frontend engineer", "frontend developer", "ui engineer", "react developer", "typescript"],
    },
    {
        "id": "mobile_dev",
        "label": "Mobile Development",
        "triggers": [
            "flutter", "dart", "react native", "swift", "swiftui", "kotlin",
            "android", "ios", "jetpack compose", "mobile",
        ],
        "keywords": ["mobile developer", "flutter developer", "react native", "ios developer", "android developer"],
    },
    {
        "id": "data_analytics",
        "label": "Data Engineering & Analytics",
        "triggers": [
            "pandas", "numpy", "spark", "airflow", "dbt", "snowflake", "bigquery",
            "power bi", "tableau", "data science", "data analytics", "sql analytics", "etl",
        ],
        "keywords": ["data analyst", "data engineer", "data scientist", "analytics engineer", "bi analyst", "sql", "python"],
    },
    {
        "id": "devops_cloud",
        "label": "DevOps, SRE & Cloud",
        "triggers": [
            "docker", "kubernetes", "terraform", "ci/cd", "github actions", "jenkins",
            "aws", "azure", "gcp", "linux", "prometheus", "grafana", "sre", "devops",
        ],
        "keywords": ["devops engineer", "cloud engineer", "site reliability", "sre", "platform engineer", "kubernetes", "terraform"],
    },
    {
        "id": "qa_automation",
        "label": "QA & Test Automation",
        "triggers": [
            "playwright", "cypress", "selenium", "pytest", "jest", "vitest", "junit",
            "postman", "qa", "quality assurance", "test automation",
        ],
        "keywords": ["qa engineer", "quality assurance", "test automation", "sdet", "software tester"],
    },
    {
        "id": "product_pm",
        "label": "Product & Project Management / BA",
        "triggers": [
            "product management", "project management", "business analysis", "scrum",
            "agile", "jira", "roadmapping", "stakeholder management", "product manager",
            "project manager", "business analyst",
        ],
        "keywords": ["product manager", "project manager", "business analyst", "project coordinator", "scrum master", "agile"],
    },
    {
        "id": "design_ux",
        "label": "Product & UI/UX Design",
        "triggers": [
            "figma", "ui/ux", "wireframing", "prototyping", "design systems",
            "user research", "ux designer", "ui designer", "product designer",
        ],
        "keywords": ["product designer", "ui/ux designer", "ux designer", "ui designer", "figma", "design systems"],
    },
]

# Country / city -> (country_name, IANA timezone, region_pack)
LOCATION_HINTS: list[tuple[list[str], str, str, str]] = [
    (["sri lanka", "colombo", "kandy", "galle", "malabe", "nugegoda", "moratuwa", "jaffna", "negombo", "sliit", "uom"], "Sri Lanka", "Asia/Colombo", "sri_lanka"),
    (["india", "bangalore", "bengaluru", "mumbai", "delhi", "hyderabad", "pune", "chennai", "kolkata", "noida", "gurgaon"], "India", "Asia/Kolkata", "global"),
    (["united states", "usa", "new york", "san francisco", "seattle", "austin", "boston", "chicago", "los angeles", "california", "texas"], "United States", "America/New_York", "global"),
    (["united kingdom", "uk", "london", "manchester", "edinburgh", "bristol", "cambridge", "oxford"], "United Kingdom", "Europe/London", "global"),
    (["canada", "toronto", "vancouver", "montreal", "ottawa", "waterloo", "calgary"], "Canada", "America/Toronto", "global"),
    (["australia", "sydney", "melbourne", "brisbane", "perth", "adelaide"], "Australia", "Australia/Sydney", "global"),
    (["singapore"], "Singapore", "Asia/Singapore", "global"),
    (["germany", "berlin", "munich", "hamburg", "frankfurt"], "Germany", "Europe/Berlin", "global"),
    (["netherlands", "amsterdam", "rotterdam", "utrecht"], "Netherlands", "Europe/Amsterdam", "global"),
    (["france", "paris", "lyon"], "France", "Europe/Paris", "global"),
    (["united arab emirates", "uae", "dubai", "abu dhabi"], "United Arab Emirates", "Asia/Dubai", "global"),
    (["pakistan", "lahore", "karachi", "islamabad"], "Pakistan", "Asia/Karachi", "global"),
    (["bangladesh", "dhaka"], "Bangladesh", "Asia/Dhaka", "global"),
    (["malaysia", "kuala lumpur"], "Malaysia", "Asia/Kuala_Lumpur", "global"),
    (["philippines", "manila", "cebu"], "Philippines", "Asia/Manila", "global"),
    (["nigeria", "lagos", "abuja"], "Nigeria", "Africa/Lagos", "global"),
    (["kenya", "nairobi"], "Kenya", "Africa/Nairobi", "global"),
    (["brazil", "sao paulo", "rio de janeiro"], "Brazil", "America/Sao_Paulo", "global"),
]

GLOBAL_SOURCES = ["ashby", "greenhouse", "lever", "himalayas", "remotive", "hn_hiring"]
SRI_LANKA_SOURCES = ["itpro.lk", "topjobs.lk", "rekiya"]

BASE_UNRELATED_REJECTS = [
    "accountant", "audit", "legal", "counsel", "recruiter", "talent acquisition",
    "human resources", "civil engineer", "mechanical engineer", "electrical engineer",
    "quantity surveyor", "nurse", "doctor", "driver", "cleaner", "security guard",
    "chef", "waiter", "sales executive", "account executive",
]

SENIORITY_CONFIG: dict[str, dict[str, Any]] = {
    "intern": {
        "max_years": 2,
        "reject_titles": ["senior", "sr.", "sr ", "staff", "principal", "lead ", "tech lead", "team lead", "architect", "director", "vp ", "head of", "chief ", "cto", "ceo", "cfo", "manager"],
        "boost_titles": ["intern", "internship", "trainee", "junior", "associate", "graduate", "entry level", "entry-level"],
        "reject_body": ["3+ years", "4+ years", "5+ years", "6+ years", "7+ years", "8+ years", "10+ years"],
    },
    "junior": {
        "max_years": 3,
        "reject_titles": ["senior", "sr.", "sr ", "staff", "principal", "tech lead", "architect", "director", "vp ", "head of", "chief ", "cto", "ceo", "cfo"],
        "boost_titles": ["junior", "associate", "graduate", "entry level", "entry-level", "intern", "trainee", "engineer i"],
        "reject_body": ["4+ years", "5+ years", "6+ years", "7+ years", "8+ years", "10+ years"],
    },
    "mid": {
        "max_years": 6,
        "reject_titles": ["intern", "internship", "trainee", "principal", "director", "vp ", "head of", "chief ", "cto", "ceo", "cfo"],
        "boost_titles": ["software engineer", "engineer ii", "mid-level", "mid level", "developer", "specialist"],
        "reject_body": ["8+ years", "10+ years", "12+ years"],
    },
    "senior": {
        "max_years": 12,
        "reject_titles": ["intern", "internship", "trainee", "graduate", "entry level", "entry-level"],
        "boost_titles": ["senior", "sr.", "staff", "lead", "architect", "principal"],
        "reject_body": [],
    },
    "lead": {
        "max_years": 20,
        "reject_titles": ["intern", "internship", "trainee", "junior", "graduate", "entry level", "entry-level"],
        "boost_titles": ["lead", "staff", "principal", "architect", "manager", "head of", "director", "senior"],
        "reject_body": [],
    },
}


def empty_profile() -> dict[str, Any]:
    """Return a clean, unconfigured universal starter profile (zero personal data)."""
    return {
        "configured": False,
        "candidate": {
            "full_name": "",
            "headline": "",
            "summary": "",
            "location": "",
            "country": "",
            "timezone": "UTC",
            "right_to_work": "",
            "availability": "Available immediately",
            "email": "",
            "phone": "",
            "github": "",
            "linkedin": "",
            "portfolio": "",
            "skills": {},
            "education": [],
            "experience": [],
            "projects": [],
            "open_source": [],
            "certifications": [],
            "languages": [],
        },
        "preferences": {
            "seniority": "junior",
            "max_years_experience": 3,
            "target_tracks": ["fullstack_swe"],
            "target_locations": ["Remote"],
            "remote_preference": "remote_or_local",
            "salary_expectation_local": "",
            "salary_expectation_remote": "",
            "high_value_keywords": [],
            "hard_reject_title_keywords": list(SENIORITY_CONFIG["junior"]["reject_titles"]) + list(BASE_UNRELATED_REJECTS),
            "allow_title_exceptions": [],
            "hard_reject_body_patterns": list(SENIORITY_CONFIG["junior"]["reject_body"]),
            "one_shot_companies_require_manual_confirm": ["google", "microsoft", "meta", "amazon", "apple"],
        },
    }


def extract_text_from_bytes(file_bytes: bytes, filename: str = "") -> str:
    """Extract plain text from PDF, DOCX, TXT, or MD bytes with zero external service calls."""
    ext = Path(filename or "").suffix.lower()

    if ext == ".pdf" or file_bytes[:4] == b"%PDF":
        # Prefer PyMuPDF (fast, preserves layout), fallback to pypdf
        try:
            import pymupdf
            doc = pymupdf.open(stream=file_bytes, filetype="pdf")
            chunks = []
            for page in doc:
                chunks.append(page.get_text("text"))
                # Also harvest hyperlinks (LinkedIn, GitHub, portfolio) embedded in annotations
                for link in page.get_links():
                    uri = (link.get("uri") or "").strip()
                    if uri and uri.startswith(("http://", "https://", "mailto:")):
                        chunks.append(f"\n[LINK: {uri}]")
            doc.close()
            return "\n".join(chunks).strip()
        except Exception:
            pass
        try:
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(file_bytes))
            return "\n".join((p.extract_text() or "") for p in reader.pages).strip()
        except Exception as e:
            raise ValueError(f"Could not read PDF file: {e}")

    if ext == ".docx" or file_bytes[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                if "word/document.xml" in zf.namelist():
                    xml_bytes = zf.read("word/document.xml")
                    root = ET.fromstring(xml_bytes)
                    ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
                    lines = []
                    for para in root.findall(".//w:p", ns):
                        texts = [t.text for t in para.findall(".//w:t", ns) if t.text]
                        line = "".join(texts).strip()
                        if line:
                            lines.append(line)
                    # Also pull hyperlinks from relationships
                    rel_path = "word/_rels/document.xml.rels"
                    if rel_path in zf.namelist():
                        rel_root = ET.fromstring(zf.read(rel_path))
                        for rel in rel_root:
                            target = rel.attrib.get("Target", "")
                            if target.startswith(("http://", "https://", "mailto:")):
                                lines.append(f"[LINK: {target}]")
                    return "\n".join(lines).strip()
        except Exception as e:
            raise ValueError(f"Could not read DOCX file: {e}")

    # Plain text / Markdown fallback
    return file_bytes.decode("utf-8", errors="ignore").strip()


def _extract_links(text: str) -> dict[str, str]:
    urls = re.findall(r"https?://[^\s\]\)\">,;]+", text or "", re.I)
    bare_gh = re.findall(r"(?:github\.com/[a-zA-Z0-9_-]+(?:/[a-zA-Z0-9_.-]+)?)", text or "", re.I)
    bare_li = re.findall(r"(?:linkedin\.com/in/[a-zA-Z0-9_%-]+)", text or "", re.I)
    all_urls = list(dict.fromkeys(urls + [f"https://{u}" for u in bare_gh + bare_li]))

    github = ""
    linkedin = ""
    portfolio = ""
    for raw in all_urls:
        u = raw.rstrip(".,;:)")
        low = u.lower()
        if "github.com/" in low and not github:
            # Prefer profile root over deep repo link
            parts = low.split("github.com/", 1)[1].strip("/").split("/")
            if len(parts) == 1:
                github = u
        elif "linkedin.com/in/" in low and not linkedin:
            linkedin = u
        elif not any(bad in low for bad in ("github.com", "linkedin.com", "mailto:", "w3.org", "schemas.openxmlformats", "youtube.com", "youtu.be", "facebook.com", "instagram.com", "twitter.com", "x.com")):
            if not portfolio:
                portfolio = u

    if not github:
        for raw in all_urls:
            u = raw.rstrip(".,;:)")
            if "github.com/" in u.lower():
                parts = u.split("github.com/", 1)[1].strip("/").split("/")
                if parts:
                    github = f"https://github.com/{parts[0]}"
                    break

    return {"github": github, "linkedin": linkedin, "portfolio": portfolio}


def _detect_skills(text: str) -> tuple[dict[str, list[str]], list[str]]:
    low = (text or "").lower()
    categorized: dict[str, list[str]] = {}
    flat: list[str] = []
    for category, items in SKILL_CATALOG.items():
        found = []
        for sk in items:
            pat = rf"(?<![a-z0-9+#.]){re.escape(sk.lower())}(?![a-z0-9+#.])"
            if re.search(pat, low):
                found.append(sk)
                if sk not in flat:
                    flat.append(sk)
        if found:
            categorized[category] = found
    return categorized, flat


def _detect_location(text: str) -> tuple[str, str, str, str]:
    """Return (location_label, country, timezone, region_pack)."""
    low = (text or "").lower()
    # Look primarily in the header/top 800 chars first, then full doc
    header_low = low[:1200]
    for scope in (header_low, low):
        for aliases, country, tz, pack in LOCATION_HINTS:
            for alias in aliases:
                if re.search(rf"(?<![a-z]){re.escape(alias)}(?![a-z])", scope):
                    city = alias.title() if alias != country.lower() and alias not in ("usa", "uk", "uae", "sliit", "uom") else ""
                    loc_label = f"{city}, {country}" if city else country
                    return loc_label, country, tz, pack
    return "Remote", "", "UTC", "global"


def _split_sections(text: str) -> dict[str, list[str]]:
    """Split CV text into normalized sections (header, summary, experience, projects, education, skills, certifications)."""
    clean_lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip() and not ln.strip().startswith("[LINK:")]
    section_map = {
        "summary": ("summary", "profile", "objective", "about me", "professional summary", "career summary"),
        "experience": ("experience", "work experience", "employment", "professional experience", "work history", "internships", "career history"),
        "projects": ("projects", "key projects", "selected projects", "personal projects", "academic projects", "notable projects"),
        "education": ("education", "academic background", "qualifications", "degrees"),
        "skills": ("skills", "technical skills", "core competencies", "technologies", "tech stack", "tools & technologies"),
        "open_source": ("open source", "open-source", "contributions", "publications"),
        "certifications": ("certifications", "certificates", "awards", "honors", "licenses", "achievements"),
        "languages": ("languages",),
    }

    sections: dict[str, list[str]] = {"header": []}
    current = "header"
    for line in clean_lines:
        stripped = re.sub(r"[^a-zA-Z&/ -]", "", line).strip().lower()
        matched_sec = None
        if len(line) <= 48:
            for sec_key, aliases in section_map.items():
                if stripped in aliases:
                    matched_sec = sec_key
                    break
        if matched_sec:
            current = matched_sec
            sections.setdefault(current, [])
        else:
            sections.setdefault(current, []).append(line)
    return sections


def _estimate_years_and_seniority(text: str, experience: list[dict], education: list[dict]) -> tuple[str, int]:
    """Infer seniority ('intern'|'junior'|'mid'|'senior'|'lead') and max_years_experience."""
    low = (text or "").lower()
    # Explicit "X years of experience" mention
    m = re.search(r"(\d+)\+?\s*(?:years?|yrs?)\s+(?:of\s+)?(?:professional\s+|industry\s+|software\s+|hands-on\s+)?experience", low)
    explicit_yrs = int(m.group(1)) if m else None

    # Calculate span from experience date ranges (e.g., 2021 - 2025, Jan 2022 - Present)
    now_yr = datetime.now().year
    total_months = 0
    date_re = re.compile(r"(20\d{2}|19\d{2})\s*[-–—to]+\s*(20\d{2}|present|current|now)", re.I)
    for exp in experience:
        blob = f"{exp.get('period', '')} {exp.get('title', '')}"
        dm = date_re.search(blob)
        if dm:
            y1 = int(dm.group(1))
            y2 = now_yr if not dm.group(2).isdigit() else int(dm.group(2))
            if 1990 <= y1 <= now_yr + 1 and y2 >= y1:
                months = max(6, (y2 - y1) * 12)
                if "intern" in (exp.get("title") or "").lower():
                    months = min(months, 6)
                total_months += months

    est_yrs = explicit_yrs if explicit_yrs is not None else round(total_months / 12.0, 1)

    header_blob = (text or "")[:600].lower()
    if any(k in header_blob for k in ("staff engineer", "principal", "engineering manager", "tech lead", "head of", "director", "vp ")):
        return "lead", SENIORITY_CONFIG["lead"]["max_years"]
    if any(k in header_blob for k in ("senior ", "sr. ", "lead ")) or est_yrs >= 5:
        return "senior", SENIORITY_CONFIG["senior"]["max_years"]
    if est_yrs >= 2.5:
        return "mid", SENIORITY_CONFIG["mid"]["max_years"]
    if any(k in header_blob for k in ("intern", "student", "undergraduate", "fresh graduate")) or est_yrs < 1.0:
        return "intern", SENIORITY_CONFIG["intern"]["max_years"]
    return "junior", SENIORITY_CONFIG["junior"]["max_years"]


def _parse_experience_lines(lines: list[str]) -> list[dict[str, Any]]:
    if not lines:
        return []
    entries: list[dict[str, Any]] = []
    date_re = re.compile(
        r"((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}|\d{4})\s*[-–—to]+\s*((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{4}|\d{4}|Present|Current|Now)",
        re.I,
    )
    current: dict[str, Any] | None = None
    for ln in lines:
        is_bullet = ln.startswith(("•", "-", "–", "*", "▪", "◦"))
        dm = date_re.search(ln)
        if not is_bullet and (dm or ("|" in ln and len(ln) < 120) or (" at " in ln.lower() and len(ln) < 100)):
            if current:
                entries.append(current)
            period = dm.group(0).strip() if dm else ""
            cleaned = date_re.sub("", ln).strip(" |—–-,")
            parts = re.split(r"\s*[|—–@]\s*|\s+at\s+", cleaned, maxsplit=1)
            title = parts[0].strip() if parts else cleaned
            company = parts[1].strip() if len(parts) > 1 else ""
            current = {"title": title[:90], "company": company[:90], "period": period[:40], "stack": [], "highlights": []}
        elif current is not None:
            clean_b = ln.lstrip("•-–*▪◦ ").strip()
            if clean_b and len(current["highlights"]) < 5:
                current["highlights"].append(clean_b[:260])
                _, found_sk = _detect_skills(clean_b)
                for sk in found_sk:
                    if sk not in current["stack"]:
                        current["stack"].append(sk)
        else:
            # First line before any date range
            current = {"title": ln[:90], "company": "", "period": "", "stack": [], "highlights": []}
    if current:
        entries.append(current)
    return entries[:6]


def _parse_project_lines(lines: list[str]) -> list[dict[str, Any]]:
    if not lines:
        return []
    projects: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for ln in lines:
        is_bullet = ln.startswith(("•", "-", "–", "*", "▪", "◦"))
        if not is_bullet and len(ln) < 120:
            if current:
                projects.append(current)
            yr_m = re.search(r"\b(20\d{2})\b", ln)
            yr = yr_m.group(1) if yr_m else ""
            name = re.sub(r"\b20\d{2}\b", "", ln).strip(" |—–-,()")
            _, sk = _detect_skills(ln)
            slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:30] or f"proj_{len(projects)+1}"
            current = {"id": slug, "name": name[:110], "year": yr, "url": "", "stack": sk, "summary": ""}
        elif current is not None:
            clean = ln.lstrip("•-–*▪◦ ").strip()
            url_m = re.search(r"https?://[^\s]+", clean)
            if url_m and not current["url"]:
                current["url"] = url_m.group(0).rstrip(".,)")
            _, found_sk = _detect_skills(clean)
            for sk in found_sk:
                if sk not in current["stack"]:
                    current["stack"].append(sk)
            if clean:
                current["summary"] = (f"{current['summary']} {clean}".strip())[:320]
    if current:
        projects.append(current)
    return projects[:8]


def _parse_education_lines(lines: list[str]) -> list[dict[str, Any]]:
    if not lines:
        return []
    joined = " | ".join(lines[:6])
    degree = ""
    institution = ""
    period = ""
    yr_m = re.search(r"(20\d{2}|19\d{2})\s*[-–—to]+\s*(20\d{2}|Present|Expected\s+20\d{2})", joined, re.I)
    if yr_m:
        period = yr_m.group(0)
    for ln in lines[:6]:
        low = ln.lower()
        if not degree and any(k in low for k in ("b.sc", "bsc", "bachelor", "b.eng", "b.tech", "m.sc", "msc", "master", "mba", "ph.d", "phd", "diploma", "hnd", "associate degree", "computer science", "software engineering", "information technology")):
            degree = ln[:140]
        elif not institution and any(k in low for k in ("university", "institute", "college", "school", "academy", "polytechnic", "sliit", "mit", "stanford")):
            institution = ln[:140]
    if not degree and lines:
        degree = lines[0][:140]
    if not institution and len(lines) > 1:
        institution = lines[1][:140]
    return [{"degree": degree, "institution": institution, "period": period, "details": ""}]


def infer_preferences_from_candidate(cand: dict[str, Any], raw_text: str = "") -> tuple[dict[str, Any], list[str], str]:
    """
    Given a structured candidate dict, dynamically compute:
    - preferences (seniority, target_tracks, high_value_keywords, hard_rejects, locations)
    - suggested_sources (global + regional packs)
    - region_pack ('sri_lanka' | 'global')
    """
    skills_dict = cand.get("skills") or {}
    flat_skills: list[str] = []
    if isinstance(skills_dict, dict):
        for v in skills_dict.values():
            if isinstance(v, list):
                flat_skills.extend(str(x) for x in v)
    elif isinstance(skills_dict, list):
        flat_skills = [str(x) for x in skills_dict]

    for item in (cand.get("experience") or []) + (cand.get("projects") or []):
        for sk in (item.get("stack") or []):
            if sk not in flat_skills:
                flat_skills.append(str(sk))

    corpus = " ".join([
        cand.get("headline") or "",
        cand.get("summary") or "",
        " ".join(flat_skills),
        " ".join((e.get("title") or "") for e in (cand.get("experience") or [])),
        " ".join((p.get("name") or "") for p in (cand.get("projects") or [])),
        raw_text[:2500],
    ]).lower()

    # Score every track in TRACK_CATALOG against the candidate's actual background
    track_scores: list[tuple[int, dict[str, Any]]] = []
    for tr in TRACK_CATALOG:
        hits = sum(
            1 for trig in tr["triggers"]
            if re.search(rf"(?<![a-z0-9+#.]){re.escape(trig)}(?![a-z0-9+#.])", corpus)
        )
        if hits > 0:
            track_scores.append((hits, tr))
    track_scores.sort(key=lambda x: x[0], reverse=True)

    chosen_tracks = [tr["id"] for _, tr in track_scores[:3]] or ["fullstack_swe"]
    chosen_track_objs = [tr for _, tr in track_scores[:3]]

    # Build high-value keywords from candidate skills + top chosen track role titles
    hv_kws: list[str] = []
    for tr in chosen_track_objs:
        for kw in tr["keywords"]:
            if kw.lower() not in hv_kws:
                hv_kws.append(kw.lower())
    for sk in flat_skills[:25]:
        low_sk = sk.strip().lower()
        if len(low_sk) >= 2 and low_sk not in hv_kws:
            hv_kws.append(low_sk)

    seniority, max_yrs = _estimate_years_and_seniority(
        raw_text or f"{cand.get('headline', '')} {cand.get('summary', '')}",
        cand.get("experience") or [],
        cand.get("education") or [],
    )
    sen_cfg = SENIORITY_CONFIG.get(seniority, SENIORITY_CONFIG["junior"])

    # Build smart hard-reject title keywords, removing anything that conflicts with candidate's own tracks!
    reject_titles = list(sen_cfg["reject_titles"]) + list(BASE_UNRELATED_REJECTS)
    allow_exceptions: list[str] = []
    if "product_pm" in chosen_tracks:
        allow_exceptions.extend(["associate project manager", "associate product manager", "project manager", "product manager", "business analyst", "project coordinator"])
        if seniority in ("mid", "senior", "lead"):
            reject_titles = [k for k in reject_titles if k != "manager"]
    if "design_ux" in chosen_tracks:
        reject_titles = [k for k in reject_titles if "design" not in k]
    # Remove any reject keyword that appears in candidate's own headline or top skills
    cand_signals = (f"{cand.get('headline', '')} {' '.join(flat_skills)}").lower()
    reject_titles = [k for k in dict.fromkeys(reject_titles) if k.strip() and k.strip() not in cand_signals]

    # Location & regional source pack
    loc_text = f"{cand.get('location', '')} {cand.get('country', '')}".strip()
    _, detected_country, detected_tz, region_pack = _detect_location(loc_text or raw_text)
    if not cand.get("country") and detected_country:
        cand["country"] = detected_country
    if (not cand.get("timezone") or cand.get("timezone") == "UTC") and detected_tz:
        cand["timezone"] = detected_tz

    target_locations = ["Remote", "Worldwide"]
    if cand.get("location"):
        for part in [p.strip() for p in re.split(r"[,/|]", cand["location"]) if p.strip()]:
            if part not in target_locations:
                target_locations.insert(0, part)
    if cand.get("country") and cand["country"] not in target_locations:
        target_locations.insert(0, cand["country"])

    suggested_sources = list(GLOBAL_SOURCES)
    if region_pack == "sri_lanka":
        suggested_sources = list(SRI_LANKA_SOURCES) + suggested_sources

    prefs = {
        "seniority": seniority,
        "max_years_experience": max_yrs,
        "target_tracks": chosen_tracks,
        "target_locations": target_locations[:6],
        "remote_preference": "remote_or_local",
        "salary_expectation_local": "",
        "salary_expectation_remote": "",
        "high_value_keywords": hv_kws[:35],
        "hard_reject_title_keywords": reject_titles,
        "allow_title_exceptions": list(dict.fromkeys(allow_exceptions)),
        "hard_reject_body_patterns": list(sen_cfg["reject_body"]),
        "one_shot_companies_require_manual_confirm": ["google", "microsoft", "meta", "amazon", "apple"],
    }
    return prefs, suggested_sources, region_pack


def _parse_cv_heuristic(raw_text: str) -> dict[str, Any]:
    """Deterministic zero-API-key CV parser."""
    sections = _split_sections(raw_text)
    header_lines = sections.get("header") or []

    email_m = re.search(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", raw_text)
    phone_m = re.search(r"(\+?\d[\d\s\-().]{7,18}\d)", raw_text[:1200])
    links = _extract_links(raw_text)
    skills_cat, flat_skills = _detect_skills(raw_text)
    loc_label, country, tz, _ = _detect_location(raw_text)

    # Full name is usually the first short non-contact line in header
    full_name = ""
    headline = ""
    for ln in header_lines[:6]:
        if "@" in ln or "http" in ln.lower() or re.search(r"\d{5,}", ln):
            continue
        clean = re.sub(r"[|•·]+", " ", ln).strip()
        if not full_name and 2 <= len(clean.split()) <= 5 and len(clean) <= 50:
            full_name = clean
        elif full_name and not headline and 3 <= len(clean.split()) <= 16 and len(clean) <= 110:
            headline = clean
            break

    summary_lines = sections.get("summary") or []
    summary = " ".join(summary_lines)[:520].strip()

    experience = _parse_experience_lines(sections.get("experience") or [])
    projects = _parse_project_lines(sections.get("projects") or [])
    education = _parse_education_lines(sections.get("education") or [])
    certifications = [ln.lstrip("•-–* ").strip()[:140] for ln in (sections.get("certifications") or [])[:6]]
    languages = [ln.lstrip("•-–* ").strip()[:60] for ln in (sections.get("languages") or [])[:5]]

    if not headline:
        if experience and experience[0].get("title"):
            headline = experience[0]["title"]
        elif flat_skills:
            headline = f"Software & Technology Candidate · {', '.join(flat_skills[:4])}"

    if not summary:
        parts = []
        if education and education[0].get("degree"):
            parts.append(f"{education[0]['degree']} ({education[0].get('institution') or ''})".strip(" ()"))
        if experience and experience[0].get("title"):
            comp = f" at {experience[0]['company']}" if experience[0].get("company") else ""
            parts.append(f"experience as {experience[0]['title']}{comp}")
        if flat_skills:
            parts.append(f"skilled in {', '.join(flat_skills[:8])}")
        summary = "Candidate with " + "; ".join(parts) + "." if parts else ""

    return {
        "full_name": full_name,
        "headline": headline,
        "summary": summary,
        "location": loc_label,
        "country": country,
        "timezone": tz,
        "right_to_work": f"{country} (Local) / Remote Worldwide" if country else "Remote Worldwide",
        "availability": "Available immediately",
        "email": email_m.group(0).lower() if email_m else "",
        "phone": phone_m.group(1).strip() if phone_m else "",
        "github": links["github"],
        "linkedin": links["linkedin"],
        "portfolio": links["portfolio"],
        "skills": skills_cat,
        "education": education,
        "experience": experience,
        "projects": projects,
        "open_source": [],
        "certifications": certifications,
        "languages": languages,
    }


def _parse_cv_with_llm(raw_text: str) -> dict[str, Any] | None:
    """Use configured OpenAI-compatible LLM to extract a super-clean structured candidate JSON."""
    sys_prompt = (
        "You are a precise resume/CV parser. Extract ONLY facts explicitly present in the CV text. "
        "Never invent roles, dates, metrics, or links. Return valid JSON matching this schema:\n"
        "{\n"
        '  "full_name": "", "headline": "", "summary": "", "location": "", "country": "", "timezone": "IANA timezone",\n'
        '  "right_to_work": "", "availability": "", "email": "", "phone": "", "github": "", "linkedin": "", "portfolio": "",\n'
        '  "skills": {"CategoryName": ["Skill1", "Skill2"]},\n'
        '  "education": [{"degree": "", "institution": "", "period": "", "details": ""}],\n'
        '  "experience": [{"title": "", "company": "", "period": "", "stack": [], "highlights": []}],\n'
        '  "projects": [{"id": "slug", "name": "", "year": "", "url": "", "stack": [], "summary": ""}],\n'
        '  "open_source": [{"org": "", "repo": "", "ref": "", "url": "", "stack": [], "summary": ""}],\n'
        '  "certifications": [], "languages": []\n'
        "}"
    )
    res = chat_json(sys_prompt, f"CV TEXT:\n{raw_text[:14000]}")
    if not res or not isinstance(res, dict):
        return None
    if not res.get("full_name") and not res.get("email") and not res.get("experience"):
        return None
    return res


def parse_cv(raw_text: str | None = None, file_bytes: bytes | None = None, filename: str = "") -> dict[str, Any]:
    """
    Main onboarding entrypoint:
    Accepts raw text OR uploaded file bytes (.pdf, .docx, .txt, .md),
    extracts candidate profile, and auto-adapts preferences, sources, and timezone.
    """
    text = (raw_text or "").strip()
    if file_bytes:
        text = extract_text_from_bytes(file_bytes, filename=filename)
    if not text or len(text) < 40:
        raise ValueError("Could not extract enough readable text from the CV. Please upload a text-based PDF/DOCX or paste your CV text.")

    warnings: list[str] = []
    parser_engine = "local_heuristic"
    cand = _parse_cv_heuristic(text)

    if is_llm_configured():
        llm_cand = _parse_cv_with_llm(text)
        if llm_cand:
            parser_engine = "llm_enhanced"
            # Merge LLM output cleanly, preserving regex-detected links/email/phone if LLM missed them
            merged = dict(cand)
            for k, v in llm_cand.items():
                if v:
                    merged[k] = v
            cand = merged

    prefs, suggested_sources, region_pack = infer_preferences_from_candidate(cand, raw_text=text)

    if not cand.get("full_name"):
        warnings.append("Full name could not be auto-detected — please enter it below.")
    if not cand.get("email"):
        warnings.append("Email address not found in CV — please enter it below.")
    if not cand.get("experience") and not cand.get("projects"):
        warnings.append("No experience or project blocks were auto-split — review or add them so tailored CVs shine.")

    profile = {
        "configured": True,
        "candidate": cand,
        "preferences": prefs,
    }
    return {
        "ok": True,
        "parser_engine": parser_engine,
        "profile": profile,
        "suggested_sources": suggested_sources,
        "suggested_timezone": cand.get("timezone") or "UTC",
        "region_pack": region_pack,
        "extracted_text_preview": text[:1200],
        "warnings": warnings,
    }


def save_profile(profile: dict[str, Any], path: Path = PROFILE_PATH) -> dict[str, Any]:
    data = dict(profile)
    data["configured"] = True
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return data


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Parse any CV (PDF/DOCX/TXT) and auto-configure Job Hunter Universal.")
    ap.add_argument("cv_path", help="Path to your CV (.pdf, .docx, .txt, or .md)")
    ap.add_argument("--save", action="store_true", help="Write extracted profile directly to profile.json and update settings")
    args = ap.parse_args()

    p = Path(args.cv_path)
    if not p.exists():
        raise SystemExit(f"File not found: {p}")

    result = parse_cv(file_bytes=p.read_bytes(), filename=p.name)
    if args.save:
        from db import init_db, save_settings
        init_db()
        save_profile(result["profile"])
        save_settings({
            "enabled_sources": result["suggested_sources"],
            "schedule": {
                "enabled": False,
                "days": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
                "time": "08:30",
                "timezone": result["suggested_timezone"],
            },
        })
        print(f"Saved universal profile for {result['profile']['candidate'].get('full_name') or 'Candidate'} to {PROFILE_PATH}")
    print(json.dumps(result, indent=2, ensure_ascii=False))
