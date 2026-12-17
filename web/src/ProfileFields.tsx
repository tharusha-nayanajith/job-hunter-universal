import { useState, type ReactNode } from 'react'
import { ArrowUpRight, Plus, Trash2, X } from 'lucide-react'
import type { Json, Matching, Profile } from './types'
import { Fold, label, tracks } from './ui'

export function Tags({
  values,
  onChange,
  name,
  suggestions,
}: {
  values: string[]
  onChange: (next: string[]) => void
  name: string
  suggestions?: Record<string, string>
}) {
  const [draft, setDraft] = useState('')
  function add() {
    const value = draft.trim()
    if (value && !values.includes(value)) onChange([...values, value])
    setDraft('')
  }
  return (
    <div className="tags">
      {values.map((v, i) => (
        <span key={i} className="chip">
          {suggestions && Object.hasOwn(suggestions, v) ? suggestions[v] : v}
          <button
            type="button"
            aria-label={'Remove ' + v}
            onClick={() => onChange(values.filter((_, k) => k !== i))}
          >
            <X size={13} />
          </button>
        </span>
      ))}
      <input
        list={suggestions ? 'track-options' : undefined}
        aria-label={'Add to ' + name}
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        placeholder="Add and press Enter"
        onBlur={add}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            e.preventDefault()
            add()
          } else if (e.key === 'Backspace' && !draft) onChange(values.slice(0, -1))
        }}
      />
      {suggestions && (
        <datalist id="track-options">
          {Object.entries(suggestions)
            .filter(([id]) => !values.includes(id))
            .map(([id, title]) => (
              <option key={id} value={id}>
                {title}
              </option>
            ))}
        </datalist>
      )}
    </div>
  )
}
function blank(v: Json): Json {
  if (Array.isArray(v)) return []
  if (v && typeof v === 'object')
    return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, blank(x)]))
  return typeof v === 'number' ? 0 : typeof v === 'boolean' ? false : ''
}
function ProfileField({
  name,
  value: v,
  change,
}: {
  name: string
  value: Json
  change: (v: Json) => void
}) {
  const [template] = useState(
    () => templates[name] ?? (Array.isArray(v) && v.length ? blank(v[0]) : ''),
  )
  const title =
    (
      {
        ef_set: 'EF SET',
        github: 'GitHub',
        linkedin: 'LinkedIn',
        whatsapp: 'WhatsApp',
        youtube: 'YouTube',
        url: 'URL',
      } as Record<string, string>
    )[name] || label(name)
  if (name === 'timezone')
    return (
      <label className="field">
        Time zone
        <Timezone name="Time zone" value={String(v || 'UTC')} change={change} />
      </label>
    )
  if (name === 'skills' && v && typeof v === 'object' && !Array.isArray(v))
    return <Skills value={v} change={change} />
  if (Array.isArray(v)) {
    if (
      typeof template === 'string' &&
      v.every((x) => typeof x === 'string') &&
      name !== 'highlights'
    )
      return (
        <div className="field span">
          {title}
          <Tags name={title} values={v as string[]} onChange={change} />
        </div>
      )
    const first = v[0]
    const preview =
      first && typeof first === 'object' && !Array.isArray(first)
        ? [
            first.title || first.degree || first.name || first.repo,
            first.company || first.institution,
            first.period || first.year,
          ]
            .filter(Boolean)
            .join(' · ')
        : ''
    return (
      <div className="span">
        <Fold title={[title + ' · ' + v.length, preview].filter(Boolean).join(' — ')}>
          {v.map((item, i) => {
            const object = item && typeof item === 'object' && !Array.isArray(item) ? item : null
            return (
              <div key={i} className="entry">
                <div className="row justify-between mb-3">
                  <strong>
                    {String(
                      object?.name ||
                        object?.company ||
                        object?.institution ||
                        object?.repo ||
                        title + ' ' + (i + 1),
                    )}
                  </strong>
                  <button
                    type="button"
                    className="icon"
                    aria-label={'Remove ' + title + ' ' + (i + 1)}
                    onClick={() => change(v.filter((_, j) => i !== j))}
                  >
                    <Trash2 />
                  </button>
                </div>
                <ProfileField
                  name={object ? '' : name.slice(0, -1)}
                  value={object && templates[name] ? { ...templates[name], ...object } : item}
                  change={(x) => change(v.map((y, j) => (j === i ? x : y)))}
                />
              </div>
            )
          })}
          <button type="button" className="btn small" onClick={() => change([...v, template])}>
            <Plus />
            Add{' '}
            {name === 'projects'
              ? 'project'
              : name === 'highlights'
                ? 'highlight'
                : title.toLowerCase()}
          </button>
        </Fold>
      </div>
    )
  }
  if (v && typeof v === 'object') {
    const fields = (
      <div className="profile-grid">
        {Object.entries(v).map(([key, item]) => (
          <ProfileField
            key={key}
            name={key}
            value={item}
            change={(x) => change({ ...v, [key]: x })}
          />
        ))}
      </div>
    )
    return name ? (
      <div className="span">
        <Fold title={title}>{fields}</Fold>
      </div>
    ) : (
      fields
    )
  }
  return (
    <label className={'field ' + (['summary', 'highlight', 'thesis'].includes(name) ? 'span' : '')}>
      {title}
      {typeof v === 'boolean' ? (
        <input type="checkbox" checked={v} onChange={(e) => change(e.target.checked)} />
      ) : ['summary', 'highlight', 'thesis'].includes(name) ? (
        <textarea rows={3} value={v ?? ''} onChange={(e) => change(e.target.value)} />
      ) : (
        <input
          required={name === 'full_name'}
          pattern={name === 'full_name' ? '.*\\S.*' : undefined}
          type={name === 'email' ? 'email' : typeof v === 'number' ? 'number' : 'text'}
          value={v ?? ''}
          onChange={(e) => change(typeof v === 'number' ? +e.target.value : e.target.value)}
        />
      )}
    </label>
  )
}

