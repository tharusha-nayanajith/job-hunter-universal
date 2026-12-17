import { createContext, useContext, useId, useState, type ReactNode } from 'react'
import { useIsMutating } from '@tanstack/react-query'
import { Check, ExternalLink, Globe, LoaderCircle, RotateCcw } from 'lucide-react'
import { ApiError, request, useAction, useToast } from './api'
import type { Job, PrefillAdapter, PrefillRequest, PrefillResponse } from './types'
import { label, webUrl } from './ui'

const adapters: Record<PrefillAdapter, string> = {
  itpro_inline: 'ITPro inline',
  rooster: 'Rooster',
  xpress: 'Xpress',
  ashby: 'Ashby',
  company: 'Company',
  generic: 'Generic',
}
const hints: Record<string, string> = {
  BROWSER_BUSY: 'Chrome is busy. Wait for the current request to finish, then try again.',
  CV_REQUIRED: 'Generate a one-page CV or uncheck the attachment before trying again.',
  CHROME_UNAVAILABLE:
    'Chrome is unavailable. Check your local Chrome installation or open the portal manually.',
  BROWSER_TIMEOUT: 'Check the open Chrome window before trying again.',
}

type AssistState = {
  attach?: boolean
  pending?: boolean
  result?: PrefillResponse
  error?: Error
}
type AssistContextValue = {
  jobs: Record<number, AssistState>
  update: (id: number, state: AssistState) => void
}
const AssistContext = createContext<AssistContextValue | null>(null)

// The row and Inspector must agree about uploads, including after a list refresh.
export function AssistProvider({ children }: { children: ReactNode }) {
  const [jobs, setJobs] = useState<Record<number, AssistState>>({})
  function update(id: number, state: AssistState) {
    setJobs((previous) => ({ ...previous, [id]: state }))
  }
  return <AssistContext.Provider value={{ jobs, update }}>{children}</AssistContext.Provider>
}

export function useAssistBusy(id: number) {
  const { jobs } = useContext(AssistContext)!
  const writes = useIsMutating({ mutationKey: ['assist', id] })
  return writes > 0 || !!jobs[id]?.pending
}

function Handoff({ result, complete }: { result: PrefillResponse; complete: boolean }) {
  return (
    <div className="handoff" role="status">
      <div className="row flex-wrap">
        <strong>{result.destination_host}</strong>
        <span className="muted">{adapters[result.adapter]}</span>
      </div>
      <p>{result.message}</p>
      <dl>
        <dt>Filled</dt>
        <dd>{result.filled_fields.map(label).join(', ') || 'No fields'}</dd>
        {!!result.unfilled_fields.length && (
          <>
            <dt>Remaining</dt>
            <dd>{result.unfilled_fields.map(label).join(', ')}</dd>
          </>
        )}
        <dt>CV</dt>
        <dd>{result.cv_attached ? 'Attached · ' + result.cv_filename : 'Not attached'}</dd>
      </dl>
      {!!result.gates.length && (
        <div className="row flex-wrap gates" aria-label="Manual steps">
          {result.gates.map((gate) => (
            <span className="pill" key={gate}>
              {gate === 'captcha' || gate === 'otp' ? gate.toUpperCase() : label(gate)}
            </span>
          ))}
        </div>
      )}
      <p className="muted">
        Nothing was submitted.{!complete && ' Mark applied after you submit in Chrome.'}
      </p>
    </div>
  )
}

export function JobActions({
  job,
  rejectedRow,
  done,
}: {
  job: Job
  rejectedRow?: boolean
  done?: () => void
}) {
  const toast = useToast()
  const { jobs, update } = useContext(AssistContext)!
  const state = jobs[job.id] || {}
  const note = useId()
  const attach = job.has_cv && (state.attach ?? true)
  const chrome = !rejectedRow && job.prefill_available && job.prefill_mode !== 'unavailable'
  const reconsider = job.status === 'rejected' || job.status === 'skipped' || rejectedRow
  const complete =
    !!job.submitted_at || ['applied', 'replied', 'interview', 'bounced'].includes(job.status)
  const action = useAction(
    async (restore: boolean) => {
      await request(
        'jobs/' + job.id + (restore ? '' : '/assist-complete'),
        restore ? 'PATCH' : 'POST',
        restore ? { reconsider: true } : {},
      )
      return restore
    },
    (restore) => {
      update(job.id, {})
      done?.()
      toast(restore ? 'Returned for review' : 'Marked as applied')
    },
    undefined,
    ['assist', job.id],
  )
  const build = useAction(
    () => request('jobs/' + job.id + '/build-cv', 'POST', {}),
    () => {
      update(job.id, { attach: state.attach })
      toast('CV generated')
    },
    undefined,
    ['assist', job.id],
  )
  async function openChrome() {
    update(job.id, { attach: state.attach, pending: true })
    try {
      const body: PrefillRequest = { request_id: crypto.randomUUID(), attach_cv: attach }
      const result = await request<PrefillResponse>('jobs/' + job.id + '/prefill-browser', 'POST', body)
      update(job.id, { attach: state.attach, result })
    } catch (error) {
      update(job.id, {
        attach: state.attach,
        error: error instanceof Error ? error : new Error('Could not open Chrome.'),
      })
    }
  }
  const busy = useAssistBusy(job.id)
  const code = state.error instanceof ApiError ? state.error.code : undefined
  const portal = webUrl(job.apply_target) || webUrl(job.url)
  return (
    <div className="job-actions" onClick={(e) => e.stopPropagation()}>
      {chrome && (
        <>
          <div className="row flex-wrap cv-choice">
            <label className="row">
              <input
                type="checkbox"
                checked={attach}
                aria-describedby={note}
                disabled={!job.has_cv || busy}
                onChange={(e) => update(job.id, { ...state, attach: e.target.checked })}
              />
              Attach 1-page CV PDF
            </label>
            {(!job.has_cv || code === 'CV_REQUIRED') && (
              <button className="link" disabled={busy} onClick={() => build.mutate()}>
                {build.isPending ? 'Building…' : job.has_cv ? 'Rebuild CV' : 'Generate CV'}
              </button>
            )}
          </div>
          <p className="muted" id={note}>
            Attaching uploads the PDF to the employer’s form.
          </p>
          {state.result && <Handoff result={state.result} complete={complete} />}
          {state.error && (
            <p className="error" role="alert">
              {code && hints[code] ? hints[code] : state.error.message}
            </p>
          )}
        </>
      )}
      <div className="row flex-wrap job-buttons">
        {chrome && (
          <button
            className="btn small chrome-action"
            disabled={busy}
            title={job.prefill_reason}
            onClick={openChrome}
          >
            {state.pending ? <LoaderCircle className="spin" /> : <Globe />}
            {state.pending
              ? 'Opening…'
              : job.prefill_mode === 'fill'
                ? 'Pre-fill in Chrome'
                : 'Open in Chrome'}
          </button>
        )}
        {portal && ((!chrome && !reconsider) || state.error) && (
          <a className="btn small" target="_blank" rel="noreferrer" href={portal}>
            Open portal <ExternalLink />
          </a>
        )}
        {!complete && (!reconsider || chrome) && (
          <button className="btn small" disabled={busy} onClick={() => action.mutate(false)}>
            <Check />
            Mark applied
          </button>
        )}
        {reconsider && (
          <button className="btn small" disabled={busy} onClick={() => action.mutate(true)}>
            <RotateCcw />
            Reconsider
          </button>
        )}
      </div>
    </div>
  )
}
