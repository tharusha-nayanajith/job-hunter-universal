export type Mode = 'paused' | 'draft_only' | 'automatic'
export type State =
  | 'unconfigured'
  | 'draft_mode'
  | 'scheduled'
  | 'running'
  | 'paused'
  | 'daily_limit_reached'
  | 'connection_blocked'
export type Tab = 'all' | 'auto_sent' | 'replies' | 'assist' | 'review' | 'rejected'
export type Channel = 'direct_email' | 'open_ats' | 'captcha_portal' | 'manual_one_shot' | 'unknown'
export interface Pilot {
  mode: Mode
  paused: boolean
  state: State
  running: boolean
  active_run: Run | number | null
  next_scheduled_run: string | null
  last_run_at: string | null
  smtp_connected: boolean
  smtp_account: string
}
export interface Overview {
  autopilot: Pilot
  recent_activity: Job[]
  kpis: {
    auto_sent_today: number
    auto_sent_email_today: number
    auto_sent_ats_today: number
    daily_cap: number
    needs_assist: number
    replies_count: number
    interviews_count: number
    filtered_today: number
    top_reject_reason: string
    total_jobs: number
  }
}
export interface JobSummary {
  id: number
  company: string
  title: string
  location: string
  source: string
  url: string
  apply_type: string
  apply_target: string
  channel: Channel
  captcha_gated: boolean
  company_domain: string
  protected_company: boolean
  pre_score: number | null
  llm_score: number | null
  track: string
  status:
    | 'new'
    | 'shortlisted'
    | 'drafted'
    | 'needs_review'
    | 'applied'
    | 'replied'
    | 'interview'
    | 'bounced'
    | 'rejected'
    | 'skipped'
  reject_reason: string
  notes: string
  has_cv: boolean
  cv_pages: number
  submitted_at: string | null
  first_seen_at: string
  updated_at: string
  latest_email_status: string
  latest_reply_snippet: string
  prefill_available: boolean
  prefill_mode: 'fill' | 'open_only' | 'unavailable'
  prefill_reason: string
  email_verified: boolean
  vacancy_group_id: number | null
  duplicate_of: number | null
}
export type Job = JobSummary
export interface PrefillRequest {
  request_id: string
  attach_cv: boolean
}
export type PrefillStatus = 'ready_for_review' | 'needs_user' | 'opened_only'
export type PrefillAdapter = 'itpro_inline' | 'rooster' | 'xpress' | 'ashby' | 'company' | 'generic'
export type PrefillGate =
  | 'login'
  | 'captcha'
  | 'otp'
  | 'protected_company'
  | 'consent'
  | 'screening_questions'
  | 'unknown_form'
  | 'unsupported_automation'
  | 'upload_required'
  | 'submit'
export interface PrefillResponse {
  ok: true
  job_id: number
  request_id: string
  status: PrefillStatus
  adapter: PrefillAdapter
  browser_open: boolean
  destination_host: string
  filled_fields: string[]
  unfilled_fields: string[]
  cv_attached: boolean
  cv_filename: string
  gates: PrefillGate[]
  submitted: false
  message: string
}
export interface PrefillError {
  ok: false
  code: string
  error: string
  job_id: number
}
export interface ImportJobRequest {
  url: string
  title?: string
  company?: string
  location?: string
  notes?: string
}
export interface Jobs {
  items: Job[]
  total: number
  counts: Record<Tab, number>
}
export interface Detail extends Job {
  description: string
  ocr_text: string
  cv_url: string
  cv_filename: string
  cv_size_bytes: number
  apply_subject_hint: string
  email_preview: {
    mode: string
    from_email: string
    to_email: string
    subject: string
    body_text: string
    attachment_name: string
    status: string
    sent_at: string | null
    message_id: string | null
    gmail_thread_id: string | null
    error_text: string
  } | null
  timeline: { stage: string; label: string; timestamp: string; outcome: string; detail: string }[]
  email_events: {
    id: number
    event_type: string
    from_email: string
    subject: string
    snippet: string
    received_at: string
  }[]
}
export interface Connection {
  id: string
  name: string
  account: string
  status: string
  can_draft: boolean
  can_send: boolean
  can_sync_replies: boolean
  last_verified_at: string | null
  last_error: string
}
export interface SourceRow {
  region: 'global' | 'sri_lanka'
  id: string
  name: string
  enabled: boolean
  health: string
  last_scan_at: string | null
  new_today: number
  total_jobs: number
  qualified_jobs: number
  direct_email_jobs: number
  applied_jobs: number
  last_error: string
  discovery_mode: 'api' | 'authorized_feed' | 'manual_import'
  can_scan: boolean
  search_url?: string
  children: (Source | string)[]
}
export type Source = SourceRow
export interface Sources {
  connections: Connection[]
  sources: Source[]
}
export interface Matching {
  seniority: 'intern' | 'junior' | 'mid' | 'senior' | 'lead'
  max_years_experience: number
  target_tracks: string[]
  target_locations: string[]
  high_value_keywords: string[]
  hard_reject_title_keywords: string[]
}
export interface Rules extends Matching {
  mode: Mode
  paused: boolean
  min_llm_score: number
  shortlist_score: number
  daily_send_cap: number
  used_today: number
  min_spacing_minutes: number
  send_window_start: string
  send_window_end: string
  company_cooldown_days: number
  protected_companies: string[]
  schedule: {
    enabled: boolean
    days: string[]
    time: string
    timezone: string
    next_run_at: string | null
  }
  enabled_sources: string[]
  allow_title_exceptions: string[]
  hard_reject_body_patterns: string[]
  salary_expectation_local: string
  salary_expectation_remote: string
  version: number
}
export interface Run {
  id: number
  run_type: string
  status: string
  started_at: string
  finished_at: string | null
  stage: string
  trigger: string
  source: string | null
  stats: Record<string, number>
  error_text: string
}
export interface RunLog {
  id: number
  timestamp: string
  stage: string
  source: string
  job_id: number | null
  job_label: string
  message: string
  outcome: string
}
export type RunDetail = Run & { events: RunLog[] }
export interface RunStart {
  run_id: number
  status: string
}
export type Json = null | string | number | boolean | Json[] | { [key: string]: Json }
export type Profile = Record<string, Json>

export interface OnboardingStatus {
  configured: boolean
  candidate_name: string
  llm_configured: boolean
  tracks: string[]
  enabled_sources: string[]
  timezone: string
}
export interface ParsedCV {
  profile: { candidate: Profile; preferences: Matching }
  suggested_sources: string[]
  suggested_timezone: string
  warnings: string[]
}
