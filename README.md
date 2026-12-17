# Job Hunter Universal

A local-first, privacy-respecting **Job Discovery, Tailored 1-Page ATS CV Generator, and Application Autopilot** that automatically adapts to **any user's CV**.

Drop in your resume (`.pdf`, `.docx`, `.txt`, or `.md`) and the entire pipeline reconfigures itself around your background:
- **Automatic Profile & Skill Extraction**: Parses your contact info, experience, projects, education, skills, links, location, and timezone (works **100% offline with zero API keys**, and optionally upgrades with OpenAI, OpenRouter, Gemini, or local Ollama).
- **Dynamic Role Matching & Seniority Gates**: Automatically detects your seniority (`intern`, `junior`, `mid`, `senior`, `lead`), target tracks, high-value keywords, location/remote preferences, and hard-reject filters.
- **Tailored 1-Page ATS PDF Generator**: Builds a clean, verified 1-page HTML-to-PDF resume for each vacancy, automatically ranking your most relevant experience, projects, and skills for that specific role.
- **Multi-Source Discovery + Regional Packs**: Scans global open feeds (**Ashby, Greenhouse, Lever, Himalayas, Remotive, HN Who's Hiring**) plus optional regional packs (e.g., **Sri Lanka**: ITPro.lk, TopJobs.lk, Rekiya) and manual URL imports.
- **Human-in-the-Loop Safety**:
  - Direct-email roles can be drafted or auto-sent via your own SMTP/IMAP account (Gmail App Password or custom provider) with daily send caps, company cooldowns, cross-board deduplication, and reply/interview/bounce tracking.
  - Portal / CAPTCHA / protected-company roles are routed to **1-Click Chrome Pre-fill**, which fills standard fields in a visible persistent Chrome window and **always stops before Submit** (zero CAPTCHA bypassing).

---

## Quick Start (3 Commands)

### Prerequisites
- **Python 3.11+**
- **Node.js 18+** (to build the web dashboard once)
- **Google Chrome, Chromium, or Microsoft Edge** (used for 1-page PDF rendering & optional Chrome pre-fill)

### 1. Clone & install dependencies
```bash
git clone https://github.com/tharusha-nayanajith/job-hunter-universal.git
cd job-hunter-universal
pip install -r requirements.txt
```

### 2. Build the Web UI & start the local server
**Windows (PowerShell):**
```powershell
.\start.ps1
```
**macOS / Linux:**
```bash
chmod +x start.sh
./start.sh
```
Open **http://127.0.0.1:8787** in your browser.

### 3. Upload your CV
On first launch, drop your **PDF / DOCX / TXT** resume into the **CV Onboarding** screen (or run the CLI below):
```bash
python cv_parser.py path/to/your_resume.pdf --save
```
Review your auto-detected skills, seniority, tracks, keywords, and regional sources, click **Save & Activate Profile**, and preview your generated 1-page ATS CV immediately.

---

## Optional Configuration (`.env`)

Copy `.env.example` to `.env` if you want direct email sending or optional LLM enhancement:

```env
# Optional: Gmail App Password (or custom SMTP/IMAP) for direct email applications & reply tracking
GMAIL_USER=you@gmail.com
GMAIL_APP_PASSWORD=xxxx xxxx xxxx xxxx

# Optional: Any OpenAI-compatible LLM (OpenAI, OpenRouter, Gemini compat, or local Ollama)
# Leave blank to run 100% offline using the built-in local CV parser & scorer
LLM_API_KEY=
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=gpt-4o-mini
```

You can also configure Gmail SMTP/IMAP directly inside the Web UI under **Sources**.

---

## Project Layout

| File / Folder | Purpose |
|---|---|
| `cv_parser.py` | Universal PDF / DOCX / TXT CV parser & automatic preference/source adapter |
| `build_cv.py` + `templates/universal_cv.html` | Dynamic 1-page ATS PDF CV renderer with automatic page-fit tightening |
| `collect.py` + `rekiya.py` | Multi-source job collector + profile-driven pre-scorer + manual URL importer |
| `autopilot.py` | Deep fit scorer, factual cover-email builder, CV generator, and SSE run engine |
| `email_transport.py` + `email_resolver.py` | Idempotent SMTP/IMAP sender, write-ahead dedupe, and reply/interview/bounce sync |
| `prefill_browser.py` | Persistent visible Chrome pre-fill worker (always human-submit-only) |
| `server.py` | FastAPI backend, onboarding API, SSE stream, and static SPA server |
| `web/` | Porcelain React + TypeScript + Vite dashboard |

---

## Running Tests

```bash
# Backend universal CV parsing, scoring, PDF generation, API & PII-leak guardrails
pytest -v

# Frontend TypeScript build & UI tests
cd web && npm test && npm run build
```

## Privacy & Local-First Guarantee
Your `profile.json`, `jobs.db`, `.env`, `generated_cvs/`, and `chrome_profile/` are gitignored and stay **100% on your machine**. Nothing is uploaded to third-party servers unless you explicitly configure an external `LLM_API_KEY` or email account.

## License
MIT
