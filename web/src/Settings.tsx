import { useEffect, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { ArrowUpRight, Check, FileUp } from 'lucide-react'
import { client, request, useAction, useResource, useSources, useToast } from './api'
import { CandidateFields, MatchingFields, SampleCV, Tags, Timezone } from './ProfileFields'
import type { Mode, Profile, Rules } from './types'
import { Fold, label, Pending, stamp } from './ui'

function Row({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <div className="setting-row">
      <div>
        <strong>{title}</strong>
        {hint && <p className="muted">{hint}</p>}
      </div>
      {children}
    </div>
  )
}
const modes: Record<Mode, [string, string]> = {
  paused: ['Paused', 'Hold automated runs.'],
  draft_only: ['Draft only', 'Prepare CVs and emails for review.'],
  automatic: ['Automatic', 'Send eligible applications within your limits.'],
}
const days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const keywords = ['allow_title_exceptions', 'hard_reject_body_patterns'] as const
function RulesForm({ value: r, change }: { value: Rules; change: (v: Rules) => void }) {
  const sources = useSources()
  const s = r.schedule
  function update(patch: Partial<Rules>) {
    change({ ...r, ...patch })
  }
  function schedule(patch: Partial<Rules['schedule']>) {
    update({ schedule: { ...s, ...patch } })
  }
  function numeric(
    key: 'daily_send_cap' | 'shortlist_score' | 'min_spacing_minutes' | 'company_cooldown_days',
  ) {
    return (
      <input
        aria-label={label(key)}
        type="number"
        min="0"
        max={key === 'shortlist_score' ? 10 : undefined}
        step={key === 'shortlist_score' ? 0.1 : 1}
        required
        value={Number.isNaN(r[key]) ? '' : r[key]}
        onChange={(e) => update({ [key]: e.currentTarget.valueAsNumber })}
      />
    )
  }
  const dayLabel = s.days.length === 7 ? 'day' : s.days.join(', ') || 'Choose days'
  return (
    <>
      <fieldset>
        <legend>Automation mode</legend>
        <div className="mode-grid">
          {(Object.entries(modes) as [Mode, [string, string]][]).map(
            ([value, [name, description]]) => {
              const checked = (r.paused ? 'paused' : r.mode) === value
              return (
                <label className={checked ? 'chosen' : ''} key={value}>
                  <div className="row">
                    <input
                      name="mode"
                      type="radio"
                      checked={checked}
                      onChange={() =>
                        update({
                          mode:
                            value === 'paused'
                              ? r.mode === 'paused'
                                ? 'draft_only'
                                : r.mode
                              : value,
                          paused: value === 'paused',
                        })
                      }
                    />
                    <strong>{name}</strong>
                  </div>
                  <p>{description}</p>
                </label>
              )
            },
          )}
        </div>
      </fieldset>
      <section>
        <h2>Fit and sending limits</h2>
        <Row title="Minimum fit score" hint="Required for automatic submission.">
          <div className="row">
            <input
              type="range"
              aria-label="Minimum fit score"
              min={0}
              max={10}
              step={0.1}
              value={r.min_llm_score}
              onChange={(e) => update({ min_llm_score: +e.target.value })}
            />
            <output>{r.min_llm_score.toFixed(1)}/10</output>
          </div>
        </Row>
        <Row title="Shortlist score" hint="Minimum score for review.">
          {numeric('shortlist_score')}
        </Row>
        <Row title="Daily send cap" hint={r.used_today + ' used today'}>
          {numeric('daily_send_cap')}
        </Row>
        <Row title="Minimum spacing" hint="Minutes between applications.">
          {numeric('min_spacing_minutes')}
        </Row>
        <Row title="Company cooldown" hint="Days before applying to the same company again.">
          {numeric('company_cooldown_days')}
        </Row>
        <Row title="Send window">
          <div className="row flex-wrap">
            <input
              required
              type="time"
              aria-label="Window start"
              value={r.send_window_start}
              onChange={(e) => update({ send_window_start: e.target.value })}
            />
            to
            <input
              required
              type="time"
              aria-label="Window end"
              value={r.send_window_end}
              onChange={(e) => update({ send_window_end: e.target.value })}
            />
          </div>
        </Row>
      </section>
      <section>
        <div className="row justify-between">
          <h2>Schedule</h2>
          <label className="row">
            <input
              type="checkbox"
              checked={s.enabled}
              onChange={(e) => schedule({ enabled: e.target.checked })}
            />
            Enabled
          </label>
        </div>
        <div className="schedule row flex-wrap">
          Run every
          <details>
            <summary>{dayLabel}</summary>
            <div className="days">
              {days.map((day) => (
                <label key={day} className="row">
                  <input
                    type="checkbox"
                    checked={s.days.includes(day)}
                    onChange={(e) =>
                      schedule({
                        days: days.filter((d) =>
                          d === day ? e.target.checked : s.days.includes(d),
                        ),
                      })
                    }
                  />
                  {day}
                </label>
              ))}
            </div>
          </details>
          at{' '}
          <input
            required
            type="time"
            aria-label="Schedule time"
            value={s.time}
            onChange={(e) => schedule({ time: e.target.value })}
          />
          in{' '}
          <Timezone
            name="Schedule time zone"
            value={s.timezone}
            change={(timezone) => schedule({ timezone })}
          />
        </div>
        {s.enabled && s.next_run_at && (
          <p className="muted mt-2">Next scheduled run · {stamp(s.next_run_at)}</p>
        )}
      </section>
      <section>
        <h2>Protected companies</h2>
        <p className="muted mb-3">Always ask for approval before applying to these companies.</p>
        <Tags
          name="protected companies"
          values={r.protected_companies}
          onChange={(v) => update({ protected_companies: v })}
        />
      </section>
      <section>
        <h2>Discovery and matching</h2>
        <MatchingFields value={r} change={update} />
        <Fold title="Enabled sources">
          <div className="grid grid-cols-2 gap-3 py-2">
            {sources.data?.sources.map((src) => (
              <label key={src.id} className="row">
                <input
                  type="checkbox"
                  checked={r.enabled_sources.includes(src.id)}
                  onChange={(e) =>
                    update({
                      enabled_sources: e.target.checked
                        ? [...r.enabled_sources, src.id]
                        : r.enabled_sources.filter((x) => x !== src.id),
                    })
                  }
                />
                {src.name}
              </label>
            )) || <Pending query={sources} />}
          </div>
        </Fold>
        {keywords.map((key) => (
          <Fold key={key} title={label(key) + ' · ' + r[key].length}>
            <Tags name={key} values={r[key]} onChange={(v) => update({ [key]: v })} />
          </Fold>
        ))}
        <Fold title="Salary expectations">
          {(['salary_expectation_local', 'salary_expectation_remote'] as const).map((key) => (
            <label key={key} className="field mb-3">
              {key === 'salary_expectation_local' ? 'Local' : 'Remote'}
              <input
                placeholder="Amount, currency and pay period"
                value={r[key] ?? ''}
                onChange={(e) => update({ [key]: e.target.value })}
              />
            </label>
          ))}
        </Fold>
      </section>
    </>
  )
}
export function Settings({ profile = false }: { profile?: boolean }) {
  const path = profile ? 'profile' : 'rules'
  const query = useResource<Rules | Profile>(path)
  const [draft, setDraft] = useState<Rules | Profile>()
  const [baseline, setBaseline] = useState<Rules | Profile>()
  function edit(next: Rules | Profile) {
    if (!baseline) setBaseline(query.data)
    setDraft(next)
  }
  const [generation, setGeneration] = useState(0)
  const toast = useToast()
  const dirty = !!draft && JSON.stringify(draft) !== JSON.stringify(baseline)
  const value = draft ?? query.data
  function discard() {
    setBaseline(undefined)
    setDraft(undefined)
    setGeneration((n) => n + 1)
  }
  const save = useAction(
    async () => {
      if (!profile) {
        const r = value as Rules
        const original = baseline as Rules
        const latest = query.data as Rules
        if (original.paused !== latest.paused || original.mode !== latest.mode)
          throw new Error(
            'Autopilot changed while you were editing. Discard changes and review the current mode before saving.',
          )
        if (r.schedule.enabled && !r.schedule.days.length)
          throw new Error('Select at least one day for the schedule.')
        try {
          new Intl.DateTimeFormat('en', { timeZone: r.schedule.timezone })
        } catch {
          throw new Error('Choose a valid time zone.')
        }
      }
      return request<Rules | Profile>(path, 'PUT', value)
    },
    (result) => {
      client.setQueryData([path, path], result)
      discard()
      toast('Changes saved')
    },
    [path, 'overview', 'sources', 'onboarding'],
  )
  useEffect(() => {
    if (!dirty) return
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault()
      e.returnValue = true
    }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [dirty])
  if (!value) return <Pending query={query} />
  return (
    <form
      className="settings"
      onSubmit={(e) => {
        e.preventDefault()
        if (dirty && !save.isPending) save.mutate()
      }}
    >
      <div className="row justify-between mb-6">
        <h1>{profile ? 'Candidate profile' : 'Autopilot rules'}</h1>
        <Link className="link row" to={profile ? '/rules' : '/rules/profile'}>
          {profile ? 'Rules' : 'Edit profile'}
          <ArrowUpRight />
        </Link>
      </div>
      {profile && (
        <div className="row flex-wrap">
          <Link to="/onboarding" className="btn" title="Upload / Re-import CV">
            <FileUp />
            Import New CV
          </Link>
          {typeof (query.data as Profile)?.full_name === 'string' &&
          String((query.data as Profile).full_name).trim() ? (
            <SampleCV>Preview Sample 1-Page CV</SampleCV>
          ) : (
            <span className="muted">Save your name to preview a sample CV.</span>
          )}
        </div>
      )}
      <fieldset disabled={save.isPending} key={generation}>
        {profile ? (
          <CandidateFields value={value as Profile} change={edit} />
        ) : (
          <RulesForm value={value as Rules} change={edit} />
        )}
      </fieldset>
      {dirty && (
        <div className="save row">
          <span className="muted mr-auto">Unsaved changes</span>
          <button type="button" className="btn" disabled={save.isPending} onClick={discard}>
            Discard
          </button>
          <button className="btn primary" disabled={save.isPending}>
            <Check />
            {save.isPending ? 'Saving…' : 'Save changes'}
          </button>
        </div>
      )}
    </form>
  )
}
