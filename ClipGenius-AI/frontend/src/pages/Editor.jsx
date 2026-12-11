import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Play, Pause, SkipBack, Download, Loader2, Film, ZoomIn, ZoomOut, Music, Upload, Repeat, CornerDownRight, CornerDownLeft, Check, ScanFace, AlertTriangle, Wand2 } from 'lucide-react'
import { api, uploadFile, fmtTime, fmtDur, cropCentre } from '../api.js'
import { useApp, navigate } from '../App.jsx'
import { ExportDialog, Modal, ScoreBadge, Seg, Toggle } from '../components/ui.jsx'

const WORDS_PER_PAGE = { bold_pop: 3, boxed: 4, karaoke: 6, neon: 3, minimal: 7 }

/* ------------------------------------------------------------------ timeline */
function Timeline({ duration, view, clip, time, waveform, rate, silences, minSilence, onSeek, onRange }) {
  const ref = useRef(null)
  const canvas = useRef(null)
  const [drag, setDrag] = useState(null)
  const [vs, ve] = view
  const toX = (t) => ((t - vs) / (ve - vs)) * 100
  const fromEvent = (e) => {
    const r = ref.current.getBoundingClientRect()
    return vs + Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)) * (ve - vs)
  }

  useEffect(() => {
    const c = canvas.current
    if (!c) return
    const dpr = window.devicePixelRatio || 1
    const w = c.clientWidth, h = c.clientHeight
    c.width = w * dpr; c.height = h * dpr
    const g = c.getContext('2d')
    g.scale(dpr, dpr)
    g.clearRect(0, 0, w, h)
    // silences that will be cut (inside the clip, long enough)
    for (const [a, b] of silences) {
      if (b < vs || a > ve) continue
      const cut = clip.remove_silence && b - a >= minSilence && a < clip.end && b > clip.start
      g.fillStyle = cut ? 'rgba(239,68,68,0.20)' : 'rgba(255,255,255,0.03)'
      const x0 = ((Math.max(a, vs) - vs) / (ve - vs)) * w
      const x1 = ((Math.min(b, ve) - vs) / (ve - vs)) * w
      g.fillRect(x0, 0, x1 - x0, h)
    }
    // waveform
    if (waveform?.length) {
      const i0 = Math.max(0, Math.floor(vs * rate)), i1 = Math.min(waveform.length, Math.ceil(ve * rate))
      const step = Math.max(1, Math.floor((i1 - i0) / w))
      for (let i = i0; i < i1; i += step) {
        const t = i / rate
        const x = ((t - vs) / (ve - vs)) * w
        const v = waveform[i]
        const bh = Math.max(1, v * (h - 16))
        g.fillStyle = t >= clip.start && t <= clip.end ? 'rgba(196,181,253,0.85)' : 'rgba(154,154,176,0.35)'
        g.fillRect(x, (h - bh) / 2, Math.max(1, (w / ((i1 - i0) / step)) - 1), bh)
      }
    }
  }, [waveform, rate, vs, ve, silences, clip.start, clip.end, clip.remove_silence, minSilence])

  useEffect(() => {
    if (!drag) return
    const move = (e) => {
      const t = Math.round(fromEvent(e) * 10) / 10
      if (drag === 'start') onRange(Math.min(t, clip.end - 1), clip.end, false)
      else if (drag === 'end') onRange(clip.start, Math.max(t, clip.start + 1), false)
      else onSeek(t)
    }
    const up = () => { if (drag !== 'seek') onRange(clip.start, clip.end, true); setDrag(null) }
    window.addEventListener('pointermove', move)
    window.addEventListener('pointerup', up)
    return () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up) }
  })

  const ticks = 6
  return (
    <div>
      <div ref={ref} className="timeline" onPointerDown={(e) => { onSeek(fromEvent(e)); setDrag('seek') }}>
        <canvas ref={canvas} />
        <div className="tl-range" style={{ left: `${toX(clip.start)}%`, width: `${toX(clip.end) - toX(clip.start)}%` }} />
        <div className="tl-handle" style={{ left: `${toX(clip.start)}%` }} onPointerDown={(e) => { e.stopPropagation(); setDrag('start') }} title="Drag to change the start" />
        <div className="tl-handle" style={{ left: `${toX(clip.end)}%` }} onPointerDown={(e) => { e.stopPropagation(); setDrag('end') }} title="Drag to change the end" />
        {time >= vs && time <= ve && <div className="tl-playhead" style={{ left: `${toX(time)}%` }} />}
      </div>
      <div className="tl-ruler">{Array.from({ length: ticks + 1 }, (_, i) => <span key={i}>{fmtTime(vs + ((ve - vs) * i) / ticks)}</span>)}</div>
    </div>
  )
}

