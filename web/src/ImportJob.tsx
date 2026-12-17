import { useState } from 'react'
import { useMutation } from '@tanstack/react-query'
import { Link2 } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { client, refresh, request } from './api'
import type { Detail, ImportJobRequest } from './types'
import { Modal } from './ui'

function ImportDialog({ close }: { close: () => void }) {
  const navigate = useNavigate()
  const save = useMutation({
    mutationFn: (form: FormData) => {
      const raw = String(form.get('url')).trim()
      const url = /^[a-z][\w+.-]*:/i.test(raw) ? raw : 'https://' + raw
      if (!URL.canParse(url) || !/^https?:\/\//i.test(url) || !new URL(url).hostname.includes('.'))
        throw new Error('Enter a vacancy URL, such as https://example.com/jobs/12345.')
      const body: ImportJobRequest = { url }
      for (const key of ['title', 'company', 'location', 'notes'] as const) {
        const value = String(form.get(key) || '').trim()
        if (value) body[key] = value
      }
      return request<Detail>('jobs/import', 'POST', body)
    },
    onSuccess: (job) => {
      client.setQueryData(['job', 'jobs/' + job.id], job)
      refresh(['jobs', 'sources', 'overview'])
      close()
      navigate('/applications?job=' + job.id)
    },
  })
  return (
    <Modal title="Import vacancy URL" close={() => !save.isPending && close()}>
      <form
        className="grid gap-4"
        onSubmit={(e) => {
          e.preventDefault()
          if (!save.isPending) save.mutate(new FormData(e.currentTarget))
        }}
      >
        <label className="field">
          Vacancy URL
          <input
            autoFocus
            required
            name="url"
            inputMode="url"
            autoComplete="url"
            placeholder="https://example.com/jobs/12345"
            aria-describedby="import-hint"
          />
        </label>
        <p id="import-hint" className="muted -mt-2">
          Paste a link from a job board or company careers page.
        </p>
        <fieldset className="grid gap-3 min-w-0">
          <legend className="muted mb-2">Optional details</legend>
          <label className="field">
            Title
            <input name="title" />
          </label>
          <div className="grid grid-cols-2 gap-3">
            <label className="field">
              Company
              <input name="company" />
            </label>
            <label className="field">
              Location
              <input name="location" />
            </label>
          </div>
          <label className="field">
            Notes
            <textarea rows={3} name="notes" />
          </label>
        </fieldset>
        {save.error && (
          <p className="error" role="alert">
            {save.error.message}
          </p>
        )}
        <div className="row justify-end">
          <button type="button" className="btn" disabled={save.isPending} onClick={close}>
            Cancel
          </button>
          <button className="btn primary" disabled={save.isPending}>
            {save.isPending ? 'Importing…' : 'Import vacancy'}
          </button>
        </div>
      </form>
    </Modal>
  )
}

export function ImportJob() {
  const [open, setOpen] = useState(false)
  return (
    <>
      <button className="btn" onClick={() => setOpen(true)}>
        <Link2 />
        Import URL
      </button>
      {open && <ImportDialog close={() => setOpen(false)} />}
    </>
  )
}
