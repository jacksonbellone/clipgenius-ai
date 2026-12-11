import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Play, Pause, SkipBack, Download, Loader2, Film, ZoomIn, ZoomOut, Music, Upload, Repeat, CornerDownRight, CornerDownLeft, Check, ScanFace, AlertTriangle, Wand2, RefreshCw, RotateCcw, Pencil, Users, Bookmark } from 'lucide-react'
import { api, uploadFile, fmtTime, fmtDur, cropCentre } from '../api.js'
import { useApp, navigate } from '../App.jsx'
import { ExportDialog, Modal, ScoreBadge, Seg, Toggle, FORMATS } from '../components/ui.jsx'

const FONT_CSS = {
  arial_black: '"Arial Black", Impact, sans-serif', impact: 'Impact, "Arial Black", sans-serif',
  helvetica_bold: 'Helvetica, Arial, sans-serif', helvetica_neue: '"Helvetica Neue", Helvetica, sans-serif',
  avenir_heavy: '"Avenir Next", Avenir, sans-serif', avenir: '"Avenir Next", Avenir, sans-serif',
  futura: 'Futura, "Trebuchet MS", sans-serif', rounded: '"Arial Rounded MT Bold", Arial, sans-serif',
  arial_bold: 'Arial, sans-serif', verdana: 'Verdana, sans-serif', trebuchet: '"Trebuchet MS", sans-serif',
  georgia: 'Georgia, serif', courier: '"Courier New", monospace', comic: '"Comic Sans MS", cursive',
}
const FONT_WEIGHT = { avenir: 500, avenir_heavy: 900 }
const TPL_SIZE = { bold_pop: 92, boxed: 80, karaoke: 76, neon: 88, minimal: 64, clean_pro: 72 }
const POS_Y = { upper: 0.22, middle: 0.5, lower: 0.70 }
const RES_ASPECT = { '1080x1920': 9 / 16, '1080x1080': 1, '1920x1080': 16 / 9 }
// must match captions.safe_area() in the backend
const safeArea = (aspect) => (aspect < 1 / 1.2 ? [0.06, 0.87, 0.12, 0.78] : Math.abs(aspect - 1) < 0.2 ? [0.06, 0.94, 0.08, 0.88] : [0.05, 0.95, 0.06, 0.92])

/* ------------------------------------------------------------------ timeline */
function Timeline({ duration, view, clip, time, waveform, rate, silences, minSilence, onSeek, onRange, speakers = [], topics = [] }) {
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
        {speakers.filter((m) => m.t >= vs && m.t <= ve).map((m) => <div key={'s' + m.t} className="tl-mark speaker" style={{ left: `${toX(m.t)}%` }} title={`Likely speaker change at ${fmtTime(m.t)}`} />)}
        {topics.filter((m) => m.t >= vs && m.t <= ve).map((m) => <div key={'t' + m.t} className="tl-mark topic" style={{ left: `${toX(m.t)}%` }} title={`Likely topic change at ${fmtTime(m.t)}`} />)}
        {time >= vs && time <= ve && <div className="tl-playhead" style={{ left: `${toX(time)}%` }} />}
      </div>
      <div className="tl-ruler">{Array.from({ length: ticks + 1 }, (_, i) => <span key={i}>{fmtTime(vs + ((ve - vs) * i) / ticks)}</span>)}</div>
    </div>
  )
}

