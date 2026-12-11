import { useState } from 'react'
import { FolderOpen, CheckCircle2, XCircle, Download, Loader2, Save } from 'lucide-react'
import { api } from '../api.js'
import { useApp } from '../App.jsx'
import { Seg, Toggle } from '../components/ui.jsx'

export default function SettingsPage() {
  const { settings, setSettings, health, refreshHealth, toast, jobs, onJobDone } = useApp()
  const [draft, setDraft] = useState(null)
  const s = draft || settings
  if (!s || !health) return <div className="page"><Loader2 className="spin" /></div>

  const set = (patch) => setDraft({ ...s, ...patch })
  const save = async (patch) => {
    try {
      const next = await api.put('/api/settings', patch || draft)
      setSettings(next); setDraft(null); refreshHealth()
      toast('Settings saved', 'good', 2000)
    } catch (e) { toast(e.message, 'bad') }
  }
  const choose = async () => {
    try { const r = await api.post('/api/system/choose-folder'); if (r.path) save({ export_dir: r.path }) } catch (e) { toast(e.message, 'bad') }
  }
  const download = async (name) => {
    try {
      await api.post(`/api/models/${name}/download`)
      const off = onJobDone((j) => { if (j.kind === 'model') { refreshHealth(); off() } })
    } catch (e) { toast(e.message, 'bad') }
  }
  const modelJob = jobs.find((j) => j.kind === 'model' && ['queued', 'running'].includes(j.status))
  const want = s.language === 'en' ? `${s.whisper_model}.en` : s.whisper_model

  const Dep = ({ ok, name, detail, fix }) => (
    <div className="dep">
      {ok ? <CheckCircle2 size={18} color="#22c55e" /> : <XCircle size={18} color="#ef4444" />}
      <div style={{ flex: 1 }}><div style={{ fontWeight: 600 }}>{name}</div><div className="small faint mono">{ok ? detail : fix}</div></div>
    </div>
  )

  return (
    <div className="page" style={{ maxWidth: 980 }}>
      <div className="page-head">
        <div><h1>Settings</h1><p>Everything runs locally. Nothing is uploaded anywhere.</p></div>
        {draft && <button className="btn primary" onClick={() => save()}><Save size={16} /> Save changes</button>}
      </div>

      <div className="stack" style={{ gap: 16 }}>
        <div className="card">
          <h3 style={{ marginBottom: 12 }}>Export</h3>
          <div className="field">
            <label>Export folder</label>
            <div className="row">
              <input className="input mono" value={s.export_dir} onChange={(e) => set({ export_dir: e.target.value })} />
              <button className="btn" onClick={choose}><FolderOpen size={16} /> Choose…</button>
            </div>
          </div>
          <div className="grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', marginTop: 14 }}>
            <div className="field"><label>Default format</label>
              <Seg value={s.export_resolution} onChange={(v) => set({ export_resolution: v })} options={[['1080x1920', '9:16'], ['1080x1080', '1:1'], ['1920x1080', '16:9']]} /></div>
            <div className="field"><label>Default quality</label>
              <Seg value={s.export_quality} onChange={(v) => set({ export_quality: v })} options={[['draft', 'Draft'], ['standard', 'Standard'], ['high', 'High']]} /></div>
            <div className="field"><label>Video encoder</label>
              <Seg value={s.encoder} onChange={(v) => set({ encoder: v })} options={[['auto', 'Auto'], ['videotoolbox', 'Apple hardware'], ['x264', 'Software (x264)']]} />
              <span className="hint">Auto uses the Mac's hardware encoder (fast, cool, battery-friendly) and falls back to x264.</span></div>
          </div>
        </div>

        <div className="card">
          <h3 style={{ marginBottom: 12 }}>Clip detection</h3>
          <div className="grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))' }}>
            <div className="field"><label>Clips per video</label><input className="input" type="number" min="1" max="30" value={s.num_clips} onChange={(e) => set({ num_clips: e.target.value })} /></div>
            <div className="field"><label>Min length (s)</label><input className="input" type="number" min="5" max="180" value={s.min_clip_seconds} onChange={(e) => set({ min_clip_seconds: e.target.value })} /></div>
            <div className="field"><label>Max length (s)</label><input className="input" type="number" min="5" max="180" value={s.max_clip_seconds} onChange={(e) => set({ max_clip_seconds: e.target.value })} /></div>
          </div>
          <div className="grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', marginTop: 14 }}>
            <div className="field"><label>Silence threshold: {s.silence_threshold_db} dB</label>
              <input type="range" min="-60" max="-20" step="1" value={s.silence_threshold_db} onChange={(e) => set({ silence_threshold_db: +e.target.value })} />
              <span className="hint">Quieter than this counts as silence. Raise it for noisy recordings. Applies to newly analyzed videos.</span></div>
            <div className="field"><label>Shortest pause to cut: {s.min_silence_seconds}s</label>
              <input type="range" min="0.3" max="2" step="0.1" value={s.min_silence_seconds} onChange={(e) => set({ min_silence_seconds: +e.target.value })} /></div>
          </div>
          <div className="grid" style={{ gridTemplateColumns: '1fr 1fr', gap: '0 24px', marginTop: 8 }}>
            <Toggle label="Remove silences by default" checked={s.remove_silence} onChange={(v) => set({ remove_silence: v })} />
            <Toggle label="Face tracking by default" checked={s.face_tracking} onChange={(v) => set({ face_tracking: v })} />
            <Toggle label="Even out loudness" hint="Normalises speech to -16 LUFS so every clip sounds equally loud" checked={s.normalize_audio ?? true} onChange={(v) => set({ normalize_audio: v })} />
            <Toggle label="Zoom cuts by default" hint="Subtle punch-in on alternate segments after silence cuts" checked={s.cut_style === 'zoom'} onChange={(v) => set({ cut_style: v ? 'zoom' : 'jump' })} />
          </div>
        </div>

        <div className="card">
          <h3 style={{ marginBottom: 4 }}>Speech recognition (whisper.cpp)</h3>
          <p className="small faint" style={{ margin: '0 0 12px' }}>Runs on your Mac's GPU via Metal. English-only models are used automatically when the language is English.</p>
          <div className="grid" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))' }}>
            <div className="field"><label>Model</label>
              <select className="select" value={s.whisper_model} onChange={(e) => set({ whisper_model: e.target.value })}>
                {Object.entries(health.model_info || {}).map(([k, v]) => <option key={k} value={k}>{k} · {v.size_mb} MB · {v.description}</option>)}
              </select></div>
            <div className="field"><label>Language</label>
              <select className="select" value={s.language} onChange={(e) => set({ language: e.target.value })}>
                {[['en', 'English'], ['auto', 'Auto-detect'], ['es', 'Spanish'], ['fr', 'French'], ['de', 'German'], ['it', 'Italian'], ['pt', 'Portuguese'], ['nl', 'Dutch'], ['ja', 'Japanese'], ['ko', 'Korean'], ['zh', 'Chinese'], ['hi', 'Hindi'], ['ru', 'Russian']].map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select></div>
            <div className="field"><label>CPU threads</label><input className="input" type="number" min="1" max="16" value={s.threads} onChange={(e) => set({ threads: e.target.value })} /></div>
          </div>
          <div className="row" style={{ marginTop: 14 }}>
            {health.models?.[want]?.installed
              ? <span className="badge good"><CheckCircle2 size={12} /> Model “{want}” installed</span>
              : <>
                <span className="badge warn">Model “{want}” not downloaded yet</span>
                <button className="btn sm" disabled={!!modelJob || !!draft} onClick={() => download(want)}>
                  {modelJob ? <><Loader2 size={14} className="spin" /> {Math.round((modelJob.progress || 0) * 100)}%</> : <><Download size={14} /> Download now</>}
                </button>
                {draft && <span className="small faint">Save changes first</span>}
              </>}
          </div>
        </div>

        <div className="card">
          <h3 style={{ marginBottom: 8 }}>System check</h3>
          <Dep ok={!!health.ffmpeg} name="FFmpeg" detail={health.ffmpeg} fix="Not found: run ./setup.sh or `brew install ffmpeg`" />
          <Dep ok={!!health.ffprobe} name="FFprobe" detail={health.ffprobe} fix="Not found: comes with FFmpeg" />
          <Dep ok={!!health.whisper} name="whisper.cpp" detail={health.whisper} fix="Not found: run ./setup.sh or `brew install whisper-cpp`" />
          <div className="divider" />
          <div className="small muted">Data folder (projects, models, settings): <span className="mono">{health.data_dir}</span></div>
          <div className="small faint" style={{ marginTop: 4 }}>ClipGenius AI v{health.version}</div>
        </div>
      </div>
    </div>
  )
}
