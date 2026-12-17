# Universal Job-Hunter Agent Playbook

Run this workflow on demand or on a recurring schedule (e.g., daily morning + evening) for **any candidate** whose CV has been onboarded into `profile.json`.

---

## Step 0: Check Status & Onboarding
```bash
python agent_cli.py status
```
- If `configured` is `false`, onboard the user's CV first:
  ```bash
  python agent_cli.py onboard path/to/resume.pdf --apply
  ```
- Review `automation.mode` (`paused` | `draft_only` | `automatic`), `sent_today` vs `daily_send_cap`, and `recent_email_events` (flag any new recruiter replies or interview invites immediately!).

---

## Step 1: Sync Replies & Collect Fresh Vacancies
```bash
python agent_cli.py sync-replies
python agent_cli.py collect --max-details 25
```
- Optionally supplement with 1–2 web searches targeting the user's exact `target_tracks`, `seniority`, and `target_locations` from `profile.json`, and import strong matches with:
  ```bash
  python agent_cli.py import-url "https://..." --title "Role" --company "Company" --location "Remote"
  ```

---

## Step 2: Deep-Review Candidates Against `profile.json`
1. Run the fast deterministic pass first:
   ```bash
   python agent_cli.py review --limit 35
   ```
2. Inspect the top `shortlisted` (and any borderline `new`) jobs:
   ```bash
   python agent_cli.py queue --status shortlisted --limit 15
   python agent_cli.py inspect <job_id>
   ```
3. Using the candidate's real `profile.json` (never hardcoded assumptions!):
   - **Reject** (`agent_cli.py decide <id> --status rejected --reason "..."`) if experience requirements exceed `preferences.max_years_experience`, location/work authorization conflicts with `candidate.right_to_work`, or the role is outside the candidate's tracks.
   - **Skip** (`agent_cli.py decide <id> --status skipped --reason "..."`) if the posting is expired, requires a personal intro video, or explicitly prohibits AI-assisted applications (e.g., Canonical).
   - **Shortlist / Refine Score** (`agent_cli.py decide <id> --status shortlisted --score <0-10> --reason "..."`) for genuine matches.

---

## Step 3: Build Tailored 1-Page ATS PDF CVs
For each strong match (`score >= shortlist_score`, max 5–10 per run):
```bash
python agent_cli.py build-cv <job_id> --headline "Role Title · Top Matching Skills" --summary "2-sentence factual summary grounded strictly in profile.json"
```
- Confirm `"ok": true` and `"pages": 1`. Never attach a multi-page or unverified PDF.

---

## Step 4: Dispatch Safely by Channel
Check `channel`, `email_verified`, `protected_company`, and `automation.mode` from `inspect <job_id>`:

### A. Verified Direct-Email Roles (`channel == "direct_email"` and `email_verified == true`)
- Write a crisp, human-sounding cover email (120–170 words, zero em-dashes, zero invented facts, grounded strictly in `profile.json`) to a temporary file or let `agent_cli.py` generate it.
- If `mode == "automatic"` and `paused == false` and `score >= min_llm_score` and the user has authorized unattended sending:
  - Test first with `python agent_cli.py send <job_id> --dry-run`
  - Send once with `python agent_cli.py send <job_id> --body-file tmp/email_<id>.txt`
- Otherwise (default safe mode / `draft_only`):
  - Run `python agent_cli.py draft-email <job_id> --body-file tmp/email_<id>.txt`

### B. Portal / CAPTCHA / Protected-Company Roles
- **Never bypass CAPTCHAs, anti-bot challenges, or login walls.**
- **Never auto-submit to protected companies.**
- When the user is present and ready to submit portal jobs:
  ```bash
  python agent_cli.py prefill <job_id>
  ```
  This opens the persistent Chrome window, fills standard fields from `profile.json`, attaches the verified 1-page PDF, and stops before Submit so the user reviews and clicks Submit. Once submitted, mark applied:
  ```bash
  python agent_cli.py decide <job_id> --status applied --reason "Submitted via portal"
  ```

---

## Step 5: Report a Concise Summary to the User
Always report in 4 crisp sections:
1. **Recruiter Replies / Interviews** (if any new IMAP events arrived)
2. **Sent Applications** (Company, Role, Fit Score, Channel/Target, Tailored PDF path — confirmed sends only!)
3. **Ready for 1-Click Review / Drafts** (Portal/CAPTCHA/Protected/Draft-only items waiting on the user)
4. **Filtered / Skipped Summary** (counts + top reasons so the user can tune rules if needed)
