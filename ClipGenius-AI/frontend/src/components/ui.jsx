import { useEffect, useRef, useState } from 'react'
import { X, FolderOpen, Download, Smartphone, Monitor, Loader2, Info, Square } from 'lucide-react'
import { api, fmtDur, objectPositionFor } from '../api.js'
import { useApp, navigate } from '../App.jsx'

export function Modal({ title, onClose, children, footer, wide }) {
  useEffect(() => {
    const on = (e) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', on)
    return () => window.removeEventListener('keydown', on)
  }, [onClose])
  return (
    <div className="overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className={`modal ${wide ? 'wide' : ''}`} role="dialog" aria-label={title}>
        <div className="modal-head"><h3>{title}</h3><button className="btn ghost sm icon" onClick={onClose} aria-label="Close"><X size={16} /></button></div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
      </div>
    </div>
  )
}

export function Toggle({ label, hint, checked, onChange }) {
  return (
    <label className="toggle">
      <span><div>{label}</div>{hint && <div className="small faint">{hint}</div>}</span>
      <input type="checkbox" checked={!!checked} onChange={(e) => onChange(e.target.checked)} />
      <span className="switch" />
    </label>
  )
}

export function Seg({ value, options, onChange }) {
  return (
    <div className="seg">
      {options.map(([v, label]) => (
        <button key={v} type="button" className={value === v ? 'on' : ''} onClick={() => onChange(v)}>{label}</button>
      ))}
    </div>
  )
}

export function ScoreBadge({ score }) {
  if (score == null) return <div className="score" title="Custom clip: no estimate"><b>–</b><span>custom</span></div>
  return (
    <div className="score" title="Estimated viral potential (0-100). A heuristic estimate from the speech and audio, not a prediction or guarantee.">
      <b className="grad-text" style={{ filter: 'brightness(1.3)' }}>{Math.round(score)}</b><span>est. score</span>
    </div>
  )
}

export function StatusBadge({ status }) {
  const map = {
    ready: ['good', 'Ready'], processing: ['accent', 'Processing'], queued: ['accent', 'Queued'],
    error: ['bad', 'Failed'], cancelled: ['warn', 'Cancelled'], new: ['', 'New'],
  }
  const [cls, label] = map[status] || ['', status]
  return <span className={`badge ${cls}`}>{(status === 'processing') && <Loader2 size={11} className="spin" />}{label}</span>
}

export function ScoreNote() {
  return (
    <div className="small faint row" style={{ gap: 6 }}>
      <Info size={13} /> Scores are <b>estimates</b> from speech & audio signals (hooks, energy, pacing, emotional words). They cannot predict actual views.
    </div>
  )
}

/* Plays the clip from the source video with a live 9:16 crop that follows the face-tracking path. */
export function ClipPreviewModal({ project, clip, onClose, onEdit }) {
  const ref = useRef(null)
  const [t, setT] = useState(0)
  const vertical = project.source.width / project.source.height > 9 / 16 + 0.01
  useEffect(() => {
    const v = ref.current
    if (!v) return
    const start = () => { v.currentTime = clip.start; v.play().catch(() => {}) }
    const tick = () => {
      setT(v.currentTime - clip.start)
      if (v.currentTime >= clip.end) { v.pause(); v.currentTime = clip.start }
    }
    v.addEventListener('loadedmetadata', start)
    v.addEventListener('timeupdate', tick)
    return () => { v.removeEventListener('loadedmetadata', start); v.removeEventListener('timeupdate', tick) }
  }, [clip])
  return (
    <Modal title={clip.title} onClose={onClose} wide footer={<>
      <span className="small faint" style={{ marginRight: 'auto' }}>Quick preview of the crop (captions and silence cuts appear in the rendered preview & export).</span>
      <button className="btn" onClick={onClose}>Close</button>
      {onEdit && <button className="btn primary" onClick={onEdit}>Open in editor</button>}
    </>}>
      <div className="row" style={{ justifyContent: 'center', alignItems: 'flex-start', gap: 20, flexWrap: 'wrap' }}>
        <div className="vertical-preview" style={{ width: 300 }}>
          <video ref={ref} src={`/api/projects/${project.id}/media`} controls={false} playsInline
            style={{ objectFit: vertical ? 'cover' : 'contain', objectPosition: objectPositionFor(clip, project.source, t) }} />
        </div>
        <div className="stack" style={{ maxWidth: 380 }}>
          <div className="row"><ScoreBadge score={clip.score} /><div className="muted">{fmtDur(clip.end - clip.start)} before silence removal</div></div>
          <div className="chips">{(clip.reasons || []).map((r) => <span key={r} className="chip">{r}</span>)}</div>
          <div className="muted" style={{ fontSize: 13, maxHeight: 260, overflow: 'auto' }}>{clip.text || <i>No speech in this clip.</i>}</div>
          <div className="row">
            <button className="btn sm" onClick={() => { const v = ref.current; v.paused ? v.play() : v.pause() }}>Play / pause</button>
            <button className="btn sm" onClick={() => { ref.current.currentTime = clip.start; ref.current.play() }}>Restart</button>
          </div>
        </div>
      </div>
    </Modal>
  )
}