const commonZones = [
  'UTC',
  'America/New_York',
  'America/Chicago',
  'America/Los_Angeles',
  'America/Toronto',
  'Europe/London',
  'Europe/Berlin',
  'Europe/Amsterdam',
  'Asia/Dubai',
  'Asia/Kolkata',
  'Asia/Colombo',
  'Asia/Singapore',
  'Asia/Tokyo',
  'Australia/Sydney',
]
const otherZones = (Intl.supportedValuesOf?.('timeZone') ?? []).filter(
  (zone) => !commonZones.includes(zone),
)

export function Timezone({
  name,
  value,
  change,
}: {
  name: string
  value: string
  change: (zone: string) => void
}) {
  return (
    <select aria-label={name} value={value} onChange={(e) => change(e.target.value)}>
      {value && !commonZones.includes(value) && !otherZones.includes(value) && (
        <option>{value}</option>
      )}
      {commonZones.map((zone) => (
        <option key={zone}>{zone}</option>
      ))}
      <optgroup label="Other time zones">
        {otherZones.map((zone) => (
          <option key={zone}>{zone}</option>
        ))}
      </optgroup>
    </select>
  )
}

export function SampleCV({ children }: { children: ReactNode }) {
  return (
    <a className="btn" href="/api/profile/sample-cv" target="_blank" rel="noreferrer">
      {children}
      <ArrowUpRight />
    </a>
  )
}

const templates: Record<string, Profile> = {
  education: { degree: '', institution: '', period: '', details: '' },
  experience: { title: '', company: '', period: '', stack: [], highlights: [] },
  projects: { name: '', year: '', url: '', stack: [], summary: '' },
  open_source: { org: '', repo: '', ref: '', url: '', stack: [], summary: '' },
}

