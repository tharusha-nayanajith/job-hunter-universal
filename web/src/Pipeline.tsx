import { useEffect, useRef, useState } from 'react'
import { Link, useLocation, useSearchParams } from 'react-router-dom'
import { flexRender, getCoreRowModel, useReactTable, type ColumnDef } from '@tanstack/react-table'
import {
  ArrowRight,
  ArrowUpRight,
  ChevronLeft,
  ChevronRight,
  Mail,
  PanelTop,
  Search,
  SlidersHorizontal,
  X,
} from 'lucide-react'
import { useOnboarding, useOverview, useResource, useSources } from './api'
import type { Job, Jobs, Tab } from './types'
import { Autopilot } from './Autopilot'
import {
  channels,
  DuplicateLink,
  EmailVerification,
  Empty,
  JobPill,
  Monogram,
  Pending,
  relative,
  Score,
  stamp,
  label,
  tracks as knownTracks,
  useKeys,
} from './ui'
import { AssistProvider, JobActions } from './JobActions'
import { ImportJob } from './ImportJob'
import { Inspector } from './Inspector'

const tabs: Record<Tab, string> = {
  all: 'All',
  auto_sent: 'Auto-sent',
  replies: 'Replies & interviews',
  assist: '1-click assist',
  review: 'Review',
  rejected: 'Rejected',
}
const filterNames: Record<string, string> = {
  channel: 'Channel',
  source: 'Source',
  track: 'Track',
  min_score: 'Min score',
  date_range: 'Date',
  status: 'Status',
  q: 'Search',
}
type Change = (key: string, value: string, replace?: boolean) => void
function Filters({
  params,
  change,
  clear,
}: {
  params: URLSearchParams
  change: Change
  clear: () => void
}) {
  const sources = useSources()
  const { data: onboarding } = useOnboarding()
  const tracks = { ...knownTracks }
  for (const track of onboarding?.tracks ?? []) tracks[track] ??= label(track)
  const sourceList = Object.fromEntries((sources.data?.sources || []).map((s) => [s.id, s.name]))
  const [open, setOpen] = useState(false)
  const q = params.get('q') || ''
  const [search, setSearch] = useState(q)
  const input = useRef<HTMLInputElement>(null)
  const location = useLocation()
  useEffect(() => {
    if (location.state?.focusSearch) input.current?.focus()
  }, [location.state])
  useEffect(() => setSearch(q), [q])
  useEffect(() => {
    if (q === search) return
    const timer = setTimeout(() => change('q', search, true), 260)
    return () => clearTimeout(timer)
  }, [search, q, change])
  useKeys((e) => {
    if (e.key === '/') {
      e.preventDefault()
      input.current?.focus()
    }
  })
  const active = Object.keys(filterNames).filter((k) => params.get(k) && params.get(k) !== 'all')
  function select(key: string, choices: Record<string, string>) {
    return (
      <select
        aria-label={filterNames[key]}
        value={params.get(key) || ''}
        onChange={(e) => change(key, e.target.value)}
      >
        <option value="">{filterNames[key]}</option>
        {Object.entries(choices).map(([value, label]) => (
          <option key={value} value={value}>
            {label}
          </option>
        ))}
      </select>
    )
  }
  return (
    <div className="filters">
      <div className="row flex-wrap">
        <div className="search">
          <Search />
          <input
            ref={input}
            aria-label="Search applications"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                e.stopPropagation()
                input.current?.blur()
              }
            }}
            placeholder="Search company or role"
          />
          {search ? (
            <button
              className="icon"
              aria-label="Clear search"
              onClick={() => {
                setSearch('')
                change('q', '')
              }}
            >
              <X />
            </button>
          ) : (
            <kbd>/</kbd>
          )}
        </div>
        <button className="btn filter-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
          <SlidersHorizontal />
          Filters
        </button>
        <div className={'filter-fields ' + (open ? 'open' : '')}>
          {select('channel', channels)}
          {select('source', sourceList)}
          {select('track', tracks)}
          <label className="row score-filter">
            Min score
            <input
              aria-label="Minimum score"
              type="number"
              min={0}
              max={10}
              step={0.1}
              placeholder="0"
              value={params.get('min_score') || ''}
              onChange={(e) =>
                change(
                  'min_score',
                  e.target.value === '' ? '' : String(Math.min(10, Math.max(0, +e.target.value))),
                  true,
                )
              }
            />
          </label>
        </div>
        <ImportJob />
      </div>
      {active.length > 0 && (
        <div className="row flex-wrap mt-2">
          {active.map((key) => {
            const v = params.get(key)!
            return (
              <button className="chip" key={key} onClick={() => change(key, '')}>
                {filterNames[key]} ·{' '}
                <span className="truncate">
                  {({ ...channels, ...tracks, ...sourceList } as Record<string, string>)[v] || v}
                </span>
                <X size={13} />
              </button>
            )
          })}
          <button
            className="link"
            onClick={() => {
              setSearch('')
              clear()
            }}
          >
            Clear all
          </button>
        </div>
      )}
    </div>
  )
}
function JobTable({
  items,
  tab,
  selected,
  cursor,
  choose,
  close,
}: {
  items: Job[]
  tab: Tab
  selected?: number
  cursor?: number
  choose: (id: number) => void
  close: () => void
}) {
  const action = tab === 'assist' || tab === 'rejected'
  const columns: ColumnDef<Job>[] = [
    {
      id: 'position',
      header: 'Company & role',
      cell: ({ row: { original: j } }) => (
        <div className="row">
          <Monogram name={j.company} />
          <div className="min-w-0">
            <strong className="truncate block" title={j.company}>
              {j.company || 'Unknown company'}
            </strong>
            <span className="truncate block" title={j.title}>
              {j.title}
            </span>
            <DuplicateLink job={j} />
            <div className="compact-verification">
              <EmailVerification job={j} />
            </div>
          </div>
        </div>
      ),
    },
    {
      id: 'channel',
      header: 'Channel',
      cell: ({ row: { original: j } }) => (
        <>
          <span className="row">
            {j.channel === 'direct_email' ? <Mail size={14} /> : <PanelTop size={14} />}
            {channels[j.channel] || 'Unknown'}
          </span>
          <EmailVerification job={j} />
        </>
      ),
    },
    { id: 'source', header: 'Source', accessorKey: 'source' },
    { id: 'score', header: 'Fit', cell: ({ row }) => <Score job={row.original} /> },
    tab === 'rejected'
      ? { id: 'reason', header: 'Reason', cell: ({ row }) => row.original.reject_reason || '—' }
      : { id: 'status', header: 'Status', cell: ({ row }) => <JobPill job={row.original} /> },
    action
      ? {
          id: 'actions',
          header: 'Actions',
          cell: ({ row }) => (
            <JobActions
              job={row.original}
              rejectedRow={tab === 'rejected'}
              done={() => {
                if (selected === row.original.id) close()
              }}
            />
          ),
        }
      : {
          id: 'updated',
          header: 'Updated',
          cell: ({ row: { original: j } }) => (
            <time title={stamp(j.updated_at)}>{relative(j.updated_at)}</time>
          ),
        },
  ]
  const table = useReactTable({
    data: items,
    columns,
    getCoreRowModel: getCoreRowModel(),
    getRowId: (j) => String(j.id),
  })
  return (
    <table className={'jobs ' + tab}>
      <thead>
        {table.getHeaderGroups().map((group) => (
          <tr key={group.id}>
            {group.headers.map((h) => (
              <th key={h.id} className={h.id}>
                {flexRender(h.column.columnDef.header, h.getContext())}
              </th>
            ))}
          </tr>
        ))}
      </thead>
      <tbody>
        {table.getRowModel().rows.map((row) => {
          const j = row.original
          return (
            <tr
              tabIndex={0}
              aria-selected={j.id === selected}
              data-job={j.id}
              className={j.id === selected ? 'selected' : j.id === cursor ? 'cursor' : ''}
              key={row.id}
              onClick={() => choose(j.id)}
              onKeyDown={(e) => {
                if (e.target === e.currentTarget && ['Enter', ' '].includes(e.key)) {
                  e.preventDefault()
                  choose(j.id)
                }
              }}
            >
              {row.getVisibleCells().map((c) => (
                <td key={c.id} className={c.column.id}>
                  {flexRender(c.column.columnDef.cell, c.getContext())}
                </td>
              ))}
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}
export function Pipeline({ home = false }: { home?: boolean }) {
  const overview = useOverview()
  const [params, setParams] = useSearchParams()
  const tab = home
    ? 'all'
    : Object.hasOwn(tabs, params.get('tab') || '')
      ? (params.get('tab') as Tab)
      : 'all'
  const offset = Math.max(0, Number(params.get('offset')) || 0)
  const query = new URLSearchParams({ tab, limit: '50', offset: String(offset), date_range: 'all' })
  for (const k of Object.keys(filterNames)) if (params.get(k)) query.set(k, params.get(k)!)
  const jobs = useResource<Jobs>('jobs', 'jobs?' + query, !home)
  const items = (home ? overview.data?.recent_activity : jobs.data?.items) || []
  const jobId = Number(params.get('job'))
  const selected = Number.isSafeInteger(jobId) && jobId > 0 ? jobId : undefined
  const [cursor, setCursor] = useState<number>()
  function selectJob(id?: number) {
    const next = new URLSearchParams(params)
    if (id) next.set('job', String(id))
    else next.delete('job')
    setParams(next, { replace: true })
  }
  const close = () => selected && selectJob()
  const list = useRef<HTMLDivElement>(null)
  const queryKey = query.toString()
  useEffect(() => {
    setCursor(undefined)
    list.current?.scrollTo(0, 0)
  }, [queryKey])
  function change(key: string, value: string, replace = false) {
    setParams(
      (prev) => {
        const p = new URLSearchParams(prev)
        p.delete('offset')
        p.delete('job')
        if (value) p.set(key, value)
        else p.delete(key)
        return p
      },
      { replace },
    )
  }
  function choose(id: number) {
    selectJob(id)
    setCursor(id)
  }
  useKeys((e) => {
    if (e.metaKey || e.ctrlKey || e.altKey) return
    const key = e.key.toLowerCase()
    if (key === 'escape') {
      close()
      return
    }
    if (!items.length) return
    if (key === 'j' || key === 'k') {
      e.preventDefault()
      const current = items.findIndex((j) => j.id === (selected ?? cursor))
      const i =
        current < 0
          ? key === 'j'
            ? 0
            : items.length - 1
          : Math.max(0, Math.min(items.length - 1, current + (key === 'j' ? 1 : -1)))
      const id = items[i].id
      setCursor(id)
      if (selected) choose(id)
      const el = list.current?.querySelector<HTMLElement>('[data-job="' + id + '"]')
      el?.scrollIntoView({ block: 'nearest' })
      if (!selected) el?.focus({ preventScroll: true })
    }
    if (key === 'enter' && !(e.target as HTMLElement)?.closest('button,a,input,textarea,select'))
      choose(cursor ?? items[0].id)
  })
  if (home && !overview.data) return <Pending query={overview} />
  const total = jobs.data?.total || 0
  return (
    <div className="pipeline">
      {home && overview.data ? (
        <Autopilot data={overview.data} />
      ) : (
        <>
          <div className="tabs pipeline-tabs">
            {Object.entries(tabs).map(([key, name]) => (
              <button key={key} aria-pressed={tab === key} onClick={() => change('tab', key)}>
                {name}
                <span>{jobs.data?.counts[key as Tab]?.toLocaleString() ?? '–'}</span>
              </button>
            ))}
          </div>
          <Filters params={params} change={change} clear={() => setParams({ tab })} />
        </>
      )}
      <AssistProvider>
        <div className="split">
          <section className="feed">
            {home && (
              <div className="feed-title row justify-between">
                <h2>Recent activity</h2>
                <Link className="row link" to="/applications">
                  All applications
                  <ArrowUpRight size={14} />
                </Link>
              </div>
            )}
            <div className="table-space" ref={list}>
              {!home && !jobs.data ? (
                <Pending query={jobs} />
              ) : items.length ? (
                <JobTable
                  items={items}
                  tab={tab}
                  selected={selected}
                  cursor={cursor}
                  choose={choose}
                  close={close}
                />
              ) : (
                <Empty title={home ? 'No activity yet' : 'No matching applications'}>
                  {home ? (
                    <Link to="/sources" className="row link">
                      Check discovery sources
                      <ArrowRight />
                    </Link>
                  ) : (
                    <button className="btn" onClick={() => setParams({})}>
                      Show all applications
                    </button>
                  )}
                </Empty>
              )}
            </div>
            {!home && total > 0 && (
              <footer className="pagination row">
                <span>
                  {offset + 1}–{Math.min(total, offset + items.length)} of {total.toLocaleString()}
                </span>
                <button
                  className="icon ml-auto"
                  aria-label="Previous page"
                  disabled={!offset}
                  onClick={() => change('offset', String(Math.max(0, offset - 50)))}
                >
                  <ChevronLeft />
                </button>
                <button
                  className="icon"
                  aria-label="Next page"
                  disabled={offset + items.length >= total}
                  onClick={() => change('offset', String(offset + 50))}
                >
                  <ChevronRight />
                </button>
              </footer>
            )}
          </section>
          {selected != null && <Inspector id={selected} close={close} tab={tab} />}
        </div>
      </AssistProvider>
    </div>
  )
}
