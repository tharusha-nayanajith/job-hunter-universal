import { useEffect, useRef, useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { ArrowRight, Check, CircleCheck, FileText, FileUp, Info, LoaderCircle } from 'lucide-react'
import { client, refresh, request, useOnboarding } from './api'
import { CandidateFields, MatchingFields, SampleCV } from './ProfileFields'
import type { OnboardingStatus, ParsedCV } from './types'

const packs = [
  {
    name: 'Global sources',
    sources: {
      ashby: 'Ashby',
      greenhouse: 'Greenhouse',
      lever: 'Lever',
      himalayas: 'Himalayas',
      remotive: 'Remotive',
      hn_hiring: 'HN Who’s Hiring',
    },
  },
  {
    name: 'Sri Lanka regional pack',
    sources: {
      'itpro.lk': 'ITPro.lk',
      'topjobs.lk': 'TopJobs.lk',
      rekiya: 'Rekiya',
    },
  },
]

function SourcePacks({
  selected,
  change,
}: {
  selected: string[]
  change: (ids: string[]) => void
}) {
  return (
    <section>
      <h2>Source packs</h2>
      <p className="muted">
        Choose where to look for jobs. Your CV determines the initial selection.
      </p>
      {packs.map((pack) => (
        <fieldset key={pack.name} className="source-pack">
          <legend>{pack.name}</legend>
          <div className="grid grid-cols-2 sm:grid-cols-3 gap-3">
            {Object.entries(pack.sources).map(([id, name]) => (
              <label key={id} className="row">
                <input
                  type="checkbox"
                  value={id}
                  checked={selected.includes(id)}
                  onChange={(e) =>
                    change(e.target.checked ? [...selected, id] : selected.filter((x) => x !== id))
                  }
                />
                {name}
              </label>
            ))}
          </div>
        </fieldset>
      ))}
      {!selected.length && (
        <p className="muted mt-3" role="status">
          Select at least one source. The service keeps your existing sources if this list is empty.
        </p>
      )}
    </section>
  )
}

type Review = ParsedCV['profile'] & { enabled_sources: string[] }

export function Onboarding() {
  const { data: status } = useOnboarding()
  const [paste, setPaste] = useState(false)
  const [text, setText] = useState('')
  const [file, setFile] = useState<File>()
  const [fileError, setFileError] = useState('')
  const [dragging, setDragging] = useState(false)
  const [review, setReview] = useState<Review>()
  const heading = useRef<HTMLHeadingElement>(null)
  const parse = useMutation({
    mutationFn: () => {
      if (paste)
        return request<ParsedCV>('onboarding/parse-cv', 'POST', {
          raw_text: text.trim(),
          filename: 'cv.txt',
        })
      const form = new FormData()
      form.append('file', file!)
      return request<ParsedCV>('onboarding/parse-cv', 'POST', form)
    },
    onSuccess: ({ profile, suggested_sources, suggested_timezone }) => {
      setReview({
        ...profile,
        candidate: {
          ...profile.candidate,
          timezone: profile.candidate.timezone || suggested_timezone || 'UTC',
        },
        enabled_sources: suggested_sources,
      })
    },
  })
  const apply = useMutation({
    mutationFn: ({ candidate, preferences, enabled_sources }: Review) =>
      request<{ status: OnboardingStatus }>('onboarding/apply', 'POST', {
        candidate,
        preferences,
        enabled_sources,
        timezone: candidate.timezone,
      }),
    onSuccess: ({ status }) => {
      client.setQueryData(['onboarding', 'onboarding/status'], status)
      refresh(['onboarding', 'profile', 'rules', 'sources', 'overview'])
      setFile(undefined)
      setText('')
      setReview(undefined)
      parse.reset()
    },
  })
  const step = apply.isSuccess
    ? 'Profile activated'
    : review
      ? 'Review your profile'
      : 'Import your CV'
  useEffect(() => {
    heading.current?.focus({ preventScroll: true })
    heading.current?.closest('main')?.scrollTo(0, 0)
  }, [step])

  function choose(files: FileList) {
    if (parse.isPending || !files.length) return
    parse.reset()
    const next = files[0]
    const error =
      files.length !== 1
        ? 'Choose one CV at a time.'
        : !/\.(pdf|docx|txt|md)$/i.test(next.name)
          ? 'Choose a PDF, DOCX, TXT or Markdown file.'
          : next.size > 8_000_000
            ? 'Choose a file up to 8 MB.'
            : !next.size
              ? 'This file is empty. Choose another CV.'
              : ''
    setFileError(error)
    setFile(error ? undefined : next)
  }

  const ready = paste ? !!text.trim() : !!file
  return (
    <div className="settings onboarding">
      {apply.isSuccess ? (
        <CircleCheck size={32} className="activated mb-4" />
      ) : (
        <div className="row muted mb-2">
          <span>Step {review ? 2 : 1} of 2</span>
          <span>·</span>
          <span>{review ? (paste ? 'Pasted CV' : file?.name) : 'Upload or paste'}</span>
        </div>
      )}
      <h1 tabIndex={-1} ref={heading}>
        {step}
      </h1>
      {apply.isSuccess ? (
        <>
          <p className="mt-2">Your profile, matching rules, time zone and job sources are saved.</p>
          <div className="row flex-wrap mt-6">
            <SampleCV>Preview 1-Page ATS CV</SampleCV>
            <Link className="btn primary" to="/">
              Go to Command Center
              <ArrowRight />
            </Link>
          </div>
        </>
      ) : review ? (
        <form
          onKeyDown={(e) => {
            // Pressing Enter while editing contact details must not replace a saved profile.
            if (e.key === 'Enter' && e.target instanceof HTMLInputElement) e.preventDefault()
          }}
          onSubmit={(e) => {
            e.preventDefault()
            if (!apply.isPending && review.enabled_sources.length) apply.mutate(review)
          }}
        >
          <p className="muted mt-2">
            Check your details and suggested search settings before saving.
            {status?.configured &&
              ' Saving will replace your current profile, matching preferences and source selection.'}
          </p>
          {parse.data?.warnings.map((warning, i) => (
            <p key={i} className="row cv-notice" role="status">
              <Info />
              {warning}
            </p>
          ))}
          <fieldset disabled={apply.isPending} className="min-w-0">
            <CandidateFields
              value={review.candidate}
              change={(candidate) => setReview({ ...review, candidate })}
            />
            <section>
              <h2>Job matching</h2>
              <MatchingFields
                value={review.preferences}
                change={(patch) =>
                  setReview({ ...review, preferences: { ...review.preferences, ...patch } })
                }
              />
            </section>
            <SourcePacks
              selected={review.enabled_sources}
              change={(enabled_sources) => setReview({ ...review, enabled_sources })}
            />
          </fieldset>
          <div className="save row flex-wrap mt-6">
            {apply.error && (
              <p role="alert" className="error w-full">
                {apply.error.message}
              </p>
            )}
            <button
              type="button"
              className="btn mr-auto"
              disabled={apply.isPending}
              onClick={() => {
                setReview(undefined)
                apply.reset()
                parse.reset()
              }}
            >
              Start over
            </button>
            <button
              className="btn primary"
              disabled={apply.isPending || !review.enabled_sources.length}
            >
              <Check />
              {apply.isPending ? 'Saving…' : 'Save & Activate Profile'}
            </button>
          </div>
        </form>
      ) : (
        <form
          onSubmit={(e) => {
            e.preventDefault()
            if (ready && !parse.isPending) parse.mutate()
          }}
        >
          <p className="muted mt-2">
            We’ll suggest job search settings from your CV. You can edit everything before saving.
          </p>
          <fieldset disabled={parse.isPending} className="min-w-0">
            <div className="row cv-mode" role="group" aria-label="Import method">
              {['Upload file', 'Paste CV text'].map((name, i) => (
                <button
                  key={name}
                  type="button"
                  aria-pressed={paste === !!i}
                  onClick={() => {
                    setPaste(!!i)
                    parse.reset()
                  }}
                >
                  {name}
                </button>
              ))}
            </div>
            {paste ? (
              <textarea
                className="w-full"
                aria-label="CV text"
                rows={12}
                placeholder="Paste the full text of your CV here…"
                value={text}
                onChange={(e) => {
                  setText(e.target.value)
                  if (parse.error) parse.reset()
                }}
              />
            ) : (
              <label
                className={'cv-drop frame' + (dragging ? ' dragging' : '')}
                onDragOver={(e) => {
                  e.preventDefault()
                  setDragging(true)
                }}
                onDragLeave={() => setDragging(false)}
                onDrop={(e) => {
                  e.preventDefault()
                  setDragging(false)
                  choose(e.dataTransfer.files)
                }}
              >
                <input
                  type="file"
                  aria-label="Choose CV file"
                  accept=".pdf,.docx,.txt,.md"
                  onChange={(e) => {
                    if (e.target.files) choose(e.target.files)
                    e.target.value = ''
                  }}
                />
                {file ? <FileText size={30} /> : <FileUp size={30} />}
                <strong>{file ? file.name : 'Drop your CV here'}</strong>
                <span className="muted">
                  {file
                    ? Math.ceil(file.size / 1000) + ' KB'
                    : 'PDF, DOCX, TXT or Markdown · Up to 8 MB'}
                </span>
                <span className="btn small mt-3">
                  {file ? 'Choose another file' : 'Choose file'}
                </span>
              </label>
            )}
            {((!paste && fileError) || parse.error) && (
              <p className="error mt-3" role="alert">
                {parse.error?.message || fileError}
              </p>
            )}
            <div className="row flex-wrap justify-between mt-5">
              <p className="muted">
                {status?.llm_configured
                  ? 'Your configured AI provider may process this CV.'
                  : status
                    ? 'Your CV is parsed locally.'
                    : ''}
              </p>
              <button className="btn primary" disabled={!ready || parse.isPending}>
                {parse.isPending ? (
                  <>
                    <LoaderCircle className="spin" />
                    Reading CV…
                  </>
                ) : (
                  <>
                    Review profile
                    <ArrowRight />
                  </>
                )}
              </button>
            </div>
          </fieldset>
        </form>
      )}
    </div>
  )
}