export const FORMATS = [['1080x1920', 'Vertical 9:16', '1080 × 1920 · TikTok, Shorts, Reels'], ['1080x1080', 'Square 1:1', '1080 × 1080 · Instagram, LinkedIn, X'], ['1920x1080', 'Landscape 16:9', '1920 × 1080 · YouTube']]
export const formatLabel = (r) => ({ '1080x1920': '9:16', '1080x1080': '1:1', '1920x1080': '16:9' }[r] || r)

export function ExportDialog({ project, clipIds, onClose, defaultResolution }) {
  const { settings, toast, setSettings } = useApp()
  const [resolution, setResolution] = useState(defaultResolution || settings?.export_resolution || '1080x1920')
  const [quality, setQuality] = useState(settings?.export_quality || 'standard')
  const [folder, setFolder] = useState(settings?.export_dir || '')
  const [busy, setBusy] = useState(false)

  const choose = async () => {
    try {
      const r = await api.post('/api/system/choose-folder')
      if (r.path) setFolder(r.path)
    } catch (e) { toast(e.message, 'bad') }
  }
  const go = async () => {
    setBusy(true)
    try {
      if (folder !== settings.export_dir) setSettings(await api.put('/api/settings', { export_dir: folder }))
      await api.post('/api/export', { project_id: project.id, clip_ids: clipIds, resolution, quality, export_dir: folder })
      toast(`Queued ${clipIds.length} export${clipIds.length > 1 ? 's' : ''}`, 'good')
      onClose(true)
    } catch (e) { toast(e.message, 'bad') } finally { setBusy(false) }
  }
  return (
    <Modal title={`Export ${clipIds.length} clip${clipIds.length > 1 ? 's' : ''}`} onClose={() => onClose(false)} footer={<>
      <button className="btn" onClick={() => onClose(false)}>Cancel</button>
      <button className="btn primary" disabled={busy || !folder} onClick={go}><Download size={16} /> Export MP4</button>
    </>}>
      <div className="stack">
        <div className="field">
          <label>Format</label>
          <div className="grid" style={{ gridTemplateColumns: '1fr 1fr 1fr', gap: 10 }}>
            {FORMATS.map(([v, t, d], k) => [v, t, d, [Smartphone, Square, Monitor][k]]).map(([v, t, d, Icon]) => (
              <button key={v} type="button" className={`card ${resolution === v ? 'selected' : ''}`} onClick={() => setResolution(v)}
                style={{ cursor: 'pointer', textAlign: 'left', borderColor: resolution === v ? 'var(--accent)' : undefined, padding: 14 }}>
                <Icon size={20} color={resolution === v ? '#8b5cf6' : '#9a9ab0'} />
                <div style={{ fontWeight: 600, marginTop: 6 }}>{t}</div><div className="small faint">{d}</div>
              </button>
            ))}
          </div>
        </div>
        <div className="field">
          <label>Quality</label>
          <Seg value={quality} onChange={setQuality} options={[['draft', 'Draft (fast)'], ['standard', 'Standard'], ['high', 'High']]} />
        </div>
        <div className="field">
          <label>Save to folder</label>
          <div className="row">
            <input className="input mono" value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="/Users/you/Movies/ClipGenius Exports" />
            <button className="btn" onClick={choose}><FolderOpen size={16} /> Choose…</button>
          </div>
          <div className="hint">Existing files are never overwritten: a number is added to the name instead.</div>
        </div>
      </div>
    </Modal>
  )
}

export function JobProgress({ job }) {
  if (!job) return null
  return (
    <div className="stack" style={{ gap: 6 }}>
      <div className="spread small"><span>{job.stage}</span><span className="muted">{Math.round((job.progress || 0) * 100)}%</span></div>
      <div className="progress"><div style={{ width: `${(job.progress || 0) * 100}%` }} /></div>
    </div>
  )
}

export function goProject(pid) { navigate(`/project/${pid}`) }