/* ------------------------------------------------------- live caption overlay */
function LiveCaption({ words, clip, t, template, position }) {
  const per = WORDS_PER_PAGE[template] || 3
  const inClip = words.filter((w) => !w.event && w.s < clip.end && w.e > clip.start)
  const pages = []
  let cur = []
  for (const w of inClip) {
    if (cur.length && (cur.length >= per || w.s - cur[cur.length - 1].e > 0.6 || /[.!?]$/.test(cur[cur.length - 1].w))) { pages.push(cur); cur = [] }
    cur.push(w)
  }
  if (cur.length) pages.push(cur)
  const page = pages.find((p, i) => t >= p[0].s && t < Math.min(pages[i + 1]?.[0].s ?? Infinity, p[p.length - 1].e + 0.5))
  if (!page) return null
  const active = page.reduce((a, w, i) => (t >= w.s ? i : a), 0)
  const upper = ['bold_pop', 'boxed', 'neon'].includes(template)
  const top = { upper: '22%', middle: '50%', lower: '72%' }[position] || '72%'
  const base = {
    bold_pop: { color: '#fff', WebkitTextStroke: '1.5px #000', textShadow: '0 2px 0 #000', fontFamily: '"Arial Black", Impact, sans-serif' },
    boxed: { color: '#fff', WebkitTextStroke: '1px #000', fontFamily: 'Arial, sans-serif' },
    karaoke: { color: '#fff', WebkitTextStroke: '1px #000', fontFamily: '"Arial Rounded MT Bold", Arial, sans-serif', fontSize: 16 },
    neon: { color: '#7DF9FF', textShadow: '0 0 8px #00E5FF, 0 0 2px #00E5FF', fontFamily: 'Futura, sans-serif' },
    minimal: { color: '#fff', textShadow: '1px 2px 4px rgba(0,0,0,.8)', fontWeight: 600, fontSize: 15, fontFamily: '"Avenir Next", Helvetica, sans-serif' },
  }[template] || {}
  const activeStyle = {
    bold_pop: { color: '#FFE600', transform: 'scale(1.08)' }, boxed: { background: '#7C5CFF', borderRadius: 5, padding: '0 4px' },
    karaoke: { color: '#39FF88' }, neon: { color: '#FF4FD8', textShadow: '0 0 10px #FF4FD8' }, minimal: {},
  }[template] || {}
  return (
    <div className="live-cap" style={{ top, transform: 'translateY(-50%)', ...base }}>
      {page.map((w, i) => (
        <span key={i} style={i === active || (template === 'karaoke' && i < active) ? activeStyle : undefined}>
          {upper ? w.w.toUpperCase().replace(/[.,;:]+$/, '') : w.w}
        </span>
      ))}
    </div>
  )
}

