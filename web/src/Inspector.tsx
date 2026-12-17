import { useEffect, useRef, useState } from 'react'
import {
  ArrowUpRight,
  Check,
  Copy,
  Download,
  Expand,
  FileText,
  Mail,
  Minimize2,
  Paperclip,
  ReceiptText,
  RefreshCw,
  Send,
  X,
} from 'lucide-react'
import type { Detail, Tab } from './types'
import { request, useAction, useResource, useToast } from './api'
import {
  DuplicateLink,
  EmailVerification,
  Empty,
  Fold,
  JobPill,
  jobStatus,
  label,
  Monogram,
  Pending,
  Score,
  stamp,
  useKeys,
  webUrl,
} from './ui'
import { JobActions, useAssistBusy } from './JobActions'

function CV({ job }: { job: Detail }) {
  const [rev, setRev] = useState(0)
  const busy = useAssistBusy(job.id)
  const toast = useToast()
  const build = useAction(
    () => request('jobs/' + job.id + '/build-cv', 'POST', {}),
    () => {
      setRev(Date.now())
      toast('CV generated')
    },
    undefined,
    ['assist', job.id],
  )
  const url = job.has_cv && job.cv_url
  return (
    <div className="cv-view">
      {url ? (
        <>
          <div className="row cv-tools">
            <span className="page-count">1 / {job.cv_pages || 1}</span>
            <span className="truncate" title={job.cv_filename}>
              {job.cv_filename}
            </span>
            <a
              className="icon ml-auto"
              href={url}
              target="_blank"
              rel="noreferrer"
              aria-label="Open CV in new tab"
              title="Open in new tab"
            >
              <ArrowUpRight />
            </a>
            <a
              className="icon"
              href={url}
              download={job.cv_filename}
              aria-label="Download CV"
              title="Download"
            >
              <Download />
            </a>
          </div>
          <iframe
            title="CV preview"
            key={rev}
            src={url + (rev ? '?v=' + rev : '') + '#toolbar=0&navpanes=0&view=FitH'}
          />
        </>
      ) : (
        <Empty title="No CV yet">
          <p>Generate a tailored CV from your profile.</p>
        </Empty>
      )}
      {(url || !job.prefill_available) && (
        <div className="panel-foot row">
          {url && <span className="muted">{Math.ceil(job.cv_size_bytes / 1024)} KB · PDF</span>}
          <button
            className={'btn ml-auto ' + (!url ? 'primary' : '')}
            disabled={busy}
            onClick={() => build.mutate()}
          >
            <RefreshCw className={build.isPending ? 'spin' : ''} />
            {build.isPending ? 'Building…' : url ? 'Rebuild CV' : 'Generate CV'}
          </button>
        </div>
      )}
    </div>
  )
}
function Email({ job }: { job: Detail }) {
  const email = job.email_preview
  const [to, setTo] = useState(
    email?.to_email || (job.channel === 'direct_email' ? job.apply_target : ''),
  )
  const [subject, setSubject] = useState(email?.subject || job.apply_subject_hint || '')
  const [body, setBody] = useState(email?.body_text || '')
  const [dry, setDry] = useState(false)
  const [sent, setSent] = useState(false)
  const [result, setResult] = useState('')
  const toast = useToast()
  const locked =
    sent ||
    !!email?.sent_at ||
    !!job.submitted_at ||
    ['sent', 'submitted'].includes(email?.status || '') ||
    ['applied', 'replied', 'interview', 'bounced'].includes(job.status)
  const send = useAction(
    () =>
      request<{ status: string; error: string }>('jobs/' + job.id + '/send', 'POST', {
        to_email: to.trim(),
        subject,
        body_text: body,
        dry_run: dry,
      }),
    (r) => {
      if (r.status === 'sent') setSent(true)
      const text =
        r.status === 'sent'
          ? 'Email sent'
          : r.status === 'dry_run'
            ? 'Dry run complete. No email sent.'
            : r.error || label(r.status)
      setResult(text)
      toast(text)
    },
  )
  async function copy() {
    try {
      await navigator.clipboard.writeText(body)
      toast('Message copied')
    } catch {
      toast('Clipboard unavailable. Select the message and copy it manually.', true)
    }
  }
  if (job.channel !== 'direct_email' && !email?.sent_at)
    return (
      <Empty title="No direct email">
        <p>This application uses a portal or another channel.</p>
      </Empty>
    )
  return (
    <form
      className="email"
      onKeyDown={(e) => {
        if (e.key === 'Enter' && e.target instanceof HTMLInputElement) e.preventDefault()
      }}
      onSubmit={(e) => {
        e.preventDefault()
        if (!locked && !send.isPending) send.mutate()
      }}
    >
      <div className="email-scroll">
        <div className="field-line">
          <span>From</span>
          <span>{email?.from_email || 'No account configured'}</span>
        </div>
        <label className="field-line">
          To
          <input
            type="email"
            required
            value={to}
            onChange={(e) => setTo(e.target.value)}
            readOnly={locked}
          />
        </label>
        <label className="field-line">
          Subject
          <input
            required
            value={subject}
            title={subject}
            onChange={(e) => setSubject(e.target.value)}
            readOnly={locked}
          />
        </label>
        <textarea
          aria-label="Email body"
          rows={11}
          placeholder="Write your message…"
          value={body}
          onChange={(e) => setBody(e.target.value)}
          readOnly={locked}
          required
        />
        {job.has_cv && job.cv_url ? (
          <a className="attachment" href={job.cv_url} target="_blank" rel="noreferrer">
            <Paperclip />
            <span className="truncate">{email?.attachment_name || job.cv_filename}</span>
          </a>
        ) : (
          !locked && <p className="muted">Generate a CV before sending.</p>
        )}
        {(send.error || email?.error_text) && (
          <p role="alert" className="error mt-3">
            {send.error?.message || email?.error_text}
          </p>
        )}
        {result && <p className="mt-3">{result}</p>}
      </div>
      <div className="panel-foot row flex-wrap">
        <button className="btn" type="button" onClick={copy} disabled={!body}>
          <Copy />
          Copy
        </button>
        {locked ? (
          <span className="row ml-auto muted">
            <Check />
            {email?.sent_at ? 'Sent ' + stamp(email.sent_at) : 'Submitted'}
          </span>
        ) : (
          <>
            <label className="row ml-auto">
              <input type="checkbox" checked={dry} onChange={(e) => setDry(e.target.checked)} />
              Dry run
            </label>
            <button
              className="btn primary"
              type="submit"
              disabled={send.isPending || !job.has_cv || !subject.trim() || !body.trim() || !to.trim()}
            >
              <Send />
              {send.isPending ? 'Working…' : dry ? 'Run test' : 'Send now'}
            </button>
          </>
        )}
      </div>
    </form>
  )
}
function Receipt({ job }: { job: Detail }) {
  const entries = [
    ...job.timeline.map((e) => ({
      title: e.label || label(e.stage),
      time: e.timestamp,
      detail: e.detail,
      status: e.outcome,
    })),
    ...job.email_events.map((e) => ({
      title: label(e.event_type),
      time: e.received_at,
      detail: [e.from_email, e.subject, e.snippet].filter(Boolean).join('\n'),
      status: e.event_type,
    })),
  ].sort((a, b) => Date.parse(a.time) - Date.parse(b.time))
  const info = {
    'Message ID': job.email_preview?.message_id,
    'Gmail thread ID': job.email_preview?.gmail_thread_id,
    'Company domain': job.company_domain,
  }
  return (
    <div className="receipt">
      {entries.length ? (
        <ol>
          {entries.map((e, i) => (
            <li key={i} className={e.status}>
              <strong>{e.title}</strong>
              <time>{stamp(e.time)}</time>
              {e.detail && <p>{e.detail}</p>}
            </li>
          ))}
        </ol>
      ) : (
        <Empty title="No events recorded" />
      )}
      <Fold title="Technical details">
        <dl>
          {Object.entries(info).map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd>{v || '—'}</dd>
            </div>
          ))}
        </dl>
      </Fold>
      {(job.description || job.ocr_text) && (
        <Fold title="Job description">
          <p>{job.description || job.ocr_text}</p>
        </Fold>
      )}
    </div>
  )
}
const panels = [
  ['CV', FileText],
  ['Email', Mail],
  ['Receipt', ReceiptText],
] as const
export function Inspector({ id, close, tab }: { id: number; close: () => void; tab: Tab }) {
  const data = useResource<Detail>('job', 'jobs/' + id)
  const job = data.data
  const [width, setWidth] = useState(520)
  const [active, setActive] = useState(0)
  const [expanded, setExpanded] = useState(false)
  const box = useRef<HTMLElement>(null)
  useEffect(() => {
    const screen = window.matchMedia('(min-width: 1281px)')
    const reset = () => {
      if (!screen.matches) setExpanded(false)
    }
    screen.addEventListener('change', reset)
    return () => screen.removeEventListener('change', reset)
  }, [])
  function show(i: number) {
    if (i === 0) setExpanded(false)
    setActive(i)
  }
  useKeys((e) => {
    if (!e.ctrlKey && !e.metaKey && !e.altKey && ['1', '2', '3'].includes(e.key)) show(+e.key - 1)
  })
  function resize(px: number) {
    setWidth(Math.max(365, Math.min(px, (box.current?.parentElement?.clientWidth || 1000) - 340)))
  }
  const assist =
    job &&
    (job.prefill_available || tab === 'assist' || ['needs_assist', 'filtered'].includes(jobStatus(job)))
  return (
    <aside
      aria-label="Application inspector"
      className={'inspector ' + (expanded ? 'expanded' : '')}
      style={{ width: expanded ? '100%' : width }}
      ref={box}
    >
      <div
        className="handle"
        role="separator"
        aria-label="Resize inspector"
        aria-orientation="vertical"
        aria-valuenow={width}
        aria-valuemin={365}
        aria-valuemax={Math.max(width, (box.current?.parentElement?.clientWidth || 1000) - 340)}
        tabIndex={0}
        onKeyDown={(e) => {
          if (e.key === 'ArrowLeft') resize(width + 20)
          if (e.key === 'ArrowRight') resize(width - 20)
        }}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId)
        }}
        onPointerMove={(e) => {
          if (e.currentTarget.hasPointerCapture(e.pointerId))
            resize(box.current!.getBoundingClientRect().right - e.clientX)
        }}
      />
      <div className="inspect-head row">
        {job && (
          <>
            <Monogram name={job.company} />
            <div className="min-w-0">
              <h2 className="truncate" title={job.company}>
                {job.company}
              </h2>
              <div className="truncate muted" title={job.title}>
                {job.title}
              </div>
            </div>
          </>
        )}
        <div className="row ml-auto">
          {job && webUrl(job.url) && (
            <a
              className="icon"
              href={job.url}
              target="_blank"
              rel="noreferrer"
              aria-label="View listing"
              title="View listing"
            >
              <ArrowUpRight />
            </a>
          )}
          <button
            className="icon expand-btn"
            title={expanded ? 'Collapse' : 'Expand'}
            aria-label={expanded ? 'Collapse' : 'Expand'}
            onClick={() => {
              if (!expanded && active === 0) setActive(1)
              setExpanded(!expanded)
            }}
          >
            {expanded ? <Minimize2 /> : <Expand />}
          </button>
          <button className="icon" title="Close (Esc)" aria-label="Close inspector" onClick={close}>
            <X />
          </button>
        </div>
      </div>
      {!job ? (
        <Pending query={data} />
      ) : (
        <>
          <div className="inspect-meta row flex-wrap">
            <JobPill job={job} />
            <Score job={job} />
            <span className="muted truncate">{job.source}</span>
            <EmailVerification job={job} />
            <DuplicateLink job={job} />
          </div>
          {assist && (
            <div className="inspect-actions">
              <JobActions key={id} job={job} done={close} />
            </div>
          )}
          {job.reject_reason && <div className="reason-note">{job.reject_reason}</div>}
          <div className="tabs">
            {panels.map(([name, Icon], i) => (
              <button key={name} onClick={() => show(i)} aria-pressed={active === i}>
                <Icon />
                {name}
                <kbd>{i + 1}</kbd>
              </button>
            ))}
          </div>
          <div key={id} className="panes">
            {(active === 0 || expanded) && <CV job={job} />}
            <div className="email-wrap" hidden={active !== 1}>
              <Email key={job.email_preview?.sent_at || 'draft'} job={job} />
            </div>
            {active === 2 && <Receipt job={job} />}
          </div>
        </>
      )}
    </aside>
  )
}
