import { useRef, useState } from 'react'
import { Upload, FolderOpen, Link2, CheckCircle2, XCircle, Loader2, ArrowRight, HardDrive } from 'lucide-react'
import { api, uploadFile, fmtBytes } from '../api.js'
import { useApp, navigate } from '../App.jsx'
import { Toggle } from '../components/ui.jsx'

const ACCEPT = '.mp4,.mov,.m4v,.mkv,.webm,.avi,.mts,.m2ts,.ts,.flv,.wmv,.3gp,.mpg,.mpeg,video/*'

export default function UploadPage() {
  const { settings, setSettings, toast } = useApp()
  const [drag, setDrag] = useState(false)
  const [items, setItems] = useState([])
  const [path, setPath] = useState('')
  const inputRef = useRef(null)

  const update = (id, patch) => setItems((xs) => xs.map((x) => (x.id === id ? { ...x, ...patch } : x)))
  const saveSetting = async (patch) => {
    try { setSettings(await api.put('/api/settings', patch)) } catch (e) { toast(e.message, 'bad') }
  }

  const uploadAll = async (files) => {
    const list = Array.from(files)
    const queued = list.map((f) => ({ id: Math.random().toString(36).slice(2), name: f.name, size: f.size, progress: 0, status: 'uploading', file: f }))
    setItems((xs) => [...queued, ...xs])
    for (const it of queued) { // sequential so the disk isn't thrashed by parallel writes
      try {
        const r = await uploadFile(`/api/projects/upload?filename=${encodeURIComponent(it.name)}`, it.file, (p) => update(it.id, { progress: p }))
        update(it.id, { status: 'done', progress: 1, pid: r.project.id })
      } catch (e) {
        update(it.id, { status: 'error', error: e.message })
      }
    }
    if (queued.length === 1) {
      setItems((xs) => { const x = xs.find((i) => i.id === queued[0].id); if (x?.pid) navigate(`/project/${x.pid}`); return xs })
    }
  }

  const importPaths = async (paths) => {
    if (!paths.length) return
    try {
      const res = await api.post('/api/projects/import', { paths })
      setItems((xs) => [...res.map((r) => ({ id: r.project.id, name: r.project.source.original_name, size: r.project.source.size, status: 'done', progress: 1, pid: r.project.id, linked: true })), ...xs])
      if (res.length === 1) navigate(`/project/${res[0].project.id}`)
      else toast(`Queued ${res.length} videos for processing`, 'good')
      setPath('')
    } catch (e) { toast(e.message, 'bad') }
  }

  const chooseInPlace = async () => {
    try {
      const r = await api.post('/api/system/choose-files')
      await importPaths(r.paths || [])
    } catch (e) { toast(e.message, 'bad') }
  }

  if (!settings) return <div className="page"><Loader2 className="spin" /></div>

  return (
    <div className="page" style={{ maxWidth: 980 }}>
      <div className="page-head">
        <div><h1>New video</h1><p>Add one or more videos. Each becomes a project and is processed in order (batch processing).</p></div>
      </div>

      <div
        className={`dropzone ${drag ? 'drag' : ''}`}
        onClick={() => inputRef.current?.click()}
        onDragOver={(e) => { e.preventDefault(); setDrag(true) }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); if (e.dataTransfer.files.length) uploadAll(e.dataTransfer.files) }}
      >
        <div className="icon-wrap"><Upload size={28} color="white" /></div>
        <h2>Drop videos here, or click to browse</h2>
        <p className="muted" style={{ margin: '6px 0 0' }}>MP4, MOV, MKV, WebM, AVI and more · multiple files supported</p>
        <p className="small faint" style={{ margin: '6px 0 0' }}>Uploading copies the file into the ClipGenius data folder. Your original is never changed.</p>
        <input ref={inputRef} type="file" accept={ACCEPT} multiple hidden onChange={(e) => { if (e.target.files.length) uploadAll(e.target.files); e.target.value = '' }} />
      </div>

      <div className="card" style={{ marginTop: 16 }}>
        <div className="row" style={{ alignItems: 'flex-start', gap: 14 }}>
          <HardDrive size={22} color="#8b5cf6" style={{ marginTop: 2 }} />
          <div style={{ flex: 1 }}>
            <h3>Large file? Use it in place</h3>
            <p className="muted small" style={{ margin: '2px 0 12px' }}>Skips copying: ClipGenius reads the original where it is (read-only). Best for multi-GB recordings. Keep the file where it is while you work on it.</p>
            <div className="row wrap">
              <button className="btn" onClick={chooseInPlace}><FolderOpen size={16} /> Choose video files…</button>
              <span className="faint small">or paste a path</span>
              <input className="input mono" style={{ flex: 1, minWidth: 240 }} placeholder="/Users/you/Movies/podcast.mp4" value={path}
                onChange={(e) => setPath(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && path.trim() && importPaths([path.trim()])} />
              <button className="btn" disabled={!path.trim()} onClick={() => importPaths([path.trim()])}><Link2 size={16} /> Import</button>
            </div>
          </div>
        </div>
      </div>

      <div className="card" style={{ marginTop: 16 }}>
        <h3 style={{ marginBottom: 4 }}>Clip settings</h3>
        <p className="small faint" style={{ margin: '0 0 14px' }}>Applied to videos added from now on (saved as your defaults). You can re-find clips later with different settings.</p>
        <div className="grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 18 }}>
          <div className="field">
            <label>Number of clips: {settings.num_clips}</label>
            <input type="range" min="1" max="15" value={settings.num_clips} onChange={(e) => setSettings({ ...settings, num_clips: +e.target.value })} onMouseUp={(e) => saveSetting({ num_clips: +e.target.value })} onKeyUp={(e) => saveSetting({ num_clips: +e.target.value })} />
          </div>
          <div className="field">
            <label>Clip length (seconds)</label>
            <div className="row">
              <input className="input" type="number" min="5" max="180" value={settings.min_clip_seconds} onChange={(e) => setSettings({ ...settings, min_clip_seconds: e.target.value })} onBlur={(e) => saveSetting({ min_clip_seconds: +e.target.value })} />
              <span className="faint">to</span>
              <input className="input" type="number" min="5" max="180" value={settings.max_clip_seconds} onChange={(e) => setSettings({ ...settings, max_clip_seconds: e.target.value })} onBlur={(e) => saveSetting({ max_clip_seconds: +e.target.value })} />
            </div>
          </div>
          <div className="field">
            <label>Spoken language</label>
            <select className="select" value={settings.language} onChange={(e) => saveSetting({ language: e.target.value })}>
              {LANGS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </div>
        </div>
        <div className="grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: '0 24px', marginTop: 10 }}>
          <Toggle label="Remove silences" hint="Cut pauses longer than the threshold in Settings" checked={settings.remove_silence} onChange={(v) => saveSetting({ remove_silence: v })} />
          <Toggle label="Face tracking" hint="Keep the speaker centred in the 9:16 frame" checked={settings.face_tracking} onChange={(v) => saveSetting({ face_tracking: v })} />
        </div>
      </div>

      {items.length > 0 && (
        <div className="card" style={{ marginTop: 16 }}>
          <h3 style={{ marginBottom: 6 }}>This session</h3>
          {items.map((it) => (
            <div key={it.id} className="upload-item">
              <div>
                <div className="row" style={{ gap: 8 }}>
                  {it.status === 'done' ? <CheckCircle2 size={16} color="#22c55e" /> : it.status === 'error' ? <XCircle size={16} color="#ef4444" /> : <Loader2 size={16} className="spin" />}
                  <b style={{ fontWeight: 600 }}>{it.name}</b><span className="small faint">{fmtBytes(it.size)}{it.linked && ' · used in place'}</span>
                </div>
                {it.status === 'uploading' && <div className="progress sm" style={{ marginTop: 8 }}><div style={{ width: `${it.progress * 100}%` }} /></div>}
                {it.status === 'error' && <div className="small" style={{ color: '#fca5a5', marginTop: 4 }}>{it.error}</div>}
                {it.status === 'done' && <div className="small muted" style={{ marginTop: 2 }}>Queued for analysis</div>}
              </div>
              <div>{it.pid && <button className="btn sm" onClick={() => navigate(`/project/${it.pid}`)}>Open <ArrowRight size={14} /></button>}
                {it.status === 'uploading' && <span className="small muted">{Math.round(it.progress * 100)}%</span>}</div>
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

const LANGS = [['en', 'English'], ['auto', 'Auto-detect'], ['es', 'Spanish'], ['fr', 'French'], ['de', 'German'], ['it', 'Italian'], ['pt', 'Portuguese'],
  ['nl', 'Dutch'], ['ja', 'Japanese'], ['ko', 'Korean'], ['zh', 'Chinese'], ['hi', 'Hindi'], ['ar', 'Arabic'], ['ru', 'Russian'], ['pl', 'Polish'], ['tr', 'Turkish']]