/* -------------------------------------------------------------------- editor */
export default function Editor({ pid, cid }) {
  const { toast, jobs, settings, onJobDone } = useApp()
  const [project, setProject] = useState(null)
  const [clip, setClip] = useState(null)
  const [words, setWords] = useState([])
  const [analysis, setAnalysis] = useState({})
  const [templates, setTemplates] = useState([])
  const [music, setMusic] = useState([])
  const [time, setTime] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [loop, setLoop] = useState(true)
  const [view, setView] = useState(null)
  const [saved, setSaved] = useState('saved')
  const [editWord, setEditWord] = useState(null)
  const [exporting, setExporting] = useState(false)
  const [previewJob, setPreviewJob] = useState(null)
  const [showPreview, setShowPreview] = useState(null)
  const [error, setError] = useState(null)
  const video = useRef(null)
  const canvas = useRef(null)
  const saveTimer = useRef(null)
  const clipRef = useRef(null)
  clipRef.current = clip

  const load = useCallback(async () => {
    try {
      const p = await api.get(`/api/projects/${pid}`)
      const c = p.clips.find((x) => x.id === cid)
      if (!c) throw new Error('This clip no longer exists.')
      setProject(p)
      setClip((old) => (old ? { ...old, camera: c.camera, faces_found: c.faces_found, thumb: c.thumb, crop_mode: c.crop_mode, text: c.text } : c))
      return { p, c }
    } catch (e) { setError(e.message) }
  }, [pid, cid])

  useEffect(() => {
    (async () => {
      const r = await load()
      if (!r) return
      const pad = Math.max(8, (r.c.end - r.c.start) * 0.4)
      setView([Math.max(0, r.c.start - pad), Math.min(r.p.source.duration, r.c.end + pad)])
      api.get(`/api/projects/${pid}/transcript`).then((t) => setWords(t.words || []))
      api.get(`/api/projects/${pid}/analysis`).then(setAnalysis)
      api.get('/api/templates').then(setTemplates)
      api.get('/api/music').then(setMusic)
    })()
  }, [load, pid])

  useEffect(() => onJobDone((j) => {
    if (j.clip_id !== cid) return
    if (j.kind === 'track') load()
    if (j.kind === 'preview' && j.status === 'done') setShowPreview(Date.now())
  }), [onJobDone, cid, load])

  // ---- persistence (debounced PATCH)
  const persist = useCallback((patch, delay = 500) => {
    setSaved('saving')
    clearTimeout(saveTimer.current)
    saveTimer.current = setTimeout(async () => {
      try {
        const r = await api.patch(`/api/projects/${pid}/clips/${cid}`, patch)
        setClip((c) => ({ ...c, text: r.clip.text, thumb: r.clip.thumb }))
        setSaved('saved')
      } catch (e) { setSaved('error'); toast(e.message, 'bad') }
    }, delay)
  }, [pid, cid, toast])
  const pending = useRef({})
  const change = (patch, delay) => {
    setClip((c) => ({ ...c, ...patch }))
    pending.current = { ...pending.current, ...patch }
    const p = pending.current
    persist(p, delay)
    setTimeout(() => { if (pending.current === p) pending.current = {} }, (delay ?? 500) + 50)
  }

  // ---- playback loop: draws the 9:16 preview from the one decoded video
  useEffect(() => {
    let raf
    const draw = () => {
      const v = video.current, c = canvas.current, cl = clipRef.current
      if (v && cl) {
        const t = v.currentTime
        setTime(t)
        if (!v.paused && t >= cl.end) {
          if (loop) v.currentTime = cl.start
          else v.pause()
        }
        if (c && v.videoWidth) {
          const g = c.getContext('2d')
          const W = v.videoWidth, H = v.videoHeight
          const cw = Math.min(W, H * 9 / 16), ch = Math.min(H, W * 16 / 9)
          if (cl.crop_mode === 'fit' || W / H <= 9 / 16 + 0.01) {
            g.fillStyle = '#000'; g.fillRect(0, 0, c.width, c.height)
            const s = Math.min(c.width / W, c.height / H)
            g.filter = 'blur(14px) brightness(0.8)'
            const sb = Math.max(c.width / W, c.height / H)
            g.drawImage(v, (c.width - W * sb) / 2, (c.height - H * sb) / 2, W * sb, H * sb)
            g.filter = 'none'
            g.drawImage(v, (c.width - W * s) / 2, (c.height - H * s) / 2, W * s, H * s)
          } else {
            let left
            if (cl.crop_mode === 'manual') left = (W - cw) * (cl.manual_x ?? 0.5)
            else left = Math.min(W - cw, Math.max(0, cropCentre(cl, t - cl.start) * W - cw / 2))
            g.drawImage(v, left, (H - ch) / 2, cw, ch, 0, 0, c.width, c.height)
          }
        }
      }
      raf = requestAnimationFrame(draw)
    }
    raf = requestAnimationFrame(draw)
    return () => cancelAnimationFrame(raf)
  }, [loop])

  const seek = (t) => { if (video.current) video.current.currentTime = Math.max(0, t) }
  const togglePlay = () => {
    const v = video.current
    if (!v) return
    if (v.paused) { if (v.currentTime < clip.start || v.currentTime >= clip.end) v.currentTime = clip.start; v.play() } else v.pause()
  }
  useEffect(() => {
    const on = (e) => {
      if (['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)) return
      if (e.code === 'Space') { e.preventDefault(); togglePlay() }
      if (e.key === 'i') setRange(Math.min(time, clip.end - 1), clip.end, true)
      if (e.key === 'o') setRange(clip.start, Math.max(time, clip.start + 1), true)
    }
    window.addEventListener('keydown', on)
    return () => window.removeEventListener('keydown', on)
  })

  const setRange = (s, e, commit) => {
    s = Math.max(0, Math.round(s * 100) / 100)
    e = Math.min(project.source.duration, Math.round(e * 100) / 100)
    setClip((c) => ({ ...c, start: s, end: e }))
    if (commit) change({ start: s, end: e }, 50)
  }
  const zoom = (f) => {
    const mid = (clip.start + clip.end) / 2
    const half = Math.max(5, ((view[1] - view[0]) * f) / 2)
    setView([Math.max(0, mid - half), Math.min(project.source.duration, mid + half)])
  }

  const saveWord = async (idx, text) => {
    setEditWord(null)
    if (!text.trim() || text === words[idx].w) return
    try {
      await api.patch(`/api/projects/${pid}/transcript`, { edits: { [idx]: text.trim() } })
      setWords((ws) => ws.map((w, i) => (i === idx ? { ...w, w: text.trim() } : w)))
      toast('Caption word updated', 'good', 2000)
    } catch (e) { toast(e.message, 'bad') }
  }

  const renderPreview = async () => {
    try { const j = await api.post(`/api/projects/${pid}/clips/${cid}/preview`); setPreviewJob(j.id) } catch (e) { toast(e.message, 'bad') }
  }
  const uploadMusic = async (file) => {
    try {
      const m = await uploadFile(`/api/music/upload?filename=${encodeURIComponent(file.name)}`, file)
      setMusic(await api.get('/api/music'))
      change({ music: { path: m.path, name: m.name, volume: 0.15, duck: true } }, 0)
    } catch (e) { toast(e.message, 'bad') }
  }

  const transcriptWords = useMemo(() => {
    if (!view) return []
    return words.map((w, i) => ({ ...w, i })).filter((w) => !w.event && w.e >= view[0] && w.s <= view[1])
  }, [words, view])

  if (error) return <div className="page"><div className="alert bad">{error}</div><button className="btn" style={{ marginTop: 12 }} onClick={() => navigate(`/project/${pid}`)}>Back to project</button></div>
  if (!project || !clip || !view) return <div className="page"><Loader2 className="spin" /></div>

  const src = project.source
  const canCrop = src.width / src.height > 9 / 16 + 0.01
  const cw = Math.min(src.width, src.height * 9 / 16)
  const rel = time - clip.start
  let boxLeft = null
  if (canCrop && clip.crop_mode !== 'fit') {
    const left = clip.crop_mode === 'manual' ? (src.width - cw) * (clip.manual_x ?? 0.5)
      : Math.min(src.width - cw, Math.max(0, cropCentre(clip, Math.max(0, rel)) * src.width - cw / 2))
    boxLeft = (left / src.width) * 100
  }
  const trackJob = jobs.find((j) => j.clip_id === cid && j.kind === 'track' && ['queued', 'running'].includes(j.status))
  const pJob = jobs.find((j) => j.id === previewJob)
  const pBusy = pJob && ['queued', 'running'].includes(pJob.status)
  const minSilence = settings?.min_silence_seconds ?? 0.6
  const cutSecs = clip.remove_silence ? (analysis.silences || []).reduce((acc, [a, b]) => {
    const ov = Math.min(b, clip.end) - Math.max(a, clip.start)
    return b - a >= minSilence && ov > 0.25 ? acc + Math.max(0, ov - 0.24) : acc
  }, 0) : 0

  return (
    <div className="page" style={{ maxWidth: 1500 }}>
      <div className="page-head" style={{ marginBottom: 16 }}>
        <div style={{ minWidth: 0 }}>
          <div className="small faint" style={{ cursor: 'pointer' }} onClick={() => navigate(`/project/${pid}`)}>← {project.name}</div>
          <input className="input" value={clip.title} onChange={(e) => change({ title: e.target.value }, 700)}
            style={{ fontSize: 20, fontWeight: 650, height: 42, marginTop: 4, background: 'transparent', borderColor: 'transparent', paddingLeft: 0, width: 'min(640px, 70vw)' }} />
        </div>
        <div className="row">
          <span className="small faint">{saved === 'saving' ? 'Saving…' : saved === 'error' ? 'Not saved' : <><Check size={13} style={{ verticalAlign: -2 }} /> Saved</>}</span>
          <button className="btn" onClick={renderPreview} disabled={pBusy}>{pBusy ? <><Loader2 size={16} className="spin" /> {Math.round((pJob.progress || 0) * 100)}%</> : <><Film size={16} /> Render preview</>}</button>
          <button className="btn primary" onClick={() => setExporting(true)}><Download size={16} /> Export</button>
        </div>
      </div>

      <div className="editor">
        <div className="stack" style={{ gap: 14, minWidth: 0 }}>
          <div className="card">
            <div className="stage">
              <div>
                <div className="player-wrap" style={{ aspectRatio: `${src.width}/${src.height}`, maxHeight: '52vh', margin: '0 auto' }}>
                  <video ref={video} src={`/api/projects/${pid}/media`} preload="auto" playsInline
                    onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)}
                    onLoadedMetadata={() => seek(clip.start)} onClick={togglePlay} />
                  {boxLeft != null && <div className="crop-box" style={{ left: `${boxLeft}%`, width: `${(cw / src.width) * 100}%` }} />}
                </div>
                <div className="controls">
                  <button className="btn icon" onClick={() => seek(clip.start)} title="Go to clip start"><SkipBack size={16} /></button>
                  <button className="btn primary icon" onClick={togglePlay} title="Play / pause (space)">{playing ? <Pause size={16} /> : <Play size={16} />}</button>
                  <span className="mono" style={{ minWidth: 150 }}>{fmtTime(time)} <span className="faint">/ {fmtTime(src.duration)}</span></span>
                  <button className={`btn sm ${loop ? '' : 'ghost'}`} onClick={() => setLoop(!loop)} title="Loop the clip"><Repeat size={14} /> Loop</button>
                  <div style={{ flex: 1 }} />
                  <button className="btn sm" onClick={() => setRange(Math.min(time, clip.end - 1), clip.end, true)} title="Set start to playhead (I)"><CornerDownRight size={14} /> Set start</button>
                  <button className="btn sm" onClick={() => setRange(clip.start, Math.max(time, clip.start + 1), true)} title="Set end to playhead (O)"><CornerDownLeft size={14} /> Set end</button>
                </div>
              </div>
              <div className="stack" style={{ gap: 6, alignItems: 'center' }}>
                <div className="vertical-preview">
                  <canvas ref={canvas} width={360} height={640} style={{ width: '100%', height: '100%' }} />
                  {clip.captions && time >= clip.start && time <= clip.end &&
                    <LiveCaption words={words} clip={clip} t={time} template={clip.caption_template} position={clip.caption_position} />}
                </div>
                <div className="small faint" style={{ textAlign: 'center', maxWidth: 230 }}>Live 9:16 preview (approximate).<br />“Render preview” shows the exact result.</div>
              </div>
            </div>
          </div>

          <div className="card">
            <div className="spread" style={{ marginBottom: 10 }}>
              <h3>Timeline</h3>
              <div className="row small muted">
                <span><span style={{ display: 'inline-block', width: 10, height: 10, background: 'rgba(239,68,68,.45)', borderRadius: 2, verticalAlign: -1 }} /> silence to cut</span>
                <button className="btn sm icon" onClick={() => zoom(0.6)} title="Zoom in"><ZoomIn size={14} /></button>
                <button className="btn sm icon" onClick={() => zoom(1.6)} title="Zoom out"><ZoomOut size={14} /></button>
              </div>
            </div>
            <Timeline duration={src.duration} view={view} clip={clip} time={time} waveform={analysis.waveform} rate={analysis.waveform_rate || 4}
              silences={analysis.silences || []} minSilence={minSilence} onSeek={seek} onRange={setRange} />
            <div className="row wrap" style={{ marginTop: 12, gap: 16 }}>
              <div className="field" style={{ width: 130 }}><label>Start (s)</label>
                <input className="input" type="number" step="0.1" value={clip.start} onChange={(e) => setClip({ ...clip, start: +e.target.value })} onBlur={() => setRange(clip.start, clip.end, true)} /></div>
              <div className="field" style={{ width: 130 }}><label>End (s)</label>
                <input className="input" type="number" step="0.1" value={clip.end} onChange={(e) => setClip({ ...clip, end: +e.target.value })} onBlur={() => setRange(clip.start, clip.end, true)} /></div>
              <div className="stack" style={{ gap: 2 }}>
                <span className="small muted">Length {fmtDur(clip.end - clip.start)}{cutSecs > 0.5 && <> → about <b>{fmtDur(clip.end - clip.start - cutSecs)}</b> after removing silence</>}</span>
                <span className="small faint">Drag the purple handles, or press <span className="kbd">I</span> / <span className="kbd">O</span> to set start / end at the playhead.</span>
              </div>
            </div>
          </div>

          <div className="card">
            <div className="spread" style={{ marginBottom: 10 }}>
              <h3>Transcript & captions</h3>
              <span className="small faint">Click a word to jump · double-click to fix a caption typo</span>
            </div>
            <div className="transcript">
              {transcriptWords.length === 0 && <span className="faint">No speech detected in this part of the video.</span>}
              {transcriptWords.map((w) => {
                const inClip = w.s >= clip.start && w.s < clip.end
                const now = time >= w.s && time < w.e
                return editWord === w.i
                  ? <input key={w.i} autoFocus className="tw-edit" defaultValue={w.w} onBlur={(e) => saveWord(w.i, e.target.value)}
                      onKeyDown={(e) => { if (e.key === 'Enter') e.target.blur(); if (e.key === 'Escape') setEditWord(null) }} />
                  : <span key={w.i} className={`tw ${inClip ? '' : 'out'} ${now ? 'now' : ''}`} onClick={() => seek(w.s)} onDoubleClick={() => setEditWord(w.i)}>{w.w} </span>
              })}
            </div>
          </div>
        </div>

        <div className="side">
          <div className="card">
            <div className="spread"><div className="section-label" style={{ margin: 0 }}>Estimated potential</div><ScoreBadge score={clip.score} /></div>
            <div className="chips" style={{ marginTop: 10 }}>{(clip.reasons || []).map((r) => <span key={r} className="chip">{r}</span>)}</div>
            <div className="small faint" style={{ marginTop: 8 }}>A heuristic estimate, not a prediction of views.</div>
          </div>

          <div className="card">
            <div className="section-label">Captions</div>
            <Toggle label="Animated captions" checked={clip.captions} onChange={(v) => change({ captions: v }, 0)} />
            {clip.captions && <>
              <div className="tpl-grid" style={{ marginTop: 8 }}>
                {templates.map((t) => (
                  <button key={t.id} className={`tpl ${clip.caption_template === t.id ? 'on' : ''}`} title={t.description} onClick={() => change({ caption_template: t.id }, 0)}>
                    <img src={`/api/templates/${t.id}/preview.png?v=2`} alt={t.name} /><div>{t.name}</div>
                  </button>
                ))}
              </div>
              <div className="spread" style={{ marginTop: 12 }}>
                <span className="small muted">Position</span>
                <Seg value={clip.caption_position} onChange={(v) => change({ caption_position: v }, 0)} options={[['upper', 'Top'], ['middle', 'Middle'], ['lower', 'Bottom']]} />
              </div>
            </>}
          </div>

          <div className="card">
            <div className="section-label">Framing (9:16)</div>
            {canCrop ? <>
              <Seg value={clip.crop_mode} onChange={(v) => change({ crop_mode: v }, 0)} options={[['face', 'Face track'], ['center', 'Center'], ['manual', 'Manual'], ['fit', 'Fit']]} />
              {clip.crop_mode === 'face' && (
                <div className="small muted" style={{ marginTop: 10 }}>
                  {trackJob ? <span className="row"><Loader2 size={13} className="spin" /> Tracking faces…</span>
                    : clip.camera ? <span className="row"><ScanFace size={14} color="#22c55e" /> Face found in {Math.round((clip.faces_found || 0) * 100)}% of sampled frames</span>
                      : <span className="row" style={{ color: '#fcd34d' }}><AlertTriangle size={14} /> No face found: centred crop is used</span>}
                </div>
              )}
              {clip.crop_mode === 'manual' && (
                <div className="field" style={{ marginTop: 10 }}><label>Horizontal position</label>
                  <input type="range" min="0" max="1" step="0.01" value={clip.manual_x ?? 0.5} onChange={(e) => change({ manual_x: +e.target.value }, 400)} /></div>
              )}
              {clip.crop_mode === 'fit' && <div className="small faint" style={{ marginTop: 10 }}>Whole frame shown over a blurred background.</div>}
            </> : <div className="small muted">This video is already vertical: it is used full-frame.</div>}
          </div>

          <div className="card">
            <div className="section-label">Audio</div>
            <Toggle label="Remove silences" hint={`Cuts pauses over ${minSilence}s${cutSecs > 0.5 ? ` · saves ~${cutSecs.toFixed(1)}s` : ''}`} checked={clip.remove_silence} onChange={(v) => change({ remove_silence: v }, 0)} />
            <div className="divider" />
            <div className="field">
              <label><Music size={12} style={{ verticalAlign: -1 }} /> Background music</label>
              <div className="row">
                <select className="select" value={clip.music?.path || ''} onChange={(e) => {
                  const m = music.find((x) => x.path === e.target.value)
                  change({ music: m ? { path: m.path, name: m.name, volume: clip.music?.volume ?? 0.15, duck: clip.music?.duck ?? true } : null }, 0)
                }}>
                  <option value="">None</option>
                  {music.map((m) => <option key={m.path} value={m.path}>{m.name}</option>)}
                </select>
                <label className="btn icon" title="Add a music file (MP3, M4A, WAV…)"><Upload size={15} />
                  <input type="file" accept="audio/*,.mp3,.m4a,.wav,.aac,.flac,.ogg,.aiff" hidden onChange={(e) => { if (e.target.files[0]) uploadMusic(e.target.files[0]); e.target.value = '' }} /></label>
              </div>
              <div className="hint">Use music you have the rights to. It loops to the clip length and fades out.</div>
            </div>
            {clip.music && <>
              <div className="field" style={{ marginTop: 10 }}><label>Music volume: {Math.round((clip.music.volume ?? 0.15) * 100)}%</label>
                <input type="range" min="0" max="1" step="0.01" value={clip.music.volume ?? 0.15} onChange={(e) => change({ music: { ...clip.music, volume: +e.target.value } }, 500)} /></div>
              <Toggle label="Lower music while speaking" hint="Automatic ducking" checked={clip.music.duck ?? true} onChange={(v) => change({ music: { ...clip.music, duck: v } }, 0)} />
            </>}
          </div>

          <button className="btn primary lg" onClick={() => setExporting(true)}><Wand2 size={18} /> Export this clip</button>
        </div>
      </div>

      {exporting && <ExportDialog project={project} clipIds={[cid]} onClose={() => setExporting(false)} />}
      {showPreview && (
        <Modal title="Rendered preview (low resolution)" onClose={() => setShowPreview(null)} footer={<>
          <span className="small faint" style={{ marginRight: 'auto' }}>This is exactly what will be exported, at lower resolution and quality.</span>
          <button className="btn" onClick={() => setShowPreview(null)}>Close</button>
          <button className="btn primary" onClick={() => { setShowPreview(null); setExporting(true) }}><Download size={16} /> Export full quality</button></>}>
          <div style={{ display: 'grid', placeItems: 'center' }}>
            <video src={`/api/projects/${pid}/clips/${cid}/preview.mp4?t=${showPreview}`} controls autoPlay playsInline style={{ maxHeight: '70vh', maxWidth: '100%', borderRadius: 12, background: '#000' }} />
          </div>
        </Modal>
      )}
    </div>
  )
}
