// Thin client for the local ClipGenius API.

async function request(method, url, body) {
  const opts = { method, headers: {} }
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json'
    opts.body = JSON.stringify(body)
  }
  let res
  try {
    res = await fetch(url, opts)
  } catch {
    throw new Error('Cannot reach the ClipGenius server. Is it still running?')
  }
  const text = await res.text()
  let data = null
  try { data = text ? JSON.parse(text) : null } catch { data = text }
  if (!res.ok) {
    const detail = data && data.detail
    throw new Error(typeof detail === 'string' ? detail : `Request failed (${res.status})`)
  }
  return data
}

export const api = {
  get: (u) => request('GET', u),
  post: (u, b) => request('POST', u, b ?? {}),
  put: (u, b) => request('PUT', u, b),
  patch: (u, b) => request('PATCH', u, b),
  del: (u) => request('DELETE', u),
}

// Upload a file by streaming its bytes as the request body (no multipart buffering on the server).
export function uploadFile(url, file, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', url)
    xhr.setRequestHeader('Content-Type', 'application/octet-stream')
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress?.(e.loaded / e.total)
    xhr.onload = () => {
      let data = null
      try { data = JSON.parse(xhr.responseText) } catch { /* ignore */ }
      if (xhr.status >= 200 && xhr.status < 300) resolve(data)
      else reject(new Error((data && data.detail) || `Upload failed (${xhr.status})`))
    }
    xhr.onerror = () => reject(new Error('Upload failed: the server could not be reached.'))
    xhr.send(file)
  })
}

export const fmtTime = (s) => {
  if (s == null || isNaN(s)) return '–'
  s = Math.max(0, s)
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  const ss = sec.toFixed(1).padStart(4, '0')
  return h ? `${h}:${String(m).padStart(2, '0')}:${ss}` : `${m}:${ss}`
}

export const fmtDur = (s) => {
  if (s == null) return '–'
  s = Math.round(s)
  const m = Math.floor(s / 60)
  return m ? `${m}m ${String(s % 60).padStart(2, '0')}s` : `${s}s`
}

export const fmtBytes = (b) => {
  if (!b) return '–'
  const u = ['B', 'KB', 'MB', 'GB', 'TB']
  let i = 0
  while (b >= 1024 && i < u.length - 1) { b /= 1024; i++ }
  return `${b.toFixed(i > 1 ? 1 : 0)} ${u[i]}`
}

export const fmtDate = (t) => (t ? new Date(t * 1000).toLocaleString(undefined, {
  month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
}) : '–')

// Camera centre (0..1) at time t from face-tracking keyframes [[t, cx], ...]
export function cameraAt(keys, t) {
  if (!keys || !keys.length) return 0.5
  if (t <= keys[0][0]) return keys[0][1]
  for (let i = 0; i < keys.length - 1; i++) {
    const [t0, x0] = keys[i]
    const [t1, x1] = keys[i + 1]
    if (t >= t0 && t <= t1) return x0 + (x1 - x0) * ((t - t0) / Math.max(1e-6, t1 - t0))
  }
  return keys[keys.length - 1][1]
}

// Horizontal crop centre for a clip at time t (relative to clip start)
export function cropCentre(clip, t) {
  if (clip.crop_mode === 'face' && clip.camera) return cameraAt(clip.camera, t)
  if (clip.crop_mode === 'manual') return null
  return 0.5
}

// CSS object-position % that shows a 9:16 window centred at cx in a WxH source
export function objectPositionFor(clip, source, t) {
  const W = source.width, H = source.height
  const cw = Math.min(W, H * 9 / 16)
  const span = W - cw
  if (span <= 0) return '50% 50%'
  if (clip.crop_mode === 'manual') return `${(clip.manual_x ?? 0.5) * 100}% 50%`
  const cx = cropCentre(clip, t)
  const left = Math.min(span, Math.max(0, cx * W - cw / 2))
  return `${(left / span) * 100}% 50%`
}