/* ------------------------------------------------------- live caption overlay */
// Uses the backend's own phrase grouping and keyword marks, and the same style/safe-area rules,
// so the live preview matches the export closely ("Render preview" is pixel-exact).
function LiveCaption({ pages, t, tpl, style, position, aspect, boxW, boxH }) {
  if (!tpl) return null
  const idx = pages.findIndex((p, i) => t >= p[0].s && t < Math.min(pages[i + 1]?.[0].s ?? Infinity, p[p.length - 1].e + 0.6))
  if (idx < 0) return null
  const page = pages[idx]
  const active = page.reduce((a, w, i) => (t >= w.s ? i : a), 0)
  const d = tpl.defaults || {}
  const st = { ...d, ...style }
  const upper = st.upper
  const unit = Math.min(boxW, boxH) / 1080
  const fontPx = (TPL_SIZE[tpl.id] || 80) * ((style.size || 100) / 100) * unit
  const [l, r, top, bottom] = safeArea(aspect)
  const bandH = fontPx * 3.6
  const centre = style.y ?? POS_Y[position] ?? 0.7
  const y = Math.min(Math.max(top * boxH, centre * boxH - bandH / 2), Math.max(top * boxH, bottom * boxH - bandH)) + bandH / 2
  const strokePx = Math.max(0, (st.stroke_w || 0) * unit)
  const base = {
    position: 'absolute', left: `${l * 100}%`, width: `${(r - l) * 100}%`, top: y, transform: 'translateY(-50%)',
    textAlign: 'center', lineHeight: 1.22, fontSize: fontPx, fontFamily: FONT_CSS[st.font] || 'sans-serif',
    fontWeight: FONT_WEIGHT[st.font] || 800, color: st.fill, pointerEvents: 'none',
    WebkitTextStroke: strokePx ? `${strokePx}px ${st.stroke}` : undefined, paintOrder: 'stroke fill',
    textShadow: tpl.id === 'neon' ? '0 0 8px #00E5FF' : tpl.id === 'minimal' ? '1px 2px 4px rgba(0,0,0,.8)' : undefined,
  }
  return (
    <div style={base}>
      <span style={style.box ? { background: 'rgba(0,0,0,.6)', borderRadius: fontPx * 0.28, padding: `${fontPx * 0.1}px ${fontPx * 0.28}px`, boxDecorationBreak: 'clone', WebkitBoxDecorationBreak: 'clone' } : undefined}>
        {page.map((w, i) => {
          const on = i === active || (tpl.id === 'karaoke' && i < active)
          const key = st.emphasis && w.key
          const ws = { color: on ? st.active_fill : key ? st.emphasis_fill : st.fill, display: 'inline-block', margin: `0 ${fontPx * 0.13}px` }
          if (i === active && tpl.id === 'boxed') Object.assign(ws, { background: '#7C5CFF', borderRadius: fontPx * 0.18, padding: `0 ${fontPx * 0.18}px` })
          if (key && !on) ws.transform = 'scale(1.06)'
          return <span key={i} style={ws}>{upper ? w.w.toUpperCase().replace(/[.,;:]+$/, '') : w.w}</span>
        })}
      </span>
    </div>
  )
}

