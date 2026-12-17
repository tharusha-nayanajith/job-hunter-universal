import { Fragment, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import {
  ArrowUpRight,
  ChevronRight,
  Globe2,
  Mail,
  MailCheck,
  Play,
  RefreshCw,
  Settings2,
  ShieldCheck,
} from 'lucide-react'
import { request, useAction, useOverview, useSources, useToast } from './api'
import type { Connection, RunStart, Source } from './types'
import { Empty, Modal, Pending, Pill, stamp, webUrl } from './ui'
import { ImportJob } from './ImportJob'

const discoveryModes: Record<Source['discovery_mode'], string> = {
  api: 'API',
  authorized_feed: 'Authorized feed',
  manual_import: 'Manual import',
}

type Test = { smtp_ok: boolean; imap_ok: boolean; account: string }
function Configure({ close }: { close: () => void }) {
  const toast = useToast()
  const save = useAction(
    (form: FormData) =>
      request<Test>('connections/smtp/configure', 'POST', {
        gmail_user: form.get('gmail_user'),
        gmail_app_password: form.get('gmail_app_password'),
      }),
    (r) => {
      toast('Connected ' + r.account)
      close()
    },
    ['overview', 'sources'],
  )
  return (
    <Modal title="Configure Gmail SMTP & IMAP" close={close}>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          save.mutate(new FormData(e.currentTarget))
        }}
      >
        <p className="muted">
          Enable 2-Step Verification in Google, then create an{' '}
          <a
            className="link"
            href="https://myaccount.google.com/apppasswords"
            rel="noreferrer"
            target="_blank"
          >
            app password
          </a>
          . Use that password here and keep your Google sign-in password private.
        </p>
        <label className="field">
          Gmail address
          <input autoFocus required name="gmail_user" type="email" autoComplete="username" />
        </label>
        <label className="field">
          App password
          <input
            required
            name="gmail_app_password"
            type="password"
            autoComplete="new-password"
            placeholder="16-character app password"
          />
        </label>
        <p className="muted">
          The local service saves these credentials and tests sending and reply access.
        </p>
        {save.error && (
          <p role="alert" className="error">
            {save.error.message}
          </p>
        )}
        <div className="row justify-end">
          <button type="button" className="btn" onClick={close}>
            Cancel
          </button>
          <button disabled={save.isPending} className="btn primary">
            {save.isPending ? 'Testing…' : 'Save and test'}
          </button>
        </div>
      </form>
    </Modal>
  )
}
function ConnectionRow({ connection: c }: { connection: Connection }) {
  const smtp = c.id === 'smtp_imap'
  const [configure, setConfigure] = useState(false)
  const toast = useToast()
  const test = useAction(
    () => request<Test>('connections/smtp/test', 'POST'),
    (r) =>
      toast(
        'SMTP ' +
          (r.smtp_ok ? 'verified' : 'failed') +
          ' · IMAP ' +
          (r.imap_ok ? 'verified' : 'failed'),
        !r.smtp_ok || !r.imap_ok,
      ),
    ['overview', 'sources'],
  )
  const sync = useAction(
    () => request<{ new_events: number; checked_messages: number }>('emails/sync-replies', 'POST'),
    (r) => toast(r.checked_messages + ' messages checked · ' + r.new_events + ' new events'),
  )
  const Icon = smtp ? Mail : c.id === 'gmail_oauth' ? ShieldCheck : Globe2
  const capabilities = [
    c.can_draft && 'Draft',
    c.can_send && 'Send',
    c.can_sync_replies && 'Sync replies',
  ].filter(Boolean)
  return (
    <div className="connection">
      <div className="service-icon">
        <Icon size={19} />
      </div>
      <div className="grow min-w-0">
        <div className="row flex-wrap">
          <strong>{c.name}</strong>
          <Pill value={c.status} />
        </div>
        <div className="muted mt-1">
          {[
            c.account,
            ...capabilities,
            c.last_verified_at && 'Verified ' + stamp(c.last_verified_at),
          ]
            .filter(Boolean)
            .join(' · ') || 'No account configured'}
        </div>
        {c.last_error && <p className="error">{c.last_error}</p>}
      </div>
      {smtp && (
        <div className="row flex-wrap">
          <button className="btn small" disabled={test.isPending} onClick={() => test.mutate()}>
            <MailCheck />
            {test.isPending ? 'Testing…' : 'Test connection'}
          </button>
          <button
            className="btn small"
            disabled={sync.isPending || !c.can_sync_replies}
            onClick={() => sync.mutate()}
          >
            <RefreshCw className={sync.isPending ? 'spin' : ''} />
            Sync replies now
          </button>
          <button className="btn small primary" onClick={() => setConfigure(true)}>
            <Settings2 />
            Configure SMTP
          </button>
        </div>
      )}
      {configure && <Configure close={() => setConfigure(false)} />}
    </div>
  )
}
function Discovery({ sources }: { sources: Source[] }) {
  const [open, setOpen] = useState<string[]>([])
  const navigate = useNavigate()
  const overview = useOverview()
  const scan = useAction(
    (source: string) => request<RunStart>('runs', 'POST', { run_type: 'collect', source }),
    (r) => navigate('/runs?id=' + r.run_id),
  )
  return (
    <div className="frame overflow-x-auto">
      <table className="sources">
        <thead>
          <tr>
            {[
              'Source',
              'Health',
              'Last scan',
              'Total',
              'Qualified',
              'Direct email',
              'Applied',
              '',
            ].map((h) => (
              <th key={h}>{h}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {sources.map((s) => {
            const expanded = open.includes(s.id)
            const browse = webUrl(s.search_url)
            return (
              <Fragment key={s.id}>
                <tr>
                  <td>
                    <button
                      className="row"
                      aria-expanded={expanded}
                      onClick={() =>
                        setOpen(expanded ? open.filter((id) => id !== s.id) : [...open, s.id])
                      }
                    >
                      <ChevronRight className={expanded ? 'rotate-90' : ''} />
                      <strong>{s.name}</strong>
                    </button>
                    <div className="row muted source-mode">
                      {discoveryModes[s.discovery_mode]}
                      <span className="region">
                        {s.region === 'sri_lanka' ? 'Sri Lanka' : 'Global'}
                      </span>
                    </div>
                  </td>
                  <td>
                    <Pill value={s.enabled ? s.health : 'disabled'} />
                  </td>
                  <td>{stamp(s.last_scan_at)}</td>
                  <td>{s.total_jobs}</td>
                  <td>{s.qualified_jobs}</td>
                  <td>{s.direct_email_jobs}</td>
                  <td>{s.applied_jobs}</td>
                  <td>
                    <div className="row justify-end">
                      {browse && (
                        <a className="row link" href={browse} target="_blank" rel="noreferrer">
                          Browse <ArrowUpRight size={14} />
                        </a>
                      )}
                      <button
                        className="btn small"
                        disabled={!s.can_scan || scan.isPending || overview.data?.autopilot.running}
                        onClick={() => scan.mutate(s.id)}
                      >
                        <Play />
                        {scan.isPending && scan.variables === s.id ? 'Starting…' : 'Scan now'}
                      </button>
                    </div>
                  </td>
                </tr>
                {expanded && (
                  <tr className="source-details">
                    <td colSpan={8}>
                      <div className="row flex-wrap">
                        <strong>{s.new_today} new today</strong>
                        <span>
                          {!s.can_scan
                            ? 'Scanning unavailable'
                            : s.enabled
                              ? 'Scheduled discovery enabled'
                              : 'Scheduled discovery disabled'}
                        </span>
                        <span className={s.last_error ? 'error' : ''}>
                          {s.last_error || 'No errors reported'}
                        </span>
                      </div>
                      {s.children?.map((child, i) => (
                        <div key={i} className="mt-2">
                          {typeof child === 'string'
                            ? child
                            : [
                                child.name || child.id,
                                child.total_jobs + ' total',
                                child.qualified_jobs + ' qualified',
                                child.direct_email_jobs + ' direct email',
                                child.applied_jobs + ' applied',
                                child.last_error,
                              ]
                                .filter(Boolean)
                                .join(' · ')}
                        </div>
                      ))}
                    </td>
                  </tr>
                )}
              </Fragment>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
export function SourcesPage() {
  const query = useSources()
  if (!query.data) return <Pending query={query} />
  const { connections, sources } = query.data
  return (
    <div className="content">
      <h1>Sending connections</h1>
      {connections.length ? (
        <div className="frame">
          {connections.map((c) => (
            <ConnectionRow key={c.id} connection={c} />
          ))}
        </div>
      ) : (
        <Empty title="No connections available" />
      )}
      <div className="row justify-between flex-wrap discovery-head">
        <h1>Discovery sources</h1>
        <ImportJob />
      </div>
      {sources.length ? (
        <Discovery sources={sources} />
      ) : (
        <Empty title="No discovery sources configured" />
      )}
    </div>
  )
}
