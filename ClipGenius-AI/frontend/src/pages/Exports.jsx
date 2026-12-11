import { formatLabel } from '../components/ui.jsx'
import { useEffect, useState } from 'react'
import { FolderSearch, Play, Trash2, History, Loader2, X, Download } from 'lucide-react'
import { api, fmtBytes, fmtDate, fmtDur } from '../api.js'
import { useApp, navigate } from '../App.jsx'

export default function Exports() {
  const { jobs, toast, onJobDone } = useApp()
  const [hist, setHist] = useState(null)
  const load = () => api.get('/api/history').then(setHist).catch((e) => toast(e.message, 'bad'))
  useEffect(() => { load(); return onJobDone((j) => j.kind === 'export' && load()) }, [onJobDone])
  const active = jobs.filter((j) => j.kind === 'export' && ['queued', 'running'].includes(j.status))
  const clear = async () => {
    if (!window.confirm('Clear the export history list? The exported video files are NOT deleted.')) return
    await api.del('/api/history'); load()
  }
  const sys = (what, path) => api.post(`/api/system/${what}`, { path }).catch((e) => toast(e.message, 'bad'))
  return (
    <div className="page">
      <div className="page-head">
        <div><h1>Export history</h1><p>Every MP4 you export is listed here.</p></div>
        {hist?.length > 0 && <button className="btn ghost" onClick={clear}><Trash2 size={15} /> Clear list</button>}
      </div>
      {active.length > 0 && (
        <div className="card" style={{ marginBottom: 16 }}>
          <h3 style={{ marginBottom: 10 }}>In progress</h3>
          <div className="stack">
            {active.map((j) => (
              <div key={j.id} className="row">
                {j.status === 'running' ? <Loader2 size={15} className="spin" /> : <span className="badge">queued</span>}
                <div style={{ flex: 1 }}>
                  <div className="spread small"><span>{j.title}</span><span className="muted">{j.stage} · {Math.round((j.progress || 0) * 100)}%</span></div>
                  <div className="progress sm" style={{ marginTop: 5 }}><div style={{ width: `${(j.progress || 0) * 100}%` }} /></div>
                </div>
                <button className="btn sm ghost icon" title="Cancel" onClick={() => api.post(`/api/jobs/${j.id}/cancel`)}><X size={14} /></button>
              </div>
            ))}
          </div>
        </div>
      )}
      {hist && hist.length === 0 && active.length === 0 && (
        <div className="card empty"><History size={30} /><div>No exports yet. Open a project and click <b>Export</b>.</div></div>
      )}
      {hist?.length > 0 && (
        <div className="card flush">
          <table className="table">
            <thead><tr><th>Clip</th><th>Format</th><th>Length</th><th>Size</th><th>Exported</th><th>Location</th><th></th></tr></thead>
            <tbody>
              {hist.map((h) => (
                <tr key={h.id}>
                  <td><div style={{ fontWeight: 600 }}>{h.clip_title}</div>
                    <div className="small faint" style={{ cursor: 'pointer' }} onClick={() => navigate(`/project/${h.project_id}`)}>{h.project_name}</div></td>
                  <td><span className="badge">{formatLabel(h.resolution)} · {h.resolution}</span></td>
                  <td className="muted">{fmtDur(h.duration)}</td>
                  <td className="muted">{fmtBytes(h.size)}</td>
                  <td className="muted small">{fmtDate(h.created)}</td>
                  <td className="mono faint" style={{ maxWidth: 280, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={h.path}>
                    {h.exists ? h.path : <span className="badge warn">File moved or deleted</span>}</td>
                  <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                    <button className="btn sm" disabled={!h.exists} onClick={() => sys('open', h.path)}><Play size={13} /> Play</button>{' '}
                    <a className={`btn sm ${h.exists ? '' : 'disabled'}`} href={h.exists ? `/api/history/${h.id}/download` : undefined} download title="Download the MP4 through the browser"><Download size={13} /> Download</a>{' '}
                    <button className="btn sm" disabled={!h.exists} onClick={() => sys('reveal', h.path)}><FolderSearch size={13} /> Show</button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