/* ---------------------------------------------------------- caption style */
function CaptionStyle({ tpl, style, fonts, onChange }) {
  const d = tpl?.defaults || {}
  const v = (k) => style[k] ?? d[k]
  const set = (patch) => onChange({ ...style, ...patch })
  const colour = (k, label) => (
    <label className="colour"><input type="color" value={v(k) || '#ffffff'} onChange={(e) => set({ [k]: e.target.value.toUpperCase() })} /><span>{label}</span></label>
  )
  return (
    <div className="stack" style={{ gap: 10, marginTop: 12 }}>
      <div className="field"><label>Font</label>
        <select className="select" value={v('font')} onChange={(e) => set({ font: e.target.value })}>
          {fonts.filter((f) => f.available).map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
        </select></div>
      <div className="field"><label>Size: {style.size || 100}%</label>
        <input type="range" min="50" max="200" step="5" value={style.size || 100} onChange={(e) => set({ size: +e.target.value })} /></div>
      <div className="colours">{colour('fill', 'Text')}{colour('active_fill', 'Spoken word')}{colour('emphasis_fill', 'Keywords')}{colour('stroke', 'Outline')}</div>
      <div className="field"><label>Outline width: {v('stroke_w')}</label>
        <input type="range" min="0" max="20" step="1" value={v('stroke_w') ?? 0} onChange={(e) => set({ stroke_w: +e.target.value })} /></div>
      <div className="field"><label>Words per caption: {v('words_per_page')}</label>
        <input type="range" min="1" max="10" step="1" value={v('words_per_page') ?? 3} onChange={(e) => set({ words_per_page: +e.target.value })} /></div>
      <div className="field"><label>Vertical position {style.y != null ? `: ${Math.round(style.y * 100)}%` : '(preset)'}</label>
        <input type="range" min="0" max="1" step="0.01" value={style.y ?? 0.7} onChange={(e) => set({ y: +e.target.value })} />
        <span className="hint">Captions are always kept inside the platform safe area, clear of app buttons and descriptions.</span></div>
      <Toggle label="UPPERCASE" checked={!!v('upper')} onChange={(x) => set({ upper: x })} />
      <Toggle label="Highlight keywords" hint="Numbers, names and strong words get the keyword colour" checked={!!v('emphasis')} onChange={(x) => set({ emphasis: x })} />
      <Toggle label="Background box" hint="Dark box behind each line for busy backgrounds" checked={!!style.box} onChange={(x) => set({ box: x })} />
      <button className="btn sm ghost" onClick={() => onChange({})}><RotateCcw size={13} /> Reset to template</button>
    </div>
  )
}

/* ---------------------------------------------------------- phrase editor */
function CaptionLines({ pages, onSave, onSeek, t }) {
  const [editing, setEditing] = useState(null)
  if (!pages.length) return <div className="small faint">No speech in this clip.</div>
  return (
    <div className="cap-lines">
      {pages.map((p, k) => {
        const now = t >= p[0].s && t < (pages[k + 1]?.[0].s ?? p[p.length - 1].e + 0.6)
        const text = p.map((w) => w.w).join(' ')
        return (
          <div key={p[0].i + '-' + k} className={`cap-line ${now ? 'now' : ''}`}>
            <span className="mono faint small" style={{ cursor: 'pointer', minWidth: 46 }} onClick={() => onSeek(p[0].s)}>{fmtTime(p[0].s)}</span>
            {editing === k
              ? <input autoFocus className="input sm" defaultValue={text} onFocus={(e) => e.target.select()}
                  onBlur={(e) => { setEditing(null); if (e.target.value.trim() && e.target.value.trim() !== text) onSave(p.map((w) => w.i), e.target.value.trim()) }}
                  onKeyDown={(e) => { if (e.key === 'Enter') e.target.blur(); if (e.key === 'Escape') setEditing(null) }} />
              : <span className="cap-text" onClick={() => onSeek(p[0].s)} onDoubleClick={() => setEditing(k)}>{text}</span>}
            {editing !== k && <button className="btn sm ghost icon" title="Edit this caption" onClick={() => setEditing(k)}><Pencil size={12} /></button>}
          </div>
        )
      })}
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
  const [pages, setPages] = useState([])
  const [fonts, setFonts] = useState([])
  const [format, setFormat] = useState(settings?.export_resolution || '1080x1920')
  const [regen, setRegen] = useState(false)
  const [capJob, setCapJob] = useState(null)
  const formatRef = useRef(format)
  formatRef.current = format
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
      api.get('/api/fonts').then(setFonts)
    })()
  }, [load, pid])

  const loadPages = useCallback(() => {
    api.get(`/api/projects/${pid}/clips/${cid}/caption-pages`).then(setPages).catch(() => {})
  }, [pid, cid])

  useEffect(() => onJobDone((j) => {
    if (j.kind === 'captions' && j.project_id === pid) {
      api.get(`/api/projects/${pid}/transcript`).then((t) => setWords(t.words || []))
      loadPages(); load()
      if (j.status === 'done') toast('Captions regenerated', 'good')
      return
    }
    if (j.clip_id !== cid) return
    if (j.kind === 'track') load()
    if (j.kind === 'preview' && j.status === 'done') setShowPreview(Date.now())
  }), [onJobDone, cid, pid, load, loadPages, toast])

  // ---- persistence (debounced PATCH)
  const persist = useCallback((patch, delay = 500) => {
    setSaved('saving')
    clearTimeout(saveTimer.current)
    saveTimer.current = setTimeout(async () => {
      try {
        const r = await api.patch(`/api/projects/${pid}/clips/${cid}`, patch)
        setClip((c) => ({ ...c, text: r.clip.text, thumb: r.clip.thumb, start: r.clip.start, end: r.clip.end }))
        setSaved('saved')
        loadPages()
      } catch (e) { setSaved('error'); toast(e.message, 'bad') }
    }, delay)
  }, [pid, cid, toast, loadPages])
  useEffect(() => { if (clip) loadPages() }, [words, clip?.id]) // eslint-disable-line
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
          const A = RES_ASPECT[formatRef.current] || 9 / 16
          const cw = Math.min(W, H * A), ch = Math.min(H, W / A)
          if (cl.crop_mode === 'fit' || W / H <= A + 0.01) {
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
            // punch-in zoom preview is only shown in "Render preview" (it depends on the cut points)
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

  const savePhrase = async (indices, text) => {
    try {
      await api.patch(`/api/projects/${pid}/transcript`, { phrase: { indices, text } })
      const t = await api.get(`/api/projects/${pid}/transcript`)
      setWords(t.words || [])
      toast('Caption updated', 'good', 2000)
    } catch (e) { toast(e.message, 'bad') }
  }
  const regenerate = async (model, language) => {
    setRegen(false)
    try { const j = await api.post(`/api/projects/${pid}/captions/regenerate`, { model, language }); setCapJob(j.id); toast('Regenerating captions…', 'good', 2000) } catch (e) { toast(e.message, 'bad') }
  }
  const renderPreview = async () => {
    try { const j = await api.post(`/api/projects/${pid}/clips/${cid}/preview`, { resolution: format }); setPreviewJob(j.id) } catch (e) { toast(e.message, 'bad') }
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
  const aspect = RES_ASPECT[format] || 9 / 16
  const canCrop = src.width / src.height > aspect + 0.01
  const cw = Math.min(src.width, src.height * aspect)
  const fmtName = { '1080x1920': '9:16', '1080x1080': '1:1', '1920x1080': '16:9' }[format]
  const tpl = templates.find((x) => x.id === clip.caption_template)
  const capStyle = clip.caption_style || {}
  const pvW = aspect >= 1 ? 480 : aspect === 1 ? 400 : 360
  const pvH = Math.round(pvW / aspect)
  const cJob = jobs.find((j) => j.id === capJob || (j.kind === 'captions' && j.project_id === pid && ['queued', 'running'].includes(j.status)))
  const cBusy = cJob && ['queued', 'running'].includes(cJob.status)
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
                <Seg value={format} onChange={setFormat} options={FORMATS.map(([v]) => [v, { '1080x1920': '9:16', '1080x1080': '1:1', '1920x1080': '16:9' }[v]])} />
                <div className="vertical-preview" style={{ width: aspect >= 1 ? 300 : aspect === 1 ? 260 : 230, aspectRatio: `${aspect}` }}>
                  <canvas ref={canvas} width={pvW} height={pvH} style={{ width: '100%', height: '100%' }} />
                  {clip.captions && time >= clip.start && time <= clip.end &&
                    <LiveCaption pages={pages} t={time} tpl={tpl} style={capStyle} position={clip.caption_position} aspect={aspect}
                      boxW={aspect >= 1 ? 300 : aspect === 1 ? 260 : 230} boxH={(aspect >= 1 ? 300 : aspect === 1 ? 260 : 230) / aspect} />}
                </div>
                <div className="small faint" style={{ textAlign: 'center', maxWidth: 260 }}>Live {fmtName} preview.<br />“Render preview” shows the exact result.</div>
              </div>
            </div>
          </div>

          <div className="card">
            <div className="spread" style={{ marginBottom: 10 }}>
              <h3>Timeline</h3>
              <div className="row small muted">
                <span><span style={{ display: 'inline-block', width: 10, height: 10, background: 'rgba(239,68,68,.45)', borderRadius: 2, verticalAlign: -1 }} /> silence to cut</span>
                <span><Users size={12} color="#38bdf8" style={{ verticalAlign: -2 }} /> speaker change</span>
                <span><Bookmark size={12} color="#f59e0b" style={{ verticalAlign: -2 }} /> topic change</span>
                <button className="btn sm icon" onClick={() => zoom(0.6)} title="Zoom in"><ZoomIn size={14} /></button>
                <button className="btn sm icon" onClick={() => zoom(1.6)} title="Zoom out"><ZoomOut size={14} /></button>
              </div>
            </div>
            <Timeline duration={src.duration} view={view} clip={clip} time={time} waveform={analysis.waveform} rate={analysis.waveform_rate || 4}
              silences={analysis.silences || []} minSilence={minSilence} onSeek={seek} onRange={setRange}
              speakers={analysis.speakers || []} topics={analysis.topics || []} />
            <div className="row wrap" style={{ marginTop: 12, gap: 16 }}>
              <div className="field" style={{ width: 130 }}><label>Start (s)</label>
                <input className="input" type="number" step="0.1" value={clip.start} onChange={(e) => setClip({ ...clip, start: +e.target.value })} onBlur={() => setRange(clip.start, clip.end, true)} /></div>
              <div className="field" style={{ width: 130 }}><label>End (s)</label>
                <input className="input" type="number" step="0.1" value={clip.end} onChange={(e) => setClip({ ...clip, end: +e.target.value })} onBlur={() => setRange(clip.start, clip.end, true)} /></div>
              <div className="stack" style={{ gap: 2 }}>
                <span className="small muted">Length {fmtDur(clip.end - clip.start)}{cutSecs > 0.5 && <> → about <b>{fmtDur(clip.end - clip.start - cutSecs)}</b> after removing silence</>}</span>
                <span className="small faint">Drag the purple handles, or press <span className="kbd">I</span> / <span className="kbd">O</span>. Edges snap to word boundaries, so words are never cut off.</span>
              </div>
            </div>
          </div>

          <div className="card">
            <div className="spread" style={{ marginBottom: 10 }}>
              <h3>Captions in this clip</h3>
              <button className="btn sm" disabled={cBusy} onClick={() => setRegen(true)}>
                {cBusy ? <><Loader2 size={13} className="spin" /> {cJob.stage} {Math.round((cJob.progress || 0) * 100)}%</> : <><RefreshCw size={13} /> Regenerate captions</>}</button>
            </div>
            <CaptionLines pages={pages} t={time} onSeek={seek} onSave={savePhrase} />
          </div>

          <div className="card">
            <div className="spread" style={{ marginBottom: 10 }}>
              <h3>Transcript</h3>
              <span className="small faint">Click a word to jump · double-click to fix a single word</span>
            </div>
            <div className="transcript">
              {transcriptWords.length === 0 && <span className="faint">No speech detected in this part of the video.</span>}
              {transcriptWords.map((w) => {
                const inClip = w.s >= clip.start && w.s < clip.end
                const now = time >= w.s && time < w.e
                return editWord === w.i
                  ? <input key={w.i} autoFocus className="tw-edit" defaultValue={w.w} onFocus={(e) => e.target.select()} onBlur={(e) => saveWord(w.i, e.target.value)}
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
                <Seg value={capStyle.y != null ? '' : clip.caption_position} onChange={(v) => { const { y, ...rest } = capStyle; change({ caption_position: v, caption_style: rest }, 0) }} options={[['upper', 'Top'], ['middle', 'Middle'], ['lower', 'Bottom']]} />
              </div>
              <details className="style-box">
                <summary>Customise style</summary>
                <img className="style-sample" alt="Style sample" src={`/api/templates/${clip.caption_template}/preview.png?text=${encodeURIComponent('Earn $100 today')}&style=${encodeURIComponent(JSON.stringify(capStyle))}`} />
                <CaptionStyle tpl={tpl} style={capStyle} fonts={fonts} onChange={(st) => change({ caption_style: st }, 400)} />
              </details>
            </>}
          </div>

          <div className="card">
            <div className="section-label">Framing ({fmtName})</div>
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
            </> : <div className="small muted">The video already fits {fmtName}: it is used full-frame.</div>}
          </div>

          <div className="card">
            <div className="section-label">Audio</div>
            <Toggle label="Remove silences" hint={`Cuts pauses over ${minSilence}s${cutSecs > 0.5 ? ` · saves ~${cutSecs.toFixed(1)}s` : ''} · never inside a word, with click-free audio fades`} checked={clip.remove_silence} onChange={(v) => change({ remove_silence: v }, 0)} />
            {clip.remove_silence && <div className="spread" style={{ margin: '6px 0 4px' }}>
              <span className="small muted">Cut style</span>
              <Seg value={clip.cut_style || 'jump'} onChange={(v) => change({ cut_style: v }, 0)} options={[['jump', 'Clean cut'], ['zoom', 'Zoom cut']]} />
            </div>}
            {clip.remove_silence && clip.cut_style === 'zoom' && <div className="hint">Subtle 8% punch-in on every other segment, so cuts look intentional. Visible in “Render preview”.</div>}
            <Toggle label="Even out loudness" hint="Normalise speech to -16 LUFS (social media standard)" checked={clip.normalize_audio ?? settings?.normalize_audio ?? true} onChange={(v) => change({ normalize_audio: v }, 0)} />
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

      {exporting && <ExportDialog project={project} clipIds={[cid]} defaultResolution={format} onClose={() => setExporting(false)} />}
      {regen && <RegenDialog project={project} settings={settings} onClose={() => setRegen(false)} onGo={regenerate} />}
      {showPreview && (
        <Modal title={`Rendered preview, ${fmtName} (low resolution)`} onClose={() => setShowPreview(null)} footer={<>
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

const LANGS = [['', 'Same as before'], ['en', 'English'], ['auto', 'Auto-detect'], ['es', 'Spanish'], ['fr', 'French'], ['de', 'German'], ['it', 'Italian'], ['pt', 'Portuguese'], ['nl', 'Dutch'], ['ja', 'Japanese'], ['ko', 'Korean'], ['zh', 'Chinese'], ['hi', 'Hindi'], ['ru', 'Russian'], ['ar', 'Arabic'], ['tr', 'Turkish'], ['pl', 'Polish']]

function RegenDialog({ project, settings, onClose, onGo }) {
  const { health } = useApp()
  const [model, setModel] = useState(settings?.whisper_model || 'base')
  const [language, setLanguage] = useState('')
  return (
    <Modal title="Regenerate captions" onClose={onClose} footer={<>
      <button className="btn" onClick={onClose}>Cancel</button>
      <button className="btn primary" onClick={() => onGo(model, language || null)}><RefreshCw size={15} /> Regenerate</button></>}>
      <div className="stack">
        <p className="small muted" style={{ margin: 0 }}>Transcribes the whole video again and re-syncs every word to the audio. Your clips, trims and styles are kept; manual caption edits are replaced. A bigger model is more accurate but slower (it downloads once if needed).</p>
        <div className="field"><label>Speech model</label>
          <select className="select" value={model} onChange={(e) => setModel(e.target.value)}>
            {Object.entries(health?.model_info || { tiny: {}, base: {}, small: {} }).map(([k, v]) => <option key={k} value={k}>{k}{v.size_mb ? ` · ${v.size_mb} MB` : ''}{v.description ? ` · ${v.description}` : ''}</option>)}
          </select></div>
        <div className="field"><label>Spoken language</label>
          <select className="select" value={language} onChange={(e) => setLanguage(e.target.value)}>
            {LANGS.map(([v, l]) => <option key={v} value={v}>{l}{v === '' && project.language ? ` (${project.language})` : ''}</option>)}
          </select></div>
      </div>
    </Modal>
  )
}
