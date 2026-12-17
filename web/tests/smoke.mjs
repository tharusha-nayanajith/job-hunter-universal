// Exercise the production bundle without a server, credentials, or outgoing requests.
import { chromium } from 'playwright-core'
import { readFile, mkdir } from 'node:fs/promises'
import assert from 'node:assert/strict'

const browser = await chromium.launch({
  channel: process.env.CHROME_CHANNEL || 'chrome',
  headless: true,
})
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } })
  page.setDefaultTimeout(4500)
  const errors = [],
    writes = []
  page.on('pageerror', (e) => {
    console.error(e)
    errors.push(e.message)
  })
  const now = new Date().toISOString()
  const companies = [
    'Centrion Lanka',
    'Arc Systems',
    'Redwood Labs',
    'Northshore',
    'Caldera',
    'Slate Digital',
    'Mercury Works',
    'Grain Studio',
    'Island Software',
  ]
  const jobs = companies.map((company, i) => ({
    id: i + 1,
    company,
    title: [
      'Junior MERN Stack Developer',
      'Software Engineer',
      'Applied AI Engineer',
      'Product Management Intern',
    ][i % 4],
    source: ['itpro.lk', 'topjobs.lk', 'ashby'][i % 3],
    channel: i === 1 ? 'captcha_portal' : 'direct_email',
    status: ['drafted', 'needs_review', 'applied', 'replied', 'rejected'][i % 5],
    reject_reason: i === 4 ? 'Requires 5 years of experience' : '',
    updated_at: new Date(Date.now() - i * 3900000).toISOString(),
    llm_score: 9 - i / 4,
    has_cv: i === 1,
    cv_url: i === 1 ? '/api/jobs/2/cv' : '',
    cv_filename: 'sample.pdf',
    cv_size_bytes: 10000,
    cv_pages: 1,
    prefill_available: i === 1,
    prefill_mode: i === 1 ? 'fill' : 'unavailable',
    prefill_reason: 'Review before submitting.',
    email_verified: i === 0,
    duplicate_of: i === 1 ? 3 : null,
    url: 'https://example.org',
    timeline: [{ timestamp: now, label: 'Job discovered', outcome: 'success' }],
    email_events: [],
    email_preview: {
      from_email: 'sender@example.org',
      to_email: 'jobs@example.org',
      subject: 'Job application',
      body_text: 'My application',
    },
  }))
  const autopilot = {
    mode: 'draft_only',
    state: 'draft_mode',
    paused: false,
    next_scheduled_run: now,
  }
  const overview = {
    autopilot,
    kpis: {
      auto_sent_today: 3,
      daily_cap: 10,
      needs_assist: 9,
      replies_count: 2,
      interviews_count: 1,
      filtered_today: 26,
      top_reject_reason: 'Seniority / 3+ years',
    },
    recent_activity: jobs,
  }
  const sources = {
    connections: [
      {
        id: 'smtp_imap',
        name: 'Gmail SMTP & IMAP (App Password)',
        status: 'connected',
        account: 'mail@example.org',
        can_sync_replies: true,
      },
      { id: 'gmail_oauth', name: 'Gmail API (OAuth 2.0)', status: 'unconfigured' },
      { id: 'open_ats', name: 'Open ATS & Direct Forms', status: 'connected' },
    ],
    sources: ['itpro.lk', 'topjobs.lk', 'ashby', 'rooster.jobs'].map((id, i) => ({
      id,
      name: id,
      region: i === 2 ? 'global' : 'sri_lanka',
      discovery_mode: ['api', 'authorized_feed', 'api', 'manual_import'][i],
      can_scan: i !== 3,
      search_url: i === 3 ? 'https://rooster.jobs/jobs' : '',
      health: 'healthy',
      last_scan_at: now,
      total_jobs: 183,
      new_today: 4,
      qualified_jobs: 41,
      direct_email_jobs: 25,
      applied_jobs: 3,
      enabled: true,
    })),
  }
  const run = {
    id: 1,
    stage: 'review',
    status: 'running',
    run_type: 'collect',
    started_at: now,
    trigger: 'manual',
    events: [
      {
        id: 2,
        timestamp: now,
        stage: 'review',
        outcome: 'success',
        message: 'Reviewed application',
      },
    ],
  }
  const parsed = {
    ok: true,
    warnings: ['Check your contact details.'],
    suggested_sources: ['ashby', 'rekiya'],
    suggested_timezone: 'America/Toronto',
    profile: {
      candidate: {
        full_name: 'Test Candidate',
        email: 'candidate@example.org',
        skills: { Tools: ['Python', 'Go'] },
        experience: [{ title: 'Data analyst', company: 'Research Studio' }],
        projects: [{ name: 'Reporting tool', year: '2026' }],
        education: [{ degree: 'Statistics', institution: 'Sample College' }],
      },
      preferences: {
        seniority: 'mid',
        max_years_experience: 5,
        target_tracks: ['data_analytics'],
        target_locations: ['Remote'],
        high_value_keywords: ['analysis'],
        hard_reject_title_keywords: ['lead'],
        remote_preference: 'remote_only',
      },
    },
  }
  const responses = {
    'onboarding/status': {
      configured: false,
      candidate_name: '',
      llm_configured: false,
      tracks: [],
    },
    overview,
    sources,
    rules: {
      mode: 'draft_only',
      min_llm_score: 8.2,
      shortlist_score: 7.5,
      daily_send_cap: 10,
      used_today: 3,
      min_spacing_minutes: 5,
      company_cooldown_days: 14,
      send_window_start: '08:30',
      send_window_end: '19:00',
      protected_companies: ['Example'],
      enabled_sources: [],
      seniority: 'junior',
      max_years_experience: 3,
      target_locations: ['Remote'],
      salary_expectation_local: '',
      salary_expectation_remote: '',
      target_tracks: [],
      hard_reject_title_keywords: [],
      hard_reject_body_patterns: [],
      high_value_keywords: [],
      allow_title_exceptions: [],
      schedule: {
        enabled: true,
        time: '08:30',
        timezone: 'Pacific/Auckland',
        days: ['Mon', 'Thu'],
      },
    },
    profile: {
      full_name: 'Sample Candidate',
      experience: [{ title: 'Developer', stack: ['TypeScript'] }],
    },
    runs: { items: [run] },
    'runs/1': run,
  }
  let refreshes = 0
  let prefillError
  const imported = {
    ...jobs[1],
    id: 10,
    company: 'Imported Company',
    duplicate_of: null,
    prefill_mode: 'open_only',
    has_cv: false,
    cv_url: '',
  }
  await page.route('**/*', async (route) => {
    const req = route.request(),
      url = new URL(req.url()),
      key = url.pathname.slice(5)
    assert.equal(url.origin, 'https://porcelain.test')
    if (!url.pathname.startsWith('/api/')) {
      const path = url.pathname.startsWith('/assets/') ? url.pathname : '/index.html'
      return route.fulfill({ path: 'dist' + path })
    }
    if (key === 'stream')
      return route.fulfill({
        contentType: 'text/event-stream',
        body: 'retry: 60000\nevent: run.log\ndata: {}\n\n',
      })
    if (req.method() !== 'GET') {
      const multipart = req.headers()['content-type']?.startsWith('multipart/form-data; boundary=')
      const body = multipart ? req.postData() : req.postDataJSON()
      writes.push({ key, body })
      if (key === 'onboarding/parse-cv') {
        assert.equal(req.method(), 'POST')
        if (body.raw_text === 'Unreadable')
          return route.fulfill({ status: 422, json: { detail: 'Could not read CV.' } })
        return route.fulfill({ json: parsed })
      }
      if (key === 'onboarding/apply') {
        assert.equal(req.method(), 'POST')
        responses.profile = body.candidate
        const status = (responses['onboarding/status'] = {
          configured: true,
          candidate_name: body.candidate.full_name,
          tracks: body.preferences.target_tracks,
        })
        return route.fulfill({
          json: {
            ok: true,
            status,
            profile: { candidate: body.candidate, preferences: body.preferences },
          },
        })
      }
      if (key === 'jobs/import') {
        assert.equal(req.method(), 'POST')
        return route.fulfill({ status: body.title ? 201 : 200, json: imported })
      }
      if (key.endsWith('/prefill-browser')) {
        assert.equal(req.method(), 'POST')
        const job_id = +key.split('/')[1]
        if (prefillError)
          return route.fulfill({
            status: 409,
            json: { ok: false, job_id, code: prefillError, error: 'Fixture error' },
          })
        return route.fulfill({
          json: {
            ok: true,
            job_id,
            request_id: body.request_id,
            submitted: false,
            browser_open: true,
            status: job_id === 10 ? 'opened_only' : 'needs_user',
            adapter: 'rooster',
            destination_host: 'rooster.jobs',
            filled_fields: job_id === 10 ? [] : ['full_name', 'email'],
            unfilled_fields: [],
            cv_attached: body.attach_cv,
            cv_filename: body.attach_cv ? 'sample.pdf' : '',
            gates: ['captcha', 'login', 'protected_company', 'submit'],
            message: 'Review in Chrome.',
          },
        })
      }
      if (key === 'autopilot/pause') autopilot.paused = true
      if (key === 'jobs/1/build-cv')
        Object.assign(jobs[0], {
          has_cv: true,
          cv_url: '/api/jobs/1/cv',
          cv_pages: 1,
          cv_filename: 'sample.pdf',
          cv_size_bytes: 10000,
        })
      if (key === 'jobs/10/build-cv')
        Object.assign(imported, { has_cv: true, cv_url: '/api/jobs/10/cv' })
      if (req.method() === 'PUT') responses[key] = body
      return route.fulfill({
        json: req.method() === 'PUT' ? body : { ok: true, run_id: 1, status: 'dry_run' },
      })
    }
    if (key === 'jobs/10') return route.fulfill({ json: imported })
    if (key.endsWith('/cv')) return route.fulfill({ contentType: 'text/html', body: 'CV fixture' })
    if (key === 'overview') refreshes++
    if (key === 'jobs') {
      const tab = url.searchParams.get('tab')
      const items = tab === 'assist' ? [jobs[1]] : tab === 'rejected' ? [jobs[4]] : jobs
      return route.fulfill({
        json: {
          items,
          total: items.length,
          counts: { all: 9, review: 3, rejected: 1, replies: 1, auto_sent: 3, assist: 1 },
        },
      })
    }
    const json = key.startsWith('jobs/') ? jobs[+key.split('/')[1] - 1] : responses[key]
    if (!json) throw Error('Unexpected endpoint ' + key)
    return route.fulfill({ json })
  })
  const press = (k) => page.keyboard.press(k)
  const button = (name) => page.getByRole('button', { name, exact: true })
  const click = (name) => button(name).first().click()
  const go = async (path) => {
    await page.goto('https://porcelain.test' + path)
    await page.evaluate(() => document.fonts.ready)
  }
  await mkdir('.test-results', { recursive: true })
  async function shot(name) {
    await page.evaluate(() => document.fonts.ready)
    await page.screenshot({ path: '.test-results/' + name + '.png' })
    assert(
      await page.locator('main').evaluate((el) => el.scrollWidth <= el.clientWidth + 1),
      'Overflow in ' + name,
    )
  }
  await go('/')
  await page.getByText(companies[0]).waitFor()
  await shot('home')
  await page.getByRole('link', { name: 'Import CV' }).click()
  await page.waitForURL('**/onboarding')
  await shot('onboarding')
  const pick = page.getByLabel('Choose CV file')
  const drop = await page.evaluateHandle(() => {
    const transfer = new DataTransfer()
    transfer.items.add(new File(['Fixture'], 'dropped.pdf', { type: 'application/pdf' }))
    return transfer
  })
  await pick.dispatchEvent('drop', { dataTransfer: drop })
  await page.getByText('dropped.pdf').waitFor()
  await drop.dispose()
  await pick.setInputFiles({
    name: 'cv.exe',
    mimeType: 'application/octet-stream',
    buffer: Buffer.from('fixture'),
  })
  await page.getByText('Choose a PDF, DOCX, TXT or Markdown file.').waitFor()
  assert(await button('Review profile').isDisabled())
  await pick.setInputFiles({
    name: 'cv.md',
    mimeType: 'text/markdown',
    buffer: Buffer.from('Fixture CV content'),
  })
  await click('Review profile')
  await page.getByText(parsed.warnings[0]).waitFor()
  assert.equal(writes.at(-1).key, 'onboarding/parse-cv')
  assert.match(writes.at(-1).body, /name="file"; filename="cv.md"/)
  assert.match(writes.at(-1).body, /Fixture CV content/)
  assert(!writes.some((w) => w.key === 'onboarding/apply'))
  await shot('review')
  await click('Start over')
  await click('Paste CV text')
  await page.getByLabel('CV text').fill('Unreadable')
  await click('Review profile')
  await page.getByText('Could not read CV.').waitFor()
  await page.getByLabel('CV text').fill('Pasted CV content')
  await click('Review profile')
  await page.getByLabel('Full name').fill('Reviewed Candidate')
  await press('Enter')
  await page.getByText('Data engineering & analytics', { exact: true }).waitFor()
  assert.deepEqual(writes.at(-1).body, { raw_text: 'Pasted CV content', filename: 'cv.txt' })
  assert.equal(await page.getByLabel('Time zone', { exact: true }).inputValue(), 'America/Toronto')
  await page.getByLabel('Time zone', { exact: true }).selectOption('Europe/Berlin')
  await page.getByLabel('Seniority').selectOption('senior')
  await page.getByLabel('Max years experience').fill('8')
  await page.getByLabel('Add to Target locations').fill('Berlin')
  await press('Enter')
  await click('Remove lead')
  assert(await page.getByLabel('Ashby').isChecked())
  assert(await page.getByLabel('Rekiya').isChecked())
  assert(!(await page.getByLabel('Greenhouse').isChecked()))
  await page.getByLabel('Rekiya').uncheck()
  await page.getByLabel('Ashby').uncheck()
  assert(await button('Save & Activate Profile').isDisabled())
  await page.getByLabel('Ashby').check()
  await page.getByLabel('Greenhouse').check()
  await shot('source-packs')
  await click('Save & Activate Profile')
  const preview = page.getByRole('link', { name: 'Preview 1-Page ATS CV' })
  assert.equal(await preview.getAttribute('href'), '/api/profile/sample-cv')
  assert.equal(await preview.getAttribute('target'), '_blank')
  assert.deepEqual(writes.at(-1), {
    key: 'onboarding/apply',
    body: {
      candidate: {
        ...parsed.profile.candidate,
        full_name: 'Reviewed Candidate',
        timezone: 'Europe/Berlin',
      },
      preferences: {
        ...parsed.profile.preferences,
        seniority: 'senior',
        max_years_experience: 8,
        target_locations: ['Remote', 'Berlin'],
        hard_reject_title_keywords: [],
      },
      enabled_sources: ['ashby', 'greenhouse'],
      timezone: 'Europe/Berlin',
    },
  })
  await page.getByRole('link', { name: 'Go to Command Center' }).click()
  await page.getByText('Reviewed Candidate').waitFor()
  assert.equal(await page.getByRole('link', { name: 'Import CV' }).count(), 0)
  await page.getByText(companies[0]).waitFor()
  assert(
    await page
      .getByRole('link', { name: 'Profile' })
      .evaluate((el) => el.getBoundingClientRect().bottom <= innerHeight),
  )
  await press('j')
  await press('Enter')
  await click('Generate CV')
  await page.locator('iframe').waitFor()
  await press('2')
  await page.getByLabel('Email body').fill('Edited')
  await page.getByText('Dry run').click()
  await click('Run test')
  await page.getByText('Dry run complete.', { exact: false }).first().waitFor()
  assert.deepEqual(writes.at(-1).body, {
    to_email: 'jobs@example.org',
    subject: 'Job application',
    body_text: 'Edited',
    dry_run: true,
  })
  await click('Expand')
  await press('3')
  await page.getByText('Job discovered').waitFor()
  await press('Escape')
  await click('Pause autopilot')
  await button('Resume autopilot').waitFor()
  await press('Control+k')
  await page.getByRole('dialog').waitFor()
  await press('Escape')
  await press('g')
  await press('a')
  await page.getByLabel('Search applications').fill('Centrion')
  await page.waitForURL(/q=Centrion/)
  await click('Clear all')
  await page
    .locator('tr[data-job="1"] .channel')
    .getByText('Verified email', { exact: true })
    .waitFor()
  await page.locator('tr[data-job="3"] .channel').getByText('Unverified email').waitFor()
  await page.getByRole('link', { name: 'Duplicate of #3' }).click()
  const inspector = page.getByLabel('Application inspector')
  await inspector.getByText(companies[2]).waitFor()
  await press('Escape')
  await page.locator('tr[data-job="1"]').click()
  await press('2')
  await shot('applications')
  await press('Escape')
  await page.getByRole('button', { name: /1-click assist/ }).click()
  const checkbox = page.getByLabel('Attach 1-page CV PDF')
  await checkbox.waitFor()
  assert(await checkbox.isChecked())
  prefillError = 'BROWSER_BUSY'
  await click('Pre-fill in Chrome')
  await page.getByText(/Chrome is busy/).waitFor()
  const firstRequest = writes.at(-1)
  assert.equal(firstRequest.key, 'jobs/2/prefill-browser')
  assert.deepEqual(Object.keys(firstRequest.body).sort(), ['attach_cv', 'request_id'])
  assert.match(
    firstRequest.body.request_id,
    /^[\da-f]{8}-[\da-f]{4}-4[\da-f]{3}-[89ab][\da-f]{3}-[\da-f]{12}$/,
  )
  assert.equal(firstRequest.body.attach_cv, true)
  prefillError = 'CV_REQUIRED'
  await click('Pre-fill in Chrome')
  await page.getByText(/Generate a one-page CV/).waitFor()
  await button('Rebuild CV').waitFor()
  prefillError = 'CHROME_UNAVAILABLE'
  await click('Pre-fill in Chrome')
  await page.getByText(/Chrome is unavailable/).waitFor()
  await page.getByRole('link', { name: 'Open portal' }).waitFor()
  prefillError = undefined
  await checkbox.uncheck()
  await click('Pre-fill in Chrome')
  await page.getByText('Not attached').waitFor()
  assert.equal(writes.at(-1).body.attach_cv, false)
  assert.notEqual(writes.at(-1).body.request_id, firstRequest.body.request_id)
  await page.getByText(companies[1]).click()
  assert(!(await inspector.getByLabel('Attach 1-page CV PDF').isChecked()))
  await inspector.getByLabel('Attach 1-page CV PDF').check()
  await inspector.getByRole('button', { name: 'Pre-fill in Chrome' }).click()
  await inspector.getByText('Attached · sample.pdf').waitFor()
  for (const text of [
    'Full name, Email',
    'CAPTCHA',
    'Login',
    'Protected company',
    'Submit',
    'rooster.jobs',
  ])
    await inspector.getByText(text, { exact: true }).waitFor()
  assert(!writes.some(({ key }) => key.endsWith('assist-complete')))
  await shot('handoff')
  await press('Escape')
  await click('Mark applied')
  await page.getByText('Marked as applied').waitFor()
  assert.equal(writes.at(-1).key, 'jobs/2/assist-complete')
  await page.getByRole('button', { name: /Rejected/ }).click()
  await click('Reconsider')
  await click('Import URL')
  await page.getByLabel('Vacancy URL', { exact: true }).fill('invalid url')
  await click('Import vacancy')
  await page.getByText(/Enter a vacancy URL/).waitFor()
  assert(!writes.some(({ key }) => key === 'jobs/import'))
  await page.getByLabel('Vacancy URL', { exact: true }).fill('rooster.jobs/jobs/12345')
  await page.getByLabel('Title', { exact: true }).fill('Engineer')
  await page.getByLabel('Company', { exact: true }).fill(imported.company)
  await page.getByLabel('Location', { exact: true }).fill('Colombo')
  await page.getByLabel('Notes', { exact: true }).fill('  Saved  ')
  await shot('import')
  await click('Import vacancy')
  await inspector.getByText(imported.company).waitFor()
  assert.deepEqual(writes.at(-1), {
    key: 'jobs/import',
    body: {
      url: 'https://rooster.jobs/jobs/12345',
      title: 'Engineer',
      company: imported.company,
      location: 'Colombo',
      notes: 'Saved',
    },
  })
  assert(await checkbox.isDisabled())
  assert(!(await checkbox.isChecked()))
  await button('Generate CV').waitFor()
  await click('Open in Chrome')
  await inspector.getByText('No fields').waitFor()
  assert.equal(writes.at(-1).body.attach_cv, false)
  await click('Generate CV')
  await inspector.locator('iframe').waitFor()
  assert(await checkbox.isChecked())
  assert.equal(writes.at(-1).key, 'jobs/10/build-cv')
  await go('/rules')
  await page.getByText('Automatic', { exact: true }).click()
  await shot('rules')
  assert(
    await button('Save changes').evaluate((el) => el.getBoundingClientRect().bottom <= innerHeight),
  )
  await click('Discard')
  const zone = page.getByLabel('Schedule time zone')
  assert.equal(await zone.inputValue(), 'Pacific/Auckland')
  await zone.selectOption('Asia/Singapore')
  await page.getByText('Salary expectations').click()
  await page.getByLabel('Local', { exact: true }).fill('120,000 EUR/year')
  await page.getByLabel('Remote', { exact: true }).fill('8,000 CAD/month')
  await page.getByLabel('Daily send cap', { exact: true }).fill('6')
  await click('Save changes')
  await page.getByText('Changes saved').waitFor()
  assert.equal(responses.rules.salary_expectation_local, '120,000 EUR/year')
  assert.equal(responses.rules.salary_expectation_remote, '8,000 CAD/month')
  assert.equal(responses.rules.schedule.timezone, 'Asia/Singapore')
  await go('/rules/profile')
  assert.equal(
    await page.getByRole('link', { name: 'Preview Sample 1-Page CV' }).getAttribute('href'),
    '/api/profile/sample-cv',
  )
  assert.equal(
    await page.getByRole('link', { name: 'Import New CV' }).getAttribute('href'),
    '/onboarding',
  )
  await page.getByLabel('Full name').fill('Updated')
  await click('Save changes')
  await page.getByText('Changes saved').waitFor()
  assert.equal(responses.profile.experience[0].title, 'Data analyst')
  responses.profile = {}
  await go('/rules/profile')
  await page.getByLabel('Full name').fill('New Candidate')
  await page.getByLabel('Skill category').fill('Tools')
  await click('Add category')
  await page.getByLabel('Add to Tools').fill('Excel')
  await press('Enter')
  for (const [title, action, field] of [
    ['Experience', 'Add experience', 'Title'],
    ['Projects', 'Add project', 'Name'],
    ['Education', 'Add education', 'Degree'],
  ]) {
    await page.getByText(title + ' · 0', { exact: true }).click()
    await click(action)
    await page.getByLabel(field, { exact: true }).fill('New ' + field)
  }
  await click('Save changes')
  await page.getByText('Changes saved').waitFor()
  assert.equal(responses.profile.experience[0].title, 'New Title')
  assert.equal(responses.profile.projects[0].name, 'New Name')
  assert.equal(responses.profile.education[0].degree, 'New Degree')
  assert.deepEqual(responses.profile.skills, { Tools: ['Excel'] })
  await go('/sources')
  const manual = page.getByRole('row').filter({ hasText: 'Manual import' })
  assert(await manual.getByRole('button', { name: 'Scan now' }).isDisabled())
  assert.equal(
    await manual.getByRole('link', { name: 'Browse' }).getAttribute('href'),
    'https://rooster.jobs/jobs',
  )
  await click('Import URL')
  await page.getByLabel('Vacancy URL', { exact: true }).fill('https://xpress.jobs/jobs/view/234')
  await click('Import vacancy')
  await inspector.getByText(imported.company).waitFor()
  assert.deepEqual(writes.at(-1).body, { url: 'https://xpress.jobs/jobs/view/234' })
  await go('/sources')
  await page.getByText('Global', { exact: true }).waitFor()
  await page.getByText('Sri Lanka', { exact: true }).first().waitFor()
  await click('itpro.lk')
  await shot('sources')
  await click('Configure SMTP')
  await page.getByRole('dialog').waitFor()
  await page.getByLabel('Gmail address').fill('sample@example.org')
  await page.getByLabel('App password').fill('fixtureonly')
  await click('Save and test')
  await page.getByRole('dialog').waitFor({ state: 'detached' })
  assert.equal(writes.at(-1).key, 'connections/smtp/configure')
  await click('Test connection')
  await click('Sync replies now')
  await click('Scan now')
  await page.getByText('Reviewed application').waitFor()
  assert.equal(writes.at(-1).body.source, 'itpro.lk')
  await shot('runs')
  await click('Cancel run')
  await page.setViewportSize({ width: 390, height: 844 })
  await go('/')
  await page.getByText(companies[0]).waitFor()
  await shot('mobile')
  await go('/onboarding')
  await shot('mobile-import')
  await click('Paste CV text')
  await page.getByLabel('CV text').fill('Mobile CV content')
  await click('Review profile')
  await page.getByText(parsed.warnings[0]).waitFor()
  await shot('mobile-review')
  await page.getByLabel('Rekiya').scrollIntoViewIfNeeded()
  await shot('mobile-packs')
  await go('/')
  await page.getByText(companies[0]).click()
  await press('2')
  await shot('mobile-email')
  await go('/applications?tab=assist')
  await click('Pre-fill in Chrome')
  await page.getByText('Attached · sample.pdf').waitFor()
  await shot('mobile-assist')
  await page.getByText(companies[1]).click()
  await inspector.getByText('Attached · sample.pdf').waitFor()
  await shot('mobile-handoff')
  await page.setViewportSize({ width: 1024, height: 768 })
  await go('/applications?tab=assist')
  await page.locator('tr[data-job]').first().waitFor()
  await shot('tablet')
  await go('/rules')
  await page.getByLabel('Daily send cap').fill('5')
  await page.getByText('Paused', { exact: true }).last().click()
  await click('Save changes')
  await page.getByText('Changes saved').waitFor()
  assert.equal(responses.rules.paused, true)
  assert.equal(responses.rules.mode, 'draft_only')
  assert.deepEqual(errors, [])
  assert(refreshes > 1)
  console.log(
    'All seven routes passed. Intercepted mutations:',
    writes.map((w) => w.key),
  )
} finally {
  await browser.close()
}
