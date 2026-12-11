import { useCallback, useEffect, useState } from 'react'
import { Check, Loader2, Play, Pencil, Download, Trash2, RefreshCw, X, Sparkles, AlertTriangle, Copy, MoreHorizontal, Plus, ScanFace, Clock } from 'lucide-react'
import { api, fmtDur, fmtTime, fmtBytes } from '../api.js'
import { useApp, navigate } from '../App.jsx'
import { ClipPreviewModal, ExportDialog, Modal, ScoreBadge, ScoreNote, StatusBadge } from '../components/ui.jsx'

const STAGES = ['Reading video', 'Extracting audio', 'Analyzing audio', 'Transcribing speech', 'Finding highlights', 'Tracking faces', 'Creating thumbnails', 'Creating preview copy']

function Processing({ project, job, onRetry, onCancel }) {
  const failed = project.status === 'error'
  const cancelled = project.status === 'cancelled'
  const stageIdx = STAGES.indexOf(project.stage)
  const elapsed = job?.started ? (Date.now() / 1000 - job.started) : 0
  const p = job?.progress || 0
  const eta = p > 0.05 && elapsed > 3 ? elapsed / p - elapsed : null
  const stages = STAGES.filter((s) => s !== 'Creating preview copy' || project.source?.browser_playable === false)
  return (
    <div className="grid" style={{ gridTemplateColumns: 'minmax(0, 1.2fr) minmax(0, 1fr)', gap: 18 }}>
      <div className="card">
        {failed ? (
          <div className="alert bad" style={{ marginBottom: 16 }}>
            <AlertTriangle size={18} />
            <div style={{ minWidth: 0 }}><b>Processing failed.</b> Your original video was not modified.<pre>{project.error}</pre></div>
          </div>
        ) : cancelled ? (
          <div className="alert warn" style={{ marginBottom: 16 }}><AlertTriangle size={18} /><div>Processing was cancelled.</div></div>
        ) : (
          <>
            <div className="spread" style={{ marginBottom: 10 }}>
              <h2>{project.status === 'queued' ? 'Waiting in queue…' : 'Analyzing your video'}</h2>
              <span className="grad-text" style={{ fontSize: 26, fontWeight: 800 }}>{Math.round(p * 100)}%</span>
            </div>
            <div className="progress" style={{ height: 10 }}><div style={{ width: `${p * 100}%` }} /></div>
            <div className="spread small muted" style={{ marginTop: 8 }}>
              <span>{job?.stage || project.stage}</span>
              <span>{elapsed > 0 && `Elapsed ${fmtDur(elapsed)}`}{eta != null && ` · about ${fmtDur(eta)} left`}</span>
            </div>
          </>
        )}
        <div className="stepper" style={{ marginTop: 18 }}>
          {stages.map((s) => {
            const i = STAGES.indexOf(s)
            const done = project.status === 'ready' || (stageIdx > i && !failed) || (failed && stageIdx > i)
            const active = !done && i === stageIdx && !failed && !cancelled
            return (
              <div key={s} className={`step ${done ? 'done' : ''} ${active ? 'active' : ''}`}>
                <div className="dot">{done ? <Check size={14} /> : active ? <Loader2 size={14} className="spin" /> : failed && i === stageIdx ? <X size={14} color="#ef4444" /> : null}</div>
                {s}
              </div>
            )
          })}
        </div>
        <div className="row" style={{ marginTop: 16 }}>
          {(failed || cancelled) ? <button className="btn primary" onClick={onRetry}><RefreshCw size={16} /> Retry</button>
            : <button className="btn danger" onClick={onCancel} disabled={!job}><X size={16} /> Cancel</button>}
        </div>
      </div>
      <div className="stack">
        <div className="card">
          <h3 style={{ marginBottom: 10 }}>Source video</h3>
          <div className="small" style={{ display: 'grid', gridTemplateColumns: 'auto 1fr', gap: '6px 14px' }}>
            <span className="faint">File</span><span style={{ wordBreak: 'break-all' }}>{project.source.original_name}</span>
            <span className="faint">Duration</span><span>{fmtDur(project.source.duration)}</span>
            <span className="faint">Resolution</span><span>{project.source.width ? `${project.source.width}×${project.source.height}` : '–'}</span>
            <span className="faint">Size</span><span>{fmtBytes(project.source.size)}</span>
            <span className="faint">Stored</span><span>{project.source.imported_by === 'path' ? 'Used in place (read-only)' : 'Copied into ClipGenius'}</span>
          </div>
        </div>
        <div className="card">
          <h3 style={{ marginBottom: 10 }}>Activity log</h3>
          <div className="log mono">{(job?.log || []).join('\n') || 'Waiting…'}</div>
        </div>
      </div>
    </div>
  )
}

