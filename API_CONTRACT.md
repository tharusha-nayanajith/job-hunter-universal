# Job Hunter Universal — API Contract (`http://127.0.0.1:8787`)

## Universal CV Onboarding Endpoints (NEW)

### `GET /api/onboarding/status`
Returns whether the user has imported/configured their CV profile yet:
```json
{
  "configured": false,
  "candidate_name": "",
  "headline": "",
  "location": "",
  "seniority": "junior",
  "tracks": ["fullstack_swe"],
  "skills_count": 0,
  "llm_configured": false,
  "enabled_sources": ["ashby", "greenhouse", "lever", "himalayas", "remotive", "hn_hiring"],
  "timezone": "UTC"
}
```

### `POST /api/onboarding/parse-cv`
Parses any uploaded CV (`.pdf`, `.docx`, `.txt`, `.md`) or pasted plain text and auto-adapts tracks, keywords, seniority gates, reject filters, timezone, and regional sources — **without overwriting `profile.json` yet** so the user can review and edit before saving.
- **Accepts**:
  - `multipart/form-data` with field `file` (uploaded CV file) and/or `raw_text`
  - OR `application/json` with `{ "raw_text": "...", "filename": "cv.txt" }`
- **Returns**:
```json
{
  "ok": true,
  "parser_engine": "local_heuristic | llm_enhanced",
  "profile": {
    "configured": true,
    "candidate": {
      "full_name": "Alex Rivera",
      "headline": "...",
      "summary": "...",
      "location": "Austin, United States",
      "country": "United States",
      "timezone": "America/Chicago",
      "right_to_work": "...",
      "availability": "Available immediately",
      "email": "alex@example.com",
      "phone": "+1 555-0100",
      "github": "https://github.com/...",
      "linkedin": "https://linkedin.com/in/...",
      "portfolio": "https://...",
      "skills": { "Languages": ["Python", "TypeScript"] },
      "education": [{ "degree": "...", "institution": "...", "period": "...", "details": "" }],
      "experience": [{ "title": "...", "company": "...", "period": "...", "stack": [], "highlights": [] }],
      "projects": [{ "id": "...", "name": "...", "year": "2025", "url": "", "stack": [], "summary": "" }],
      "open_source": [],
      "certifications": [],
      "languages": []
    },
    "preferences": {
      "seniority": "intern | junior | mid | senior | lead",
      "max_years_experience": 3,
      "target_tracks": ["fullstack_swe", "applied_ai"],
      "target_locations": ["Austin", "United States", "Remote", "Worldwide"],
      "remote_preference": "remote_or_local",
      "salary_expectation_local": "",
      "salary_expectation_remote": "",
      "high_value_keywords": ["..."],
      "hard_reject_title_keywords": ["..."],
      "allow_title_exceptions": ["..."],
      "hard_reject_body_patterns": ["..."],
      "one_shot_companies_require_manual_confirm": ["google", "microsoft", "meta", "amazon", "apple"]
    }
  },
  "suggested_sources": ["ashby", "greenhouse", "lever", "himalayas", "remotive", "hn_hiring"],
  "suggested_timezone": "America/Chicago",
  "region_pack": "global | sri_lanka",
  "extracted_text_preview": "...",
  "warnings": []
}
```

### `POST /api/onboarding/apply`
Persists the reviewed universal profile + adapted sources + timezone into `profile.json` and SQLite `settings`.
- **Body**:
```json
{
  "candidate": { "...": "..." },
  "preferences": { "...": "..." },
  "enabled_sources": ["ashby", "greenhouse", "..."],
  "timezone": "America/Chicago"
}
```
- **Returns**: `{ "ok": true, "status": <OnboardingStatus>, "profile": <Profile> }`

### `GET /api/profile/sample-cv`
Renders and streams a live 1-page ATS PDF preview (`application/pdf`, `inline`) built strictly from the user's saved `profile.json`.

## Core Autopilot Endpoints (Universalized)
- `GET /api/health` -> `{ "ok": true, "service": "job-hunter-universal" }`
- `GET /api/overview`
- `GET /api/jobs`, `GET /api/jobs/{id}`, `POST /api/jobs/import`, `POST /api/jobs/{id}/generate-cv`, `GET /api/jobs/{id}/cv.pdf`, `POST /api/jobs/{id}/send`, `POST /api/jobs/{id}/prefill`, `POST /api/jobs/{id}/mark-applied`, `POST /api/jobs/{id}/skip`
- `GET /api/sources` — each source now includes `"region": "global" | "sri_lanka"`
- `POST /api/connections/smtp/configure`, `POST /api/connections/smtp/test`, `POST /api/emails/sync-replies`
- `GET /api/rules`, `PUT /api/rules` — now also exposes `seniority`, `max_years_experience`, `target_locations`, `salary_expectation_local`, `salary_expectation_remote`
- `GET /api/profile`, `PUT /api/profile`
- `GET /api/runs`, `GET /api/runs/{id}`, `POST /api/runs`, `POST /api/runs/{id}/cancel`, `GET /api/stream` (SSE)
