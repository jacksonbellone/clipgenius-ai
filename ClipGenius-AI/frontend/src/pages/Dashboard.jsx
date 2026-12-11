import { useEffect, useState } from 'react'
import { Upload, Film, Scissors, Download, Sparkles, AlertTriangle, ArrowRight, FileVideo } from 'lucide-react'
import { api, fmtDate, fmtDur } from '../api.js'
import { useApp, navigate } from '../App.jsx'
import { StatusBadge } from '../components/ui.jsx'

export function ProjectCard({ p }) {
  return (
    <div className="card flush project-card" onClick={() => navigate(`/project/${p.id}`)}>
      <div className="project-thumb">
        {p.thumb ? <img src={`/api/projects/${p.id}/thumbs/${p.thumb}`} alt="" style={{ objectFit: 'contain', background: '#000' }} /> : <FileVideo size={34} color="#3a3a50" />}
        <div style={{ position: 'absolute', left: 10, top: 10 }}><StatusBadge status={p.status} /></div>
      </div>
      <div style={{ padding: '12px 14px' }}>
        <div style={{ fontWeight: 600, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{p.name}</div>
        <div className="small muted spread" style={{ marginTop: 2 }}>
          <span>{p.status === 'processing' || p.status === 'queued' ? p.stage : `${p.clip_count} clips · ${fmtDur(p.source?.duration)}`}</span>
          <span className="faint">{fmtDate(p.updated)}</span>
        </div>
      </div>
    </div>
  )
}

export default function Dashboard() {
  const { health, onJobDone } = useApp()
  const [projects, setProjects] = useState(null)
  const [history, setHistory] = useState([])

  const load = () => {
    api.get('/api/projects').then(setProjects).catch(() => setProjects([]))
    api.get('/api/history').then(setHistory).catch(() => {})
  }
  useEffect(() => { load(); return onJobDone(load) }, [onJobDone])
  useEffect(() => { const iv = setInterval(load, 4000); return () => clearInterval(iv) }, [])

  const clips = (projects || []).reduce((n, p) => n + (p.clip_count || 0), 0)
  const missing = health && !health.offline && (!health.ffmpeg || !health.whisper)

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Welcome to <span className="grad-text">ClipGenius AI</span></h1>
          <p>Turn long videos into captioned vertical shorts, entirely on your Mac.</p>
        </div>
        <button className="btn primary lg" onClick={() => navigate('/new')}><Upload size={18} /> New video</button>
      </div>

      {missing && (
        <div className="alert bad" style={{ marginBottom: 18 }}>
          <AlertTriangle size={18} />
          <div>Missing required tools: {[!health.ffmpeg && 'FFmpeg', !health.whisper && 'whisper.cpp'].filter(Boolean).join(', ')}. Run <span className="kbd">./setup.sh</span> or open <a href="#/settings">Settings</a>.</div>
        </div>
      )}
      {health && !health.offline && !missing && !health.model_installed && (
        <div className="alert info" style={{ marginBottom: 18 }}>
          <Sparkles size={18} /><div>The speech model <b>{health.model}</b> will be downloaded automatically the first time you process a video (one-time, ~{health.model_info?.[health.model.replace('.en', '')]?.size_mb} MB). You can also download it now in <a href="#/settings">Settings</a>.</div>
        </div>
      )}

      <div className="grid cols-4" style={{ marginBottom: 22 }}>
        {[[Film, 'Projects', projects?.length ?? '–'], [Scissors, 'Clips generated', clips], [Download, 'Videos exported', history.length],
          [Sparkles, 'Speech model', health?.model || '–']].map(([Icon, label, value]) => (
          <div key={label} className="card stat">
            <div className="spread"><span className="label">{label}</span><Icon size={16} color="#6b6b80" /></div>
            <span className="value">{value}</span>
          </div>
        ))}
      </div>

      {projects && projects.length === 0 ? (
        <div className="card" style={{ padding: 0 }}>
          <div className="empty" style={{ padding: '56px 20px' }}>
            <div className="dropzone" style={{ maxWidth: 560, margin: '0 auto' }} onClick={() => navigate('/new')}>
              <div className="icon-wrap"><Upload size={28} color="white" /></div>
              <h2>Start with your first video</h2>
              <p className="muted">Podcasts, interviews, streams, lectures… ClipGenius finds the best moments,<br />adds animated captions, reframes to 9:16 and exports MP4s.</p>
            </div>
            <div className="row" style={{ justifyContent: 'center', gap: 24, marginTop: 26 }}>
              {['Upload', 'Find clips', 'Add captions', 'Export'].map((s, i) => (
                <div key={s} className="row small muted">{i > 0 && <ArrowRight size={14} />}<span className="badge accent">{i + 1}</span>{s}</div>
              ))}
            </div>
          </div>
        </div>
      ) : (
        <>
          <div className="spread" style={{ marginBottom: 12 }}>
            <h2>Recent projects</h2>
            <button className="btn ghost sm" onClick={() => navigate('/projects')}>View all <ArrowRight size={14} /></button>
          </div>
          <div className="grid cards" style={{ marginBottom: 28 }}>
            {(projects || []).slice(0, 8).map((p) => <ProjectCard key={p.id} p={p} />)}
          </div>
          {history.length > 0 && (
            <>
              <div className="spread" style={{ marginBottom: 12 }}>
                <h2>Recent exports</h2>
                <button className="btn ghost sm" onClick={() => navigate('/exports')}>Export history <ArrowRight size={14} /></button>
              </div>
              <div className="card flush">
                <table className="table"><tbody>
                  {history.slice(0, 5).map((h) => (
                    <tr key={h.id}>
                      <td>{h.clip_title}<div className="small faint">{h.project_name}</div></td>
                      <td className="muted small">{h.resolution}</td>
                      <td className="muted small">{fmtDur(h.duration)}</td>
                      <td className="muted small">{fmtDate(h.created)}</td>
                      <td style={{ textAlign: 'right' }}><button className="btn sm" disabled={!h.exists} onClick={() => api.post('/api/system/reveal', { path: h.path })}>Show in Finder</button></td>
                    </tr>
                  ))}
                </tbody></table>
              </div>
            </>
          )}
        </>
      )}
    </div>
  )
}
