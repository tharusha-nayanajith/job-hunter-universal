import { StrictMode, useCallback, useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClientProvider } from '@tanstack/react-query'
import {
  BrowserRouter,
  Navigate,
  NavLink,
  Route,
  Routes,
  useLocation,
  useNavigate,
} from 'react-router-dom'
import {
  Activity,
  BriefcaseBusiness,
  CheckCircle2,
  CircleAlert,
  CircleHelp,
  Command,
  FileUp,
  House,
  Menu,
  PanelLeft,
  Search,
  SlidersHorizontal,
  Unplug,
  UserRound,
  X,
} from 'lucide-react'
import { client, ToastContext, useOnboarding, useOverview, useStream } from './api'
import { Modal, Pill, useKeys } from './ui'
import { PauseControl, pilotLabel } from './Autopilot'
import { Pipeline } from './Pipeline'
import { SourcesPage } from './Sources'
import { Onboarding } from './Onboarding'
import { Settings } from './Settings'
import { Runs } from './Runs'
import mark from '../mark.svg'
import './styles.css'
import './pipeline.css'
import './views.css'

const links = [
  ['/', 'Home', House, 'H'],
  ['/applications', 'Applications', BriefcaseBusiness, 'A'],
  ['/sources', 'Sources', Unplug, 'S'],
  ['/rules', 'Rules', SlidersHorizontal, 'R'],
  ['/runs', 'Runs', Activity, ''],
  ['/rules/profile', 'Profile', UserRound, ''],
  ['/onboarding', 'Import CV', FileUp, ''],
] as const
const shortcuts = [
  ['Command menu', 'Ctrl / ⌘ K'],
  ...links.slice(0, 4).map(([, name, , key]) => ['Go to ' + name, 'G ' + key]),
  ['Search applications', '/'],
  ['Next / previous row', 'J / K'],
  ['Inspect application', 'Enter'],
  ['CV / Email / Receipt', '1 / 2 / 3'],
  ['Close panel', 'Esc'],
  ['Keyboard shortcuts', '?'],
]
function CommandMenu({ close, help }: { close: () => void; help: () => void }) {
  const navigate = useNavigate()
  const [q, setQ] = useState('')
  const [index, setIndex] = useState(0)
  const items = [
    ...links.map(([path, name, Icon, key]) => ({
      name,
      Icon,
      key: key ? 'G ' + key : '',
      action: () => navigate(path),
    })),
    { name: 'Keyboard shortcuts', Icon: CircleHelp, key: '?', action: help },
  ].filter((i) => i.name.toLowerCase().includes(q.toLowerCase()))
  function choose(i: number) {
    if (items[i]) {
      close()
      items[i].action()
    }
  }
  return (
    <Modal title="Command menu" close={close}>
      <div className="search w-full mb-3">
        <Search />
        <input
          autoFocus
          placeholder="Go to a page…"
          aria-label="Search commands"
          value={q}
          onChange={(e) => {
            setQ(e.target.value)
            setIndex(0)
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter') choose(index)
            if (items.length && ['ArrowDown', 'ArrowUp'].includes(e.key)) {
              e.preventDefault()
              setIndex((index + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length)
            }
          }}
        />
      </div>
      {items.map(({ name, Icon, key }, i) => (
        <button
          key={name}
          className={'command ' + (index === i ? 'current' : '')}
          onMouseMove={() => setIndex(i)}
          onClick={() => choose(i)}
        >
          <Icon />
          {name}
          {key && <kbd className="ml-auto">{key}</kbd>}
        </button>
      ))}
      {!items.length && <p>No matching pages</p>}
    </Modal>
  )
}
function App() {
  const { pathname } = useLocation()
  const navigate = useNavigate()
  const [compact, setCompact] = useState(() => localStorage.getItem('compact') === 'true')
  const [mobile, setMobile] = useState(false)
  const [dialog, setDialog] = useState<'command' | 'help' | null>(null)
  const [toast, setToast] = useState<{ message: string; error: boolean } | null>(null)
  const notify = useCallback((message: string, error = false) => setToast({ message, error }), [])
  useEffect(() => {
    if (toast) {
      const t = setTimeout(() => setToast(null), toast.error ? 8000 : 3800)
      return () => clearTimeout(t)
    }
  }, [toast])
  const { data, error } = useOverview()
  const { data: onboarding } = useOnboarding()
  const live = useStream()
  const pilot = data?.autopilot
  const prefix = useRef(0)
  const page = links.find(([href]) => href === pathname)?.[1] || 'Home'
  useEffect(() => {
    document.title = page + ' · Porcelain'
    setMobile(false)
  }, [page])
  useKeys((e) => {
    const key = e.key.toUpperCase()
    if (e.metaKey || e.ctrlKey) {
      if (key === 'K') {
        e.preventDefault()
        setDialog('command')
      }
      return
    }
    if (e.altKey) return
    if (key === 'ESCAPE') setMobile(false)
    if (key === '?') setDialog('help')
    if (Date.now() - prefix.current < 1100) {
      prefix.current = 0
      const link = links.find((l) => l[3] === key)
      if (link) {
        e.preventDefault()
        navigate(link[0])
        return
      }
    }
    if (key === 'G') prefix.current = Date.now()
    if (key === '/' && page !== 'Applications') {
      e.preventDefault()
      navigate('/applications', { state: { focusSearch: true } })
    }
  })
  const close = () => setDialog(null)
  const nav = (start: number, end: number) =>
    links.slice(start, end).map(([path, name, Icon]) => (
      <NavLink
        key={path}
        to={path}
        end
        aria-label={name}
        title={name}
        onClick={() => setMobile(false)}
      >
        <Icon />
        <span>{name}</span>
        {name === 'Applications' && !!data?.kpis.needs_assist && <b>{data.kpis.needs_assist}</b>}
      </NavLink>
    ))
  return (
    <ToastContext.Provider value={notify}>
      <div className={'shell ' + (compact ? 'compact ' : '') + (mobile ? 'mobile-open' : '')}>
        {mobile && (
          <button
            className="backdrop"
            aria-label="Close navigation"
            onClick={() => setMobile(false)}
          />
        )}
        <aside className="sidebar">
          <div className="brand">
            <img src={mark} alt="" width={27} />
            <span>Porcelain</span>
          </div>
          <nav>{nav(0, 4)}</nav>
          <nav className="mt-auto">
            {nav(4, 5)}
            <button
              title="Keyboard shortcuts"
              aria-label="Keyboard shortcuts"
              onClick={() => setDialog('help')}
            >
              <CircleHelp />
              <span>Shortcuts</span>
              <kbd>?</kbd>
            </button>
            <div className="account">
              {nav(5, 6)}
              {onboarding?.candidate_name && (
                <small className="block truncate" title={onboarding.candidate_name}>
                  {onboarding.candidate_name}
                </small>
              )}
            </div>
          </nav>
        </aside>
        <div className="workspace">
          <header className="top">
            <button
              className="icon desktop"
              aria-label="Toggle sidebar"
              title="Toggle sidebar"
              onClick={() => {
                localStorage.setItem('compact', String(!compact))
                setCompact(!compact)
              }}
            >
              <PanelLeft />
            </button>
            <button
              className="icon hamburger"
              aria-label="Open navigation"
              onClick={() => setMobile(true)}
            >
              <Menu />
            </button>
            <span className="crumb">{page}</span>
            <div className="row ml-auto">
              {error ? (
                <Pill value="error" text="Offline" />
              ) : (
                pilot && (
                  <span title={live ? 'Live updates connected' : 'Reconnecting to live updates'}>
                    <Pill
                      value={pilot.paused ? 'paused' : pilot.state}
                      text={pilotLabel(pilot, true)}
                    />
                  </span>
                )
              )}
              {pilot && pathname !== '/' && <PauseControl pilot={pilot} small />}
              <button
                className="btn cmd"
                aria-label="Command menu"
                title="Command menu"
                onClick={() => setDialog('command')}
              >
                <Command />
                <span>Menu</span>
                <kbd>{/Mac/.test(navigator.platform) ? '⌘' : 'Ctrl'} K</kbd>
              </button>
            </div>
          </header>
          <main key={pathname}>
            <Routes>
              <Route path="/" element={<Pipeline home />} />
              <Route path="/applications" element={<Pipeline />} />
              <Route path="/onboarding" element={<Onboarding />} />
              <Route path="/sources" element={<SourcesPage />} />
              <Route path="/rules" element={<Settings />} />
              <Route path="/rules/profile" element={<Settings profile />} />
              <Route path="/runs" element={<Runs />} />
              <Route path="*" element={<Navigate replace to="/" />} />
            </Routes>
          </main>
        </div>
      </div>
      {dialog === 'command' && <CommandMenu close={close} help={() => setDialog('help')} />}
      {dialog === 'help' && (
        <Modal title="Keyboard shortcuts" close={close}>
          {shortcuts.map(([name, key]) => (
            <div key={name} className="row justify-between py-2">
              <span>{name}</span>
              <kbd>{key}</kbd>
            </div>
          ))}
        </Modal>
      )}
      {toast && (
        <div
          className={'toast ' + (toast.error ? 'failure' : '')}
          role={toast.error ? 'alert' : 'status'}
        >
          {toast.error ? <CircleAlert /> : <CheckCircle2 />}
          {toast.message}
          <button className="icon" aria-label="Dismiss" onClick={() => setToast(null)}>
            <X />
          </button>
        </div>
      )}
    </ToastContext.Provider>
  )
}
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={client}>
      <BrowserRouter>
        <App />
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
)
