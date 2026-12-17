import { Link, useNavigate } from 'react-router-dom'
import {
  ArrowUpRight,
  CalendarClock,
  CircleAlert,
  FileUp,
  Filter,
  Hand,
  MailOpen,
  Pause,
  Play,
  Radio,
  Send,
  SquarePen,
} from 'lucide-react'
import type { Overview, Pilot, RunStart } from './types'
import { request, useAction, useOnboarding } from './api'
import { stamp } from './ui'

const labels = {
  scheduled: ['Autopilot enabled', 'Enabled'],
  running: ['Autopilot running', 'Running'],
  paused: ['Autopilot paused', 'Paused'],
  draft_mode: ['Draft mode', 'Draft mode'],
  connection_blocked: ['Email sending unavailable', 'Email blocked'],
  daily_limit_reached: ['Daily limit reached', 'Daily limit'],
  unconfigured: ['Set up autopilot', 'Setup needed'],
}
export function pilotLabel(p: Pilot, short = false) {
  const s = p.paused ? 'paused' : p.state
  return labels[s]?.[short ? 1 : 0] || 'Autopilot'
}
export function PauseControl({ pilot, small = false }: { pilot: Pilot; small?: boolean }) {
  const paused = pilot.paused || pilot.state === 'paused' || pilot.mode === 'paused'
  const action = useAction(
    async () => {
      const result = await request<{ mode?: string }>(
        'autopilot/' + (paused ? 'resume' : 'pause'),
        'POST',
      )
      if (paused && result.mode === 'paused')
        return request('rules', 'PUT', { mode: 'draft_only', paused: false })
      return result
    },
    paused
      ? pilot.mode === 'paused'
        ? 'Resumed in draft mode'
        : 'Autopilot resumed'
      : 'Autopilot paused',
    ['overview', 'rules'],
  )
  return (
    <button
      className={'btn ' + (paused ? 'primary ' : '') + (small ? 'small' : '')}
      disabled={action.isPending}
      onClick={() => action.mutate()}
    >
      {paused ? <Play /> : <Pause />}
      {paused ? 'Resume' : 'Pause'}
      {!small && <span className="wide">autopilot</span>}
    </button>
  )
}
export function RunButton({ pilot }: { pilot?: Pilot }) {
  const navigate = useNavigate()
  const start = useAction(
    () => request<RunStart>('runs', 'POST', { run_type: 'full_cycle' }),
    (r) => navigate('/runs?id=' + r.run_id),
  )
  return (
    <button
      className="btn primary"
      disabled={!pilot || pilot.running || start.isPending}
      onClick={() => start.mutate()}
    >
      <Play />
      {start.isPending ? 'Starting…' : pilot?.running ? 'Running' : 'Run now'}
    </button>
  )
}
export function Autopilot({ data }: { data: Overview }) {
  const { data: onboarding } = useOnboarding()
  const { autopilot: p, kpis: k } = data
  const state = p.paused ? 'paused' : p.state
  const Icon =
    state === 'paused'
      ? Pause
      : state === 'draft_mode'
        ? SquarePen
        : state === 'connection_blocked'
          ? CircleAlert
          : Radio
  const id = typeof p.active_run === 'object' ? p.active_run?.id : p.active_run
  const stats = [
    {
      name: 'Auto-sent today',
      n: k.auto_sent_today,
      tab: 'auto_sent&date_range=today',
      hint: '',
      Icon: Send,
    },
    {
      name: 'Needs assistance',
      n: k.needs_assist,
      tab: 'assist',
      hint: '1-click assist',
      Icon: Hand,
    },
    {
      name: 'Replies',
      n: k.replies_count,
      tab: 'replies',
      hint: k.interviews_count + ' interview' + (k.interviews_count === 1 ? '' : 's'),
      Icon: MailOpen,
    },
    {
      name: 'Filtered today',
      n: k.filtered_today,
      tab: 'rejected&date_range=today',
      hint: k.top_reject_reason || 'View reasons',
      Icon: Filter,
    },
  ]
  return (
    <section className="summary">
      {onboarding?.configured === false && (
        <div className="first-run row">
          <div className="mr-auto">
            <strong>Set up your profile</strong>
            <p className="muted">Use your CV to suggest roles, keywords and job sources.</p>
          </div>
          <Link className="btn primary" to="/onboarding">
            <FileUp />
            Import CV
          </Link>
        </div>
      )}
      <div className="pilot">
        <div className={'signal ' + state}>
          <Icon size={22} />
        </div>
        <div className="min-w-0">
          <h1>{pilotLabel(p)}</h1>
          <div className="row muted mt-1">
            {state === 'connection_blocked' ? (
              <Link className="link" to="/sources">
                Check sending connections
              </Link>
            ) : state === 'paused' ? (
              'Scheduled runs on hold'
            ) : (
              <>
                <CalendarClock size={14} />
                {p.next_scheduled_run ? (
                  'Next run ' + stamp(p.next_scheduled_run)
                ) : (
                  <Link to="/rules">Set a schedule</Link>
                )}
              </>
            )}
          </div>
        </div>
        <div className="row actions ml-auto">
          <Link className="btn ghost" to={'/runs' + (id ? '?id=' + id : '')}>
            View run
            <ArrowUpRight />
          </Link>
          <RunButton pilot={p} />
          <PauseControl pilot={p} />
        </div>
      </div>
      <div className="metrics">
        {stats.map(({ name, n, tab, hint, Icon }, i) => (
          <Link key={name} to={'/applications?tab=' + tab}>
            <div className="row">
              <Icon size={15} />
              {name}
            </div>
            <strong>
              {n.toLocaleString()}
              {i === 0 && <small> / {k.daily_cap}</small>}
            </strong>
            {i === 0 ? (
              <div className="meter">
                <div style={{ width: Math.min(100, (100 * n) / Math.max(k.daily_cap, 1)) + '%' }} />
              </div>
            ) : (
              <span title={hint} className="truncate">
                {hint}
              </span>
            )}
          </Link>
        ))}
      </div>
    </section>
  )
}
