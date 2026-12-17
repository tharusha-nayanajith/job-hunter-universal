import { type ReactNode, useEffect } from 'react'
import * as Dialog from '@radix-ui/react-dialog'
import { Link } from 'react-router-dom'
import {
  AlertCircle,
  ArrowUpRight,
  Check,
  ChevronRight,
  CircleCheck,
  CircleHelp,
  Inbox,
  LoaderCircle,
  X,
} from 'lucide-react'
import type { Job } from './types'

export function label(s: string) {
  return (s || '').replaceAll('_', ' ').replace(/^./, (s) => s.toUpperCase())
}
export function stamp(s?: string | null, timeOnly = false) {
  if (!s) return '—'
  const d = new Date(s)
  if (!Number.isFinite(+d)) return '—'
  return d.toLocaleString('en-US', {
    month: timeOnly ? undefined : 'short',
    day: timeOnly ? undefined : 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    second: timeOnly ? '2-digit' : undefined,
  })
}
export function relative(s: string) {
  const minutes = Math.floor((Date.now() - Date.parse(s)) / 60000)
  if (minutes < 1) return 'Just now'
  if (minutes < 60) return minutes + 'm ago'
  if (minutes < 1440) return Math.floor(minutes / 60) + 'h ago'
  return s ? new Date(s).toLocaleDateString('en-US', { month: 'short', day: 'numeric' }) : '—'
}
export const channels = {
  direct_email: 'Direct email',
  open_ats: 'Open ATS',
  captcha_portal: 'Portal',
  manual_one_shot: 'Manual',
  unknown: 'Unknown',
}
export const tracks: Record<string, string> = {
  applied_ai: 'Applied AI',
  fullstack_swe: 'Full-stack engineering',
  backend_swe: 'Backend & systems engineering',
  frontend_swe: 'Frontend engineering',
  mobile_dev: 'Mobile development',
  data_analytics: 'Data engineering & analytics',
  devops_cloud: 'DevOps & cloud',
  qa_automation: 'QA & test automation',
  product_pm: 'Product & project management',
  design_ux: 'Product & UX design',
  ai_workflow: 'AI workflow',
  swe_opensource: 'Software & open source',
  associate_pm: 'Associate PM',
  ai_video_content: 'AI video content',
  swe_junior_intern: 'Junior software & internships',
}
export function useKeys(handler: (e: KeyboardEvent) => void) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || document.querySelector('[role=dialog]')) return
      if (
        (e.target as HTMLElement)?.closest('input,select,textarea,[contenteditable=true]') &&
        e.key !== 'Escape' &&
        !(e.metaKey || e.ctrlKey)
      )
        return
      handler(e)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [handler])
}
export function Modal({
  title,
  children,
  close,
}: {
  title: string
  children: ReactNode
  close: () => void
}) {
  return (
    <Dialog.Root open onOpenChange={(v) => !v && close()}>
      <Dialog.Portal>
        <Dialog.Overlay className="veil" />
        <Dialog.Content aria-describedby={undefined} className="modal">
          <div className="row justify-between mb-4">
            <Dialog.Title>{title}</Dialog.Title>
            <Dialog.Close className="icon" aria-label="Close">
              <X />
            </Dialog.Close>
          </div>
          {children}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <Inbox size={25} />
      <strong>{title}</strong>
      {children}
    </div>
  )
}
export function Pending({ query }: { query: { error: Error | null; refetch: () => unknown } }) {
  return query.error ? (
    <div className="empty" role="alert">
      <AlertCircle size={21} />
      <strong>Couldn’t load this view</strong>
      <p>{query.error.message}</p>
      <button className="btn" onClick={() => query.refetch()}>
        Try again
      </button>
    </div>
  ) : (
    <div className="empty" role="status">
      <LoaderCircle className="spin" />
      Loading…
    </div>
  )
}
const tones: Record<string, string> = {
  succeeded: 'good',
  ok: 'good',
  applied: 'good',
  sent: 'good',
  connected: 'good',
  healthy: 'good',
  completed: 'good',
  success: 'good',
  scheduled: 'good',
  enabled: 'good',
  submitted: 'good',
  needs_assist: 'warn',
  needs_review: 'warn',
  warning: 'warn',
  degraded: 'warn',
  daily_limit_reached: 'warn',
  unconfigured: 'warn',
  replied: 'blue',
  interview: 'blue',
  running: 'blue',
  human_reply: 'blue',
  started: 'blue',
  bounced: 'bad',
  bounce: 'bad',
  failed: 'bad',
  error: 'bad',
  connection_blocked: 'bad',
  blocked: 'bad',
  unhealthy: 'bad',
  rejected: 'neutral',
  skipped: 'neutral',
  filtered: 'neutral',
}
export function Pill({ value, text }: { value: string; text?: string }) {
  return (
    <span className={'pill ' + (tones[value] || '')}>
      {value === 'applied' || value === 'completed' ? <Check size={12} /> : <i />}
      {text || label(value)}
    </span>
  )
}
export function jobStatus(j: Job) {
  if (['rejected', 'skipped'].includes(j.status)) return 'filtered'
  if (['applied', 'bounced', 'replied', 'interview'].includes(j.status)) return j.status
  if (j.latest_email_status === 'failed') return 'failed'
  if (j.status === 'needs_review') return 'needs_assist'
  return j.captcha_gated || ['captcha_portal', 'manual_one_shot'].includes(j.channel)
    ? 'needs_assist'
    : j.status
}
export function JobPill({ job }: { job: Job }) {
  const s = jobStatus(job)
  return (
    <Pill
      value={s}
      text={
        (
          {
            applied: 'Submitted',
            needs_assist: 'Needs assist',
            drafted: 'Draft',
            needs_review: 'Review',
            replied: 'Reply',
          } as Record<string, string>
        )[s]
      }
    />
  )
}
export function EmailVerification({ job }: { job: Job }) {
  if (job.channel !== 'direct_email') return null
  const Icon = job.email_verified ? CircleCheck : CircleHelp
  return (
    <span className={'verification' + (job.email_verified ? ' verified' : '')}>
      <Icon size={13} />
      {job.email_verified ? 'Verified email' : 'Unverified email'}
    </span>
  )
}
export function DuplicateLink({ job }: { job: Job }) {
  if (job.duplicate_of == null) return null
  return (
    <Link
      className="duplicate"
      to={'/applications?job=' + job.duplicate_of}
      onClick={(event) => event.stopPropagation()}
    >
      Duplicate of #{job.duplicate_of} <ArrowUpRight size={12} />
    </Link>
  )
}
export function Monogram({ name }: { name: string }) {
  const words = (name?.trim() || '?').split(/\s+/)
  const n = words[0].charCodeAt(0) || 0
  return (
    <span aria-hidden className={'monogram tint' + (n % 5)}>
      {(words[0][0] + (words[1]?.[0]?.match(/[a-z]/i)?.[0] || '')).toUpperCase()}
    </span>
  )
}
export function Score({ job }: { job: Job }) {
  const n = job.llm_score ?? job.pre_score
  return (
    <span className="score" title={job.llm_score == null ? 'Preliminary score' : 'Fit score'}>
      {n == null ? (
        '—'
      ) : (
        <>
          {Number(n).toFixed(1)}
          <span>/10</span>
        </>
      )}
    </span>
  )
}
export function Fold({ title, children }: { title: string; children: ReactNode }) {
  return (
    <details>
      <summary>
        <ChevronRight />
        {title}
      </summary>
      {children}
    </details>
  )
}
export function webUrl(s?: string) {
  return s && /^https?:\/\//i.test(s) ? s : undefined
}