function RegenerateDialog({ project, onClose }) {
  const { settings, toast } = useApp()
  const g = project.generation || {}
  const [n, setN] = useState(g.num_clips || settings?.num_clips || 5)
  const [mn, setMn] = useState(g.min_len || settings?.min_clip_seconds || 20)
  const [mx, setMx] = useState(g.max_len || settings?.max_clip_seconds || 60)
  const go = async () => {
    try {
      await api.post(`/api/projects/${project.id}/regenerate`, { num_clips: +n, min_len: +mn, max_len: +mx })
      onClose(true)
    } catch (e) { toast(e.message, 'bad') }
  }
  return (
    <Modal title="Find clips again" onClose={() => onClose(false)} footer={<>
      <button className="btn" onClick={() => onClose(false)}>Cancel</button>
      <button className="btn primary" onClick={go}><Sparkles size={16} /> Find clips</button></>}>
      <div className="stack">
        <div className="alert warn"><AlertTriangle size={16} /><div>This replaces the current clips (and their edits). The transcript is reused, so it takes only seconds.</div></div>
        <div className="field"><label>Number of clips: {n}</label><input type="range" min="1" max="20" value={n} onChange={(e) => setN(e.target.value)} /></div>
        <div className="field-row">
          <div className="field"><label>Min length (s)</label><input className="input" type="number" min="5" max="180" value={mn} onChange={(e) => setMn(e.target.value)} /></div>
          <div className="field"><label>Max length (s)</label><input className="input" type="number" min="5" max="180" value={mx} onChange={(e) => setMx(e.target.value)} /></div>
        </div>
      </div>
    </Modal>
  )
}

function AddClipDialog({ project, onClose }) {
  const { toast } = useApp()
  const [s, setS] = useState('0:00')
  const [e, setE] = useState('0:30')
  const parse = (v) => v.split(':').reverse().reduce((acc, x, i) => acc + parseFloat(x || 0) * 60 ** i, 0)
  const go = async () => {
    try {
      const r = await api.post(`/api/projects/${project.id}/clips`, { start: parse(s), end: parse(e) })
      onClose(r.clip)
    } catch (err) { toast(err.message, 'bad') }
  }
  return (
    <Modal title="Add a clip manually" onClose={() => onClose(null)} footer={<>
      <button className="btn" onClick={() => onClose(null)}>Cancel</button><button className="btn primary" onClick={go}>Add clip</button></>}>
      <p className="muted small" style={{ marginTop: 0 }}>Times as minutes:seconds (video is {fmtTime(project.source.duration)} long). You can fine-tune on the timeline afterwards.</p>
      <div className="field-row">
        <div className="field"><label>Start</label><input className="input" value={s} onChange={(x) => setS(x.target.value)} /></div>
        <div className="field"><label>End</label><input className="input" value={e} onChange={(x) => setE(x.target.value)} /></div>
      </div>
    </Modal>
  )
}

