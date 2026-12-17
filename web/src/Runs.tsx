import { useEffect, useRef, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { Check, ChevronRight, Search, Square } from 'lucide-react'
import { RunButton } from './Autopilot'
import { request, useAction, useOverview, useResource } from './api'
import { Empty, label, Pending, Pill, stamp } from './ui'
import type { Run, RunDetail } from './types'
const stages = {
  collect: 'Collect',
  review: 'Review',
  prepare_cv: 'Prepare CV',
  dispatch: 'Submit or hold',
  complete: 'Complete',
}
function RunScreen({ id }: { id: number }) {
  const record = useResource<RunDetail>('run', 'runs/' + id, true, 10000)
  const [q, setQ] = useState('')
  const [outcome, setOutcome] = useState('')
  const [stage, setStage] = useState('')
  const [follow, setFollow] = useState(true)
  const box = useRef<HTMLDivElement>(null)
  const cancel = useAction(() => request('runs/' + id + '/cancel', 'POST'), 'Cancellation requested')
  const r = record.data
  const events = r?.events || []
  const filtered = events.filter(
    (e) =>
      (!outcome || e.outcome === outcome) &&
      (!stage || e.stage === stage) &&
      [e.job_label, e.job_id, e.source, e.message, e.stage, e.outcome]
        .join(' ')
        .toLowerCase()
        .includes(q.trim().toLowerCase()),
  )
  const latest = filtered.at(-1)?.id
  useEffect(() => {
    if (follow && box.current) box.current.scrollTop = box.current.scrollHeight
  }, [follow, latest])
  if (!r) return <Pending query={record} />
  const current = Object.keys(stages).indexOf(r.stage)
  return (
    <>
      <div className="row flex-wrap">
        <Pill value={r.status} />
        <span className="muted">
          {r.source || label(r.trigger)} · {stamp(r.started_at)}{' '}
          {r.finished_at && ' – ' + stamp(r.finished_at)}
        </span>
        {r.status === 'running' && (
          <button
            className="btn small ml-auto"
            onClick={() => cancel.mutate()}
            disabled={cancel.isPending || cancel.isSuccess}
          >
            <Square />
            {cancel.isSuccess ? 'Cancelling…' : 'Cancel run'}
          </button>
        )}
      </div>
      <ol className="stages">
        {Object.entries(stages).map(([key, name], i) => {
          const done = r.status === 'succeeded' || i < current
          return (
            <li key={key} className={done ? 'done' : i === current ? r.status : ''}>
              <span>{done ? <Check /> : i + 1}</span>
              {name}
              {i < 4 && <ChevronRight />}
            </li>
          )
        })}
      </ol>
      {r.error_text && <p className="error">{r.error_text}</p>}
      {r.stats && (
        <div className="row flex-wrap muted stats">
          {Object.entries(r.stats).map(([name, n]) => (
            <span key={name}>
              {label(name)} <strong>{n}</strong>
            </span>
          ))}
        </div>
      )}
      <div className="row flex-wrap log-tools">
        <h2 className="mr-auto">Event log</h2>
        <div className="search">
          <Search />
          <input
            type="search"
            aria-label="Search logs"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Search events"
          />
        </div>
        <select aria-label="Stage" value={stage} onChange={(e) => setStage(e.target.value)}>
          <option value="">All stages</option>
          {Object.entries(stages).map(([k, n]) => (
            <option key={k} value={k}>
              {n}
            </option>
          ))}
        </select>
        <select aria-label="Outcome" value={outcome} onChange={(e) => setOutcome(e.target.value)}>
          <option value="">All outcomes</option>
          {[...new Set(events.map((e) => e.outcome).filter(Boolean))].map((v) => (
            <option key={v} value={v}>
              {label(v)}
            </option>
          ))}
        </select>
        <label className="row">
          <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />
          Follow latest
        </label>
      </div>
      <div className="logs frame" ref={box} role="log" aria-live="off">
        {filtered.length ? (
          filtered.map((e) => (
            <div className="log" key={e.id}>
              <time title={stamp(e.timestamp)}>{stamp(e.timestamp, true)}</time>
              <span>{label(e.stage)}</span>
              <span className={e.outcome}>{label(e.outcome)}</span>
              <div>
                {[e.source, e.job_label].filter(Boolean).join(' · ') && (
                  <strong>{[e.source, e.job_label].filter(Boolean).join(' · ')} — </strong>
                )}
                {e.message}
              </div>
            </div>
          ))
        ) : (
          <Empty
            title={
              events.length
                ? 'No matching events'
                : r.status === 'running'
                  ? 'Waiting for events…'
                  : 'No events recorded'
            }
          />
        )}
      </div>
    </>
  )
}
export function Runs() {
  const history = useResource<{ items: Run[] }>('runs', 'runs?limit=20')
  const overview = useOverview()
  const [params, setParams] = useSearchParams()
  const runs = history.data?.items || []
  const id = Number(params.get('id')) || runs[0]?.id
  return (
    <div className="content runs">
      <div className="row flex-wrap mb-4">
        <h1>Run history</h1>
        {id && (
          <select aria-label="Select run" value={id} onChange={(e) => setParams({ id: e.target.value })}>
            {!runs.some((r) => r.id === id) && <option value={id}>Run #{id}</option>}
            {runs.map((r) => (
              <option key={r.id} value={r.id}>
                #{r.id} · {label(r.run_type)} · {stamp(r.started_at)} · {label(r.status)}
              </option>
            ))}
          </select>
        )}
        <div className="ml-auto">
          <RunButton pilot={overview.data?.autopilot} />
        </div>
      </div>
      {id ? (
        <RunScreen key={id} id={id} />
      ) : !history.data ? (
        <Pending query={history} />
      ) : (
        <Empty title="No runs yet">
          <p>Start a run to see progress and events here.</p>
        </Empty>
      )}
    </div>
  )
}