function Skills({ value, change }: { value: Profile; change: (v: Profile) => void }) {
  const [draft, setDraft] = useState('')
  const category = draft.trim()
  const canAdd = category && !Object.hasOwn(value, category)
  const add = () => {
    if (!canAdd) return
    change({ ...value, [category]: [] })
    setDraft('')
  }
  const count = Object.values(value).reduce<number>(
    (total, v) => total + (Array.isArray(v) ? v.length : 0),
    0,
  )
  return (
    <div className="span">
      <h2 className="mb-3">Skills · {count}</h2>
      {Object.entries(value).map(([name, items]) => (
        <div className="mb-3" key={name}>
          <div className="row justify-between">
            <span className="field">{name}</span>
            <button
              type="button"
              className="icon"
              aria-label={'Remove category ' + name}
              onClick={() => {
                const next = { ...value }
                delete next[name]
                change(next)
              }}
            >
              <Trash2 />
            </button>
          </div>
          <Tags
            name={name}
            values={Array.isArray(items) ? items.map(String) : [String(items)]}
            onChange={(next) => change({ ...value, [name]: next })}
          />
        </div>
      ))}
      <div className="row">
        <input
          className="grow"
          aria-label="Skill category"
          placeholder="New skill category"
          value={draft}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') {
              e.preventDefault()
              add()
            }
          }}
        />
        <button className="btn small" type="button" disabled={!canAdd} onClick={add}>
          <Plus />
          Add category
        </button>
      </div>
    </div>
  )
}

const identity: Profile = {
  full_name: '',
  headline: '',
  email: '',
  phone: '',
  location: '',
  country: '',
  timezone: 'UTC',
  availability: '',
  right_to_work: '',
  linkedin: '',
  github: '',
  portfolio: '',
  summary: '',
}
const background: Profile = {
  skills: {},
  experience: [],
  projects: [],
  education: [],
  open_source: [],
  certifications: [],
  languages: [],
}

export function CandidateFields({
  value,
  change,
}: {
  value: Profile
  change: (v: Profile) => void
}) {
  const extras = Object.keys(value).filter(
    (k) => !Object.hasOwn(identity, k) && !Object.hasOwn(background, k),
  )
  function fields(names: string[]) {
    return (
      <div className="profile-grid">
        {names.map((name) => (
          <ProfileField
            key={name}
            name={name}
            value={value[name] ?? identity[name] ?? background[name] ?? ''}
            change={(v) => change({ ...value, [name]: v })}
          />
        ))}
      </div>
    )
  }
  return (
    <>
      <section>
        <h2>Identity &amp; contact</h2>
        {fields(Object.keys(identity))}
      </section>
      <section>{fields(Object.keys(background))}</section>
      {extras.length > 0 && <Fold title="Additional details">{fields(extras)}</Fold>}
    </>
  )
}

const matchLists = {
  target_tracks: 'Target tracks',
  target_locations: 'Target locations',
  high_value_keywords: 'High-value keywords',
  hard_reject_title_keywords: 'Hard-reject title keywords',
} as const

export function MatchingFields({
  value,
  change,
}: {
  value: Matching
  change: (patch: Partial<Matching>) => void
}) {
  return (
    <div className="profile-grid py-3">
      <label className="field">
        Seniority
        <select
          value={value.seniority}
          onChange={(e) => change({ seniority: e.target.value as Matching['seniority'] })}
        >
          {['intern', 'junior', 'mid', 'senior', 'lead'].map((level) => (
            <option key={level} value={level}>
              {label(level)}
            </option>
          ))}
        </select>
      </label>
      <label className="field">
        Max years experience
        <input
          type="number"
          required
          min={0}
          step={1}
          value={Number.isNaN(value.max_years_experience) ? '' : value.max_years_experience}
          onChange={(e) => change({ max_years_experience: e.currentTarget.valueAsNumber })}
        />
      </label>
      {(Object.keys(matchLists) as (keyof typeof matchLists)[]).map((key) => (
        <div key={key} className="field span">
          {matchLists[key]}
          <Tags
            name={matchLists[key]}
            suggestions={key === 'target_tracks' ? tracks : undefined}
            values={value[key] ?? []}
            onChange={(items) => change({ [key]: items })}
          />
        </div>
      ))}
    </div>
  )
}