export default function ProjectPage({ pid }) {
  const { jobs, toast, onJobDone } = useApp()
  const [project, setProject] = useState(null)
  const [error, setError] = useState(null)
  const [selected, setSelected] = useState(new Set())
  const [preview, setPreview] = useState(null)
  const [exporting, setExporting] = useState(null)
  const [regen, setRegen] = useState(false)
  const [adding, setAdding] = useState(false)
  const [renaming, setRenaming] = useState(false)
  const [menu, setMenu] = useState(false)

  const load = useCallback(() => api.get(`/api/projects/${pid}`).then((p) => { setProject(p); setError(null) }).catch((e) => setError(e.message)), [pid])
  useEffect(() => { load() }, [load])
  useEffect(() => onJobDone((j) => { if (j.project_id === pid) load() }), [onJobDone, pid, load])
  const busy = project && ['processing', 'queued'].includes(project.status)
  useEffect(() => { if (!busy) return; const iv = setInterval(load, 1500); return () => clearInterval(iv) }, [busy, load])

  if (error) return <div className="page"><div className="alert bad">{error}</div></div>
  if (!project) return <div className="page"><Loader2 className="spin" /></div>

  const job = jobs.find((j) => j.id === project.job_id && ['running', 'queued'].includes(j.status)) || jobs.find((j) => j.id === project.job_id)
  const projJobs = jobs.filter((j) => j.project_id === pid && ['running', 'queued'].includes(j.status))
  const regenJob = projJobs.find((j) => j.kind === 'regenerate')
  const clipJob = (cid) => projJobs.find((j) => j.clip_id === cid)

  const retry = async () => { try { await api.post(`/api/projects/${pid}/analyze`); load() } catch (e) { toast(e.message, 'bad') } }
  const cancel = async () => { if (job) await api.post(`/api/jobs/${job.id}/cancel`); setTimeout(load, 500) }
  const del = async () => {
    const msg = project.source.imported_by === 'path'
      ? 'Delete this project? Your original video file is NOT deleted (it was used in place). Exported videos are also kept.'
      : 'Delete this project and its uploaded copy of the video? Your original file elsewhere and exported videos are kept.'
    if (!window.confirm(msg)) return
    await api.del(`/api/projects/${pid}`)
    navigate('/projects')
  }
  const rename = async (name) => { try { setProject(await api.patch(`/api/projects/${pid}`, { name })) } catch (e) { toast(e.message, 'bad') } setRenaming(false) }
  const toggle = (cid) => setSelected((s) => { const n = new Set(s); n.has(cid) ? n.delete(cid) : n.add(cid); return n })
  const delClip = async (cid) => { if (!window.confirm('Delete this clip?')) return; await api.del(`/api/projects/${pid}/clips/${cid}`); load() }
  const dupClip = async (cid) => { await api.post(`/api/projects/${pid}/clips/${cid}/duplicate`); load() }

  const ready = project.status === 'ready'
  const clips = [...project.clips].sort((a, b) => (b.score ?? -1) - (a.score ?? -1))

  return (
    <div className="page">
      <div className="page-head">
        <div style={{ minWidth: 0 }}>
          <div className="small faint" style={{ cursor: 'pointer' }} onClick={() => navigate('/projects')}>← Projects</div>
          <div className="row" style={{ marginTop: 4 }}>
            {renaming ? <input autoFocus className="input" defaultValue={project.name} style={{ fontSize: 20, height: 40, width: 420 }}
              onBlur={(e) => rename(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') rename(e.target.value); if (e.key === 'Escape') setRenaming(false) }} />
              : <h1 style={{ cursor: 'text' }} onClick={() => setRenaming(true)} title="Click to rename">{project.name}</h1>}
            <StatusBadge status={project.status} />
          </div>
          <p>{fmtDur(project.source.duration)} · {project.source.width}×{project.source.height}{ready && ` · ${project.clips.length} clips`}{project.language && ` · ${project.language}`}</p>
        </div>
        {ready && (
          <div className="row wrap">
            <button className="btn" onClick={() => setAdding(true)}><Plus size={16} /> Add clip</button>
            <button className="btn" onClick={() => setRegen(true)} disabled={!!regenJob}>{regenJob ? <Loader2 size={16} className="spin" /> : <Sparkles size={16} />} Find clips again</button>
            <button className="btn primary" disabled={!project.clips.length} onClick={() => setExporting(selected.size ? [...selected] : clips.map((c) => c.id))}>
              <Download size={16} /> {selected.size ? `Export ${selected.size} selected` : 'Export all'}
            </button>
            <div style={{ position: 'relative' }}>
              <button className="btn icon" onClick={() => setMenu(!menu)} aria-label="More"><MoreHorizontal size={16} /></button>
              {menu && <div className="card" style={{ position: 'absolute', right: 0, top: 42, zIndex: 10, padding: 6, width: 200 }} onMouseLeave={() => setMenu(false)}>
                <button className="nav-item" onClick={() => { setMenu(false); retry() }}><RefreshCw size={15} /> Re-analyze video</button>
                <button className="nav-item" style={{ color: '#fca5a5' }} onClick={() => { setMenu(false); del() }}><Trash2 size={15} /> Delete project</button>
              </div>}
            </div>
          </div>
        )}
        {!ready && (project.status === 'error' || project.status === 'cancelled') && <button className="btn danger" onClick={del}><Trash2 size={16} /> Delete project</button>}
      </div>

      {!ready ? <Processing project={project} job={job} onRetry={retry} onCancel={cancel} /> : (
        <>
          <div className="spread" style={{ marginBottom: 14 }}>
            <ScoreNote />
            {selected.size > 0 && <button className="btn ghost sm" onClick={() => setSelected(new Set())}>Clear selection</button>}
          </div>
          {regenJob && <div className="card" style={{ marginBottom: 14 }}><div className="row"><Loader2 size={16} className="spin" /> Finding clips… {Math.round((regenJob.progress || 0) * 100)}%</div></div>}
          {clips.length === 0 && <div className="card empty">No clips. Use “Find clips again” or “Add clip”.</div>}
          <div className="grid clips">
            {clips.map((c, i) => {
              const cj = clipJob(c.id)
              return (
                <div key={c.id} className={`card flush clip-card ${selected.has(c.id) ? 'selected' : ''}`}>
                  <div className="clip-thumb" onClick={() => setPreview(c)}>
                    {c.thumb ? <img src={`/api/projects/${pid}/thumbs/${c.thumb}`} alt="" /> : <div style={{ height: '100%', display: 'grid', placeItems: 'center' }}><Loader2 className="spin" /></div>}
                    <div className="play"><div style={{ width: 54, height: 54, borderRadius: '50%', background: 'rgba(255,255,255,.95)', display: 'grid', placeItems: 'center' }}><Play size={24} color="#111" fill="#111" /></div></div>
                    <div className="tl"><div className={`check ${selected.has(c.id) ? 'on' : ''}`} onClick={(e) => { e.stopPropagation(); toggle(c.id) }}>{selected.has(c.id) && <Check size={14} color="white" />}</div></div>
                    <div className="tr"><ScoreBadge score={c.score} /></div>
                    <div className="br"><span className="badge" style={{ background: 'rgba(0,0,0,.7)' }}><Clock size={11} /> {fmtDur(c.end - c.start)}</span></div>
                    {i === 0 && c.score != null && <div style={{ position: 'absolute', left: 10, bottom: 10 }}><span className="badge accent" style={{ background: 'rgba(30,20,60,.85)' }}>Top pick</span></div>}
                  </div>
                  <div className="clip-body">
                    <div className="clip-title">{c.title}</div>
                    <div className="small faint">{fmtTime(c.start)} – {fmtTime(c.end)}
                      {c.crop_mode === 'face' && c.camera && <span title="Face tracking active"> · <ScanFace size={12} style={{ verticalAlign: -2 }} /> tracked</span>}</div>
                    <div className="chips">{(c.reasons || []).slice(0, 3).map((r) => <span key={r} className="chip">{r}</span>)}</div>
                    {cj && <div className="small muted row"><Loader2 size={12} className="spin" /> {cj.title}{cj.status === 'running' && ` ${Math.round(cj.progress * 100)}%`}</div>}
                    <div className="row" style={{ marginTop: 'auto', paddingTop: 4 }}>
                      <button className="btn sm" style={{ flex: 1 }} onClick={() => navigate(`/project/${pid}/clip/${c.id}`)}><Pencil size={14} /> Edit</button>
                      <button className="btn sm" style={{ flex: 1 }} onClick={() => setExporting([c.id])}><Download size={14} /> Export</button>
                      <button className="btn sm icon ghost" title="Duplicate" onClick={() => dupClip(c.id)}><Copy size={14} /></button>
                      <button className="btn sm icon ghost danger" title="Delete clip" onClick={() => delClip(c.id)}><Trash2 size={14} /></button>
                    </div>
                  </div>
                </div>
              )
            })}
          </div>
        </>
      )}
      {preview && <ClipPreviewModal project={project} clip={preview} onClose={() => setPreview(null)} onEdit={() => navigate(`/project/${pid}/clip/${preview.id}`)} />}
      {exporting && <ExportDialog project={project} clipIds={exporting} onClose={(ok) => { setExporting(null); if (ok) setSelected(new Set()) }} />}
      {regen && <RegenerateDialog project={project} onClose={(ok) => { setRegen(false); if (ok) load() }} />}
      {adding && <AddClipDialog project={project} onClose={(clip) => { setAdding(false); if (clip) { load(); navigate(`/project/${pid}/clip/${clip.id}`) } }} />}
    </div>
  )
}
