import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react'
import { LayoutDashboard, Upload, Film, History, Settings as Cog, Loader2, CheckCircle2, XCircle, Info } from 'lucide-react'
import { api } from './api.js'
import Dashboard from './pages/Dashboard.jsx'
import UploadPage from './pages/Upload.jsx'
import ProjectPage from './pages/Project.jsx'
import Editor from './pages/Editor.jsx'
import Exports from './pages/Exports.jsx'
import SettingsPage from './pages/Settings.jsx'
import ProjectsPage from './pages/Projects.jsx'

const AppCtx = createContext(null)
export const useApp = () => useContext(AppCtx)

function parseHash() {
  const h = window.location.hash.replace(/^#/, '') || '/'
  const parts = h.split('/').filter(Boolean)
  return { path: h, parts }
}

export function navigate(to) {
  window.location.hash = to
}

export default function App() {
  const [route, setRoute] = useState(parseHash())
  const [toasts, setToasts] = useState([])
  const [jobs, setJobs] = useState([])
  const [settings, setSettings] = useState(null)
  const [health, setHealth] = useState(null)
  const finished = useRef(new Set())
  const listeners = useRef(new Set())

  useEffect(() => {
    const on = () => setRoute(parseHash())
    window.addEventListener('hashchange', on)
    return () => window.removeEventListener('hashchange', on)
  }, [])

  const toast = useCallback((msg, kind = 'info', ms = 4500) => {
    const id = Math.random().toString(36).slice(2)
    setToasts((t) => [...t, { id, msg, kind }])
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), ms)
  }, [])

  const refreshSettings = useCallback(async () => {
    try { setSettings(await api.get('/api/settings')) } catch (e) { toast(e.message, 'bad') }
  }, [toast])
  const refreshHealth = useCallback(async () => {
    try { setHealth(await api.get('/api/health')) } catch { setHealth({ offline: true }) }
  }, [])

  useEffect(() => { refreshSettings(); refreshHealth() }, [refreshSettings, refreshHealth])

  // Poll the job queue; notify subscribers when a job finishes.
  useEffect(() => {
    let alive = true
    let first = true
    const tick = async () => {
      try {
        const list = await api.get('/api/jobs')
        if (!alive) return
        setJobs(list)
        for (const j of list) {
          if (['done', 'error', 'cancelled'].includes(j.status) && !finished.current.has(j.id)) {
            finished.current.add(j.id)
            if (first) continue
            listeners.current.forEach((fn) => fn(j))
            if (j.status === 'error') toast(`${j.title} failed: ${j.error?.split('\n')[0]}`, 'bad', 8000)
            else if (j.status === 'done' && j.kind === 'export') toast(`Exported: ${j.result?.path?.split('/').pop()}`, 'good')
            else if (j.status === 'done' && j.kind === 'analyze') toast(`${j.title.replace('Analyze', 'Finished analyzing')}`, 'good')
          }
        }
        first = false
      } catch { /* server offline: keep trying */ }
    }
    tick()
    const iv = setInterval(tick, 1000)
    return () => { alive = false; clearInterval(iv) }
  }, [toast])

  const onJobDone = useCallback((fn) => {
    listeners.current.add(fn)
    return () => listeners.current.delete(fn)
  }, [])

  const ctx = { toast, jobs, settings, setSettings, refreshSettings, health, refreshHealth, onJobDone }
  const [p0, p1, p2, p3] = route.parts

  let page
  if (!p0) page = <Dashboard />
  else if (p0 === 'new') page = <UploadPage />
  else if (p0 === 'projects') page = <ProjectsPage />
  else if (p0 === 'project' && p1 && p2 === 'clip' && p3) page = <Editor key={p3} pid={p1} cid={p3} />
  else if (p0 === 'project' && p1) page = <ProjectPage key={p1} pid={p1} />
  else if (p0 === 'exports') page = <Exports />
  else if (p0 === 'settings') page = <SettingsPage />
  else page = <div className="page"><h1>Not found</h1></div>

  const active = jobs.filter((j) => j.status === 'running' || j.status === 'queued')
  const nav = [
    ['/', 'Dashboard', LayoutDashboard, !p0],
    ['/new', 'New video', Upload, p0 === 'new'],
    ['/projects', 'Projects', Film, p0 === 'projects' || p0 === 'project'],
    ['/exports', 'Export history', History, p0 === 'exports'],
    ['/settings', 'Settings', Cog, p0 === 'settings'],
  ]

  return (
    <AppCtx.Provider value={ctx}>
      <div className="app">
        <aside className="sidebar">
          <div className="brand">
            <div className="brand-logo">
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="white" strokeWidth="2.2"><rect x="7" y="2" width="10" height="20" rx="2" /><path d="M10.5 9.5l4 2.5-4 2.5z" fill="white" /></svg>
            </div>
            <div className="brand-name">ClipGenius AI<small>Local · Free · Private</small></div>
          </div>
          {nav.map(([to, label, Icon, on]) => (
            <button key={to} className={`nav-item ${on ? 'active' : ''}`} onClick={() => navigate(to)}>
              <Icon size={17} /> {label}
            </button>
          ))}
          <div className="nav-spacer" />
          {active.length > 0 && (
            <div className="jobs-mini">
              <div className="small faint">Queue · {active.length} job{active.length > 1 ? 's' : ''}</div>
              {active.slice(0, 3).map((j) => (
                <div key={j.id} className="job" onClick={() => j.project_id && navigate(`/project/${j.project_id}`)}>
                  <div className="spread"><span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{j.title}</span>
                    {j.status === 'running' ? <Loader2 size={13} className="spin" /> : <span className="faint">queued</span>}</div>
                  <div className="progress sm"><div style={{ width: `${(j.progress || 0) * 100}%` }} /></div>
                </div>
              ))}
            </div>
          )}
          {health?.offline && <div className="alert bad small" style={{ margin: 8 }}>Server offline</div>}
        </aside>
        <main className="main">{page}</main>
      </div>
      <div className="toasts">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.kind}`}>
            {t.kind === 'bad' ? <XCircle size={18} color="#ef4444" /> : t.kind === 'good' ? <CheckCircle2 size={18} color="#22c55e" /> : <Info size={18} color="#8b5cf6" />}
            <div style={{ fontSize: 13 }}>{t.msg}</div>
          </div>
        ))}
      </div>
    </AppCtx.Provider>
  )
}
