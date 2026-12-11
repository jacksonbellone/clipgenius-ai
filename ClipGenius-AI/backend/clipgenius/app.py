"""HTTP API and static file server for ClipGenius AI.

Binds to 127.0.0.1 only and rejects requests whose Host header isn't local,
so other websites open in your browser can't drive it.
"""
from __future__ import annotations

import io
import logging
import os
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import captions, config, pipeline, render, store, transcribe
from .jobs import JobContext, JobQueue

log = logging.getLogger("clipgenius")
config.ensure_dirs()
jobs = JobQueue()
app = FastAPI(title=config.APP_NAME, version=config.VERSION)

VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mts", ".m2ts", ".ts", ".flv", ".wmv", ".3gp", ".mpg", ".mpeg"}
AUDIO_EXTS = {".mp3", ".m4a", ".aac", ".wav", ".aiff", ".aif", ".flac", ".ogg", ".opus"}
ALLOWED_HOSTS = {"127.0.0.1", "localhost", "testserver", "[::1]"}
FRONTEND_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


@app.middleware("http")
async def local_only(request: Request, call_next):
    host = (request.headers.get("host") or "").rsplit(":", 1)[0]
    if host not in ALLOWED_HOSTS:
        return JSONResponse({"detail": "ClipGenius only accepts local requests."}, status_code=403)
    return await call_next(request)


def _recover_interrupted():
    """Projects left 'processing' by a crash or quit can be retried."""
    for p in store.list_projects():
        if p.get("status") in ("processing", "queued"):
            store.update_project(p["id"], status="error",
                                 error="Processing was interrupted (the app was closed). Click Retry to start again.")


_recover_interrupted()


def _err(status: int, msg: str):
    raise HTTPException(status_code=status, detail=msg)


def _project_or_404(pid: str) -> dict:
    try:
        p = store.get_project(pid)
    except ValueError:
        p = None
    if not p:
        _err(404, "Project not found")
    return p


def _clip_or_404(project: dict, cid: str) -> dict:
    c = store.find_clip(project, cid)
    if not c:
        _err(404, "Clip not found")
    return c


# ---------------------------------------------------------------- system

@app.get("/api/health")
def health():
    settings = config.load_settings()
    model = config.resolve_model_name(settings["whisper_model"], settings["language"])
    return {
        "app": config.APP_NAME, "version": config.VERSION,
        "data_dir": str(config.HOME),
        "ffmpeg": config.find_binary("ffmpeg"),
        "ffprobe": config.find_binary("ffprobe"),
        "whisper": transcribe.whisper_bin(),
        "model": model,
        "model_installed": config.model_path(model).exists(),
        "models": transcribe.model_status(),
        "model_info": {k: {"size_mb": v[0], "description": v[1]} for k, v in config.WHISPER_MODELS.items()},
        "platform": sys.platform,
    }


@app.get("/api/settings")
def get_settings():
    return config.load_settings()


@app.put("/api/settings")
async def put_settings(request: Request):
    try:
        return config.save_settings(await request.json())
    except (ValueError, TypeError) as e:
        _err(400, str(e))


def _osascript(script: str) -> str | None:
    if sys.platform != "darwin":
        _err(501, "Native file dialogs are only available on macOS. Type the path instead.")
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        return None  # user cancelled
    return r.stdout.strip() or None


@app.post("/api/system/choose-folder")
def choose_folder():
    path = _osascript('POSIX path of (choose folder with prompt "Choose where ClipGenius saves exported videos")')
    return {"path": path.rstrip("/") if path else None}


@app.post("/api/system/choose-files")
def choose_files():
    script = ('set fs to choose file with prompt "Choose video(s) to import" of type {"public.movie"} '
              'with multiple selections allowed\nset out to ""\nrepeat with f in fs\n'
              'set out to out & POSIX path of f & linefeed\nend repeat\nreturn out')
    out = _osascript(script)
    return {"paths": [p for p in (out or "").splitlines() if p.strip()]}


def _existing_file(path: str) -> Path:
    p = Path(path)
    if not p.is_absolute() or not p.exists():
        _err(404, "File not found")
    return p


@app.post("/api/system/reveal")
async def reveal(request: Request):
    p = _existing_file((await request.json()).get("path", ""))
    if sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(p)])
    return {"ok": True}


@app.post("/api/system/open")
async def open_file(request: Request):
    p = _existing_file((await request.json()).get("path", ""))
    if sys.platform == "darwin":
        subprocess.Popen(["open", str(p)])
    return {"ok": True}


@app.post("/api/models/{name}/download")
def download_model(name: str):
    base = name.removesuffix(".en")
    if base not in config.WHISPER_MODELS:
        _err(400, "Unknown model")
    job = jobs.submit("model", f"Download speech model '{name}'",
                      lambda ctx: {"path": transcribe.download_model(ctx, name)})
    return job


@app.get("/api/templates")
def templates():
    return captions.template_list()


@app.get("/api/fonts")
def fonts():
    return captions.font_list()


@app.get("/api/templates/{tid}/preview.png")
def template_preview(tid: str, style: str | None = None, text: str | None = None):
    if tid not in captions.TEMPLATES:
        _err(404, "Unknown template")
    try:
        st = captions.validate_style(json.loads(style)) if style else None
    except (ValueError, json.JSONDecodeError) as e:
        _err(400, str(e))
    st = {k: v for k, v in (st or {}).items() if k != "y"}
    img = captions.render_sample(tid, 720, 1280, st, (text or "Go viral")[:60])
    box = img.getbbox()
    if box:  # crop to the text, with a margin, so the thumbnail shows the whole caption
        pad = 14
        img = img.crop((max(0, box[0] - pad), max(0, box[1] - pad),
                        min(img.width, box[2] + pad), min(img.height, box[3] + pad)))
    bg = captions.Image.new("RGBA", img.size, (24, 24, 32, 255))
    bg.alpha_composite(img)
    buf = io.BytesIO()
    bg.convert("RGB").save(buf, "PNG")
    return Response(buf.getvalue(), media_type="image/png",
                    headers={"Cache-Control": "no-cache" if style or text else "max-age=3600"})


# ---------------------------------------------------------------- jobs

@app.get("/api/jobs")
def list_jobs():
    return jobs.list()


@app.get("/api/jobs/{jid}")
def get_job(jid: str):
    j = jobs.get(jid)
    if not j:
        _err(404, "Job not found")
    return j


@app.post("/api/jobs/{jid}/cancel")
def cancel_job(jid: str):
    return {"cancelled": jobs.cancel(jid)}


# ---------------------------------------------------------------- projects

def _queue_analysis(project: dict) -> dict:
    pid = project["id"]
    store.update_project(pid, status="queued", stage="Waiting in queue", error=None)

    def done(job):
        if job["status"] == "cancelled":
            p = store.get_project(pid)
            if p and p.get("status") in ("queued", "processing"):
                store.update_project(pid, status="cancelled", stage="Cancelled")

    job = jobs.submit("analyze", f"Analyze “{project['name']}”", lambda ctx: pipeline.analyze(ctx, pid),
                      on_finish=done, project_id=pid)
    store.update_project(pid, job_id=job["id"])
    return job


def _name_from(filename: str) -> str:
    return Path(filename).stem[:80] or "Untitled video"


@app.get("/api/projects")
def list_projects():
    out = []
    for p in store.list_projects():
        out.append({k: p.get(k) for k in ("id", "name", "created", "updated", "status", "stage", "error",
                                          "job_id", "source")} | {"clip_count": len(p.get("clips", [])),
                                                                  "thumb": (p.get("clips") or [{}])[0].get("thumb")})
    return out


MIN_FREE = 500 * 1024 * 1024


def _check_space(folder: Path, need: int = 0, what: str = "this"):
    try:
        free = shutil.disk_usage(folder).free
    except OSError:
        return
    if free < need + MIN_FREE:
        _err(507, f"Not enough disk space for {what}: {free // (1024 * 1024)} MB free. Free up space and try again.")


@app.post("/api/projects/upload")
async def upload(request: Request, filename: str, analyze: bool = True):
    """Stream the request body straight to disk (no buffering of the whole file)."""
    ext = Path(filename).suffix.lower()
    if ext not in VIDEO_EXTS:
        _err(400, f"Unsupported file type '{ext}'. Supported: {', '.join(sorted(VIDEO_EXTS))}")
    try:
        expected = int(request.headers.get("content-length") or 0)
    except ValueError:
        expected = 0
    _check_space(config.PROJECTS_DIR, expected, "this upload")
    project = store.create_project(_name_from(filename), {"path": None, "original_name": filename,
                                                          "imported_by": "upload"})
    dst = store.project_dir(project["id"]) / f"source{ext}"
    tmp = dst.with_suffix(".uploading")
    size = 0
    try:
        with open(tmp, "wb") as f:
            async for chunk in request.stream():
                f.write(chunk)
                size += len(chunk)
    except OSError as e:
        tmp.unlink(missing_ok=True)
        store.delete_project(project["id"])
        _err(507 if getattr(e, "errno", 0) == 28 else 500, f"Could not save the upload: {e.strerror or e}")
    except Exception:
        tmp.unlink(missing_ok=True)
        store.delete_project(project["id"])
        raise
    if size == 0:
        tmp.unlink(missing_ok=True)
        store.delete_project(project["id"])
        _err(400, "The uploaded file was empty.")
    os.replace(tmp, dst)
    project = store.update_project(project["id"], source={"path": str(dst), "original_name": filename,
                                                          "imported_by": "upload", "size": size})
    job = _queue_analysis(project) if analyze else None
    return {"project": store.get_project(project["id"]), "job": job}


@app.post("/api/projects/import")
async def import_paths(request: Request):
    """Use video files in place (no copy). The originals are only ever read."""
    body = await request.json()
    paths = body.get("paths") or ([body["path"]] if body.get("path") else [])
    if not paths:
        _err(400, "No file paths given")
    created = []
    for raw in paths:
        p = Path(str(raw)).expanduser()
        if not p.is_absolute() or not p.is_file():
            _err(400, f"File not found: {raw}")
        if p.suffix.lower() not in VIDEO_EXTS:
            _err(400, f"Unsupported file type: {p.name}")
        project = store.create_project(_name_from(p.name), {"path": str(p), "original_name": p.name,
                                                            "imported_by": "path", "size": p.stat().st_size})
        job = _queue_analysis(project) if body.get("analyze", True) else None
        created.append({"project": store.get_project(project["id"]), "job": job})
    return created


@app.get("/api/projects/{pid}")
def get_project(pid: str):
    return _project_or_404(pid)


@app.patch("/api/projects/{pid}")
async def patch_project(pid: str, request: Request):
    _project_or_404(pid)
    body = await request.json()
    name = str(body.get("name", "")).strip()
    if not name:
        _err(400, "Name cannot be empty")
    return store.update_project(pid, name=name[:120])


@app.delete("/api/projects/{pid}")
def delete_project(pid: str):
    _project_or_404(pid)
    for j in jobs.active_for(project_id=pid):
        jobs.cancel(j["id"])
    store.delete_project(pid)
    return {"ok": True}


@app.post("/api/projects/{pid}/analyze")
def reanalyze(pid: str):
    p = _project_or_404(pid)
    if jobs.active_for(project_id=pid, kind="analyze"):
        _err(409, "This video is already being processed")
    return _queue_analysis(p)


@app.post("/api/projects/{pid}/regenerate")
async def regenerate(pid: str, request: Request):
    p = _project_or_404(pid)
    if not store.transcript_path(pid).exists():
        _err(409, "Analyze the video first")
    body = await request.json()
    settings = config.load_settings()
    try:
        gen = {"num_clips": int(body.get("num_clips", settings["num_clips"])),
               "min_len": float(body.get("min_len", settings["min_clip_seconds"])),
               "max_len": float(body.get("max_len", settings["max_clip_seconds"]))}
    except (TypeError, ValueError):
        _err(400, "Invalid numbers")
    if not (1 <= gen["num_clips"] <= 30 and 5 <= gen["min_len"] <= gen["max_len"] <= 180):
        _err(400, "Use 1-30 clips and lengths between 5 and 180 seconds (min ≤ max)")
    return jobs.submit("regenerate", f"Find clips in “{p['name']}”",
                       lambda ctx: pipeline.regenerate(ctx, pid, gen), project_id=pid)


@app.get("/api/projects/{pid}/transcript")
def get_transcript(pid: str):
    _project_or_404(pid)
    return store.load_transcript(pid)


@app.patch("/api/projects/{pid}/transcript")
async def edit_transcript(pid: str, request: Request):
    """Correct caption words.

    Body {"edits": {"<word index>": "new text"}} fixes single words.
    Body {"phrase": {"indices": [i, j, ...], "text": "new phrase"}} rewrites a whole caption
    phrase: new words are spread over the original timing (extra words share the last slot,
    missing ones are removed).
    """
    _project_or_404(pid)
    body = await request.json()
    edits = body.get("edits", {})
    tr = store.load_transcript(pid)
    words = tr.get("words", [])
    phrase = body.get("phrase")
    if phrase:
        idx = sorted(int(i) for i in phrase.get("indices", []))
        if not idx or idx != list(range(idx[0], idx[-1] + 1)) or idx[0] < 0 or idx[-1] >= len(words):
            _err(400, "Phrase indices must be a consecutive range of existing words")
        if any(words[i].get("event") for i in idx):
            _err(400, "Phrase contains a sound event")
        toks = str(phrase.get("text", "")).split()
        if not toks:
            _err(400, "A caption phrase cannot be empty")
        s0, e0 = words[idx[0]]["s"], words[idx[-1]]["e"]
        n = len(toks)
        new = []
        if n <= len(idx):  # reuse original timings word by word
            for k, t in enumerate(toks):
                w = dict(words[idx[k]])
                w["w"] = t[:60]
                if k == n - 1:
                    w["e"] = e0
                new.append(w)
        else:  # more words than before: share the phrase duration proportionally to length
            total = sum(len(t) for t in toks)
            t = s0
            for tok in toks:
                d = (e0 - s0) * len(tok) / total
                new.append({"w": tok[:60], "s": round(t, 3), "e": round(t + d, 3)})
                t += d
        words[idx[0]: idx[-1] + 1] = new
        tr["words"] = words
        store.save_transcript(pid, tr)
        return {"ok": True, "words": len(new)}
    for k, v in edits.items():
        i = int(k)
        if not 0 <= i < len(words):
            _err(400, f"Word index {i} out of range")
        text = str(v).strip()
        if not text:
            _err(400, "Words cannot be empty")
        words[i]["w"] = text[:60]
    store.save_transcript(pid, tr)
    return {"ok": True, "edited": len(edits)}


@app.post("/api/projects/{pid}/captions/regenerate")
async def regenerate_captions(pid: str, request: Request):
    """Re-transcribe the video (optionally with another model/language). Clip ranges are kept;
    manual word edits are replaced by the new transcript."""
    p = _project_or_404(pid)
    try:
        body = await request.json()
    except Exception:
        body = {}
    model = body.get("model") or None
    language = body.get("language") or None
    if model and model not in config.WHISPER_MODELS:
        _err(400, "Unknown speech model")
    if language and not re.fullmatch(r"auto|[a-z]{2,3}", language):
        _err(400, "Invalid language code")
    active = [j for j in jobs.active_for(project_id=pid) if j["kind"] in ("analyze", "captions", "regenerate")]
    if active:
        _err(409, "This project is busy. Wait for the current task to finish.")
    if not p["source"].get("has_audio", True):
        _err(400, "This video has no audio track.")
    return jobs.submit("captions", "Regenerate captions", lambda ctx: pipeline.retranscribe(ctx, pid, model, language),
                       project_id=pid)


@app.get("/api/projects/{pid}/clips/{cid}/caption-pages")
def caption_pages(pid: str, cid: str):
    """Phrase grouping + keyword marks on the clip's timeline, exactly as the export will show them."""
    p = _project_or_404(pid)
    clip = _clip_or_404(p, cid)
    words = [{**w, "i": i} for i, w in enumerate(store.load_transcript(pid).get("words", []))
             if not w.get("event") and w["e"] > clip["start"] and w["s"] < clip["end"]]
    pages = captions.caption_pages(words, clip.get("caption_template") or "bold_pop", clip.get("caption_style"))
    return [[{"w": w["w"], "s": w["s"], "e": w["e"], "key": w.get("key", False), "i": w["i"]} for w in pg]
            for pg in pages]


@app.get("/api/projects/{pid}/analysis")
def get_analysis(pid: str):
    _project_or_404(pid)
    return store.load_analysis(pid)


@app.get("/api/projects/{pid}/media")
def project_media(pid: str):
    p = _project_or_404(pid)
    path = p.get("proxy") if p.get("proxy") and Path(p["proxy"]).exists() else p["source"].get("path")
    if not path or not Path(path).exists():
        _err(404, "Video file not found")
    return FileResponse(path, media_type="video/mp4" if path.endswith((".mp4", ".m4v")) else None)


@app.get("/api/projects/{pid}/thumbs/{name}")
def project_thumb(pid: str, name: str):
    _project_or_404(pid)
    if not re.fullmatch(r"[\w\-.]+\.jpg", name):
        _err(400, "Bad name")
    path = store.project_dir(pid) / "thumbs" / name
    if not path.exists():
        _err(404, "Thumbnail not found")
    return FileResponse(path, headers={"Cache-Control": "max-age=86400"})


# ---------------------------------------------------------------- clips

CLIP_FIELDS = {"title", "start", "end", "captions", "caption_template", "caption_position", "remove_silence",
               "crop_mode", "manual_x", "music", "caption_style", "cut_style", "normalize_audio"}


@app.post("/api/projects/{pid}/clips")
async def add_clip(pid: str, request: Request):
    p = _project_or_404(pid)
    body = await request.json()
    settings = config.load_settings()
    try:
        start, end = float(body["start"]), float(body["end"])
    except (KeyError, TypeError, ValueError):
        _err(400, "start and end are required")
    dur = p["source"].get("duration", 0)
    if not (0 <= start < end <= dur + 0.01) or end - start < 1:
        _err(400, "Clip must be at least 1 second long and inside the video")
    words = store.load_transcript(pid).get("words", [])
    text = " ".join(w["w"] for w in words if start <= w["s"] < end and not w.get("event"))
    from . import highlights
    tracking = settings["face_tracking"] and p["source"]["width"] / p["source"]["height"] > 9 / 16 + 0.01
    clip = pipeline.new_clip({"start": start, "end": end, "text": text,
                              "title": body.get("title") or (highlights.make_title(text) if text else "Custom clip")},
                             settings, tracking)
    clip["method"] = "manual"
    p["clips"].append(clip)
    store.save_project(p)
    job = jobs.submit("track", "Track faces", lambda ctx: pipeline.retrack(ctx, pid, clip["id"]),
                      project_id=pid, clip_id=clip["id"])
    return {"clip": clip, "job": job}


@app.patch("/api/projects/{pid}/clips/{cid}")
async def patch_clip(pid: str, cid: str, request: Request):
    p = _project_or_404(pid)
    clip = _clip_or_404(p, cid)
    body = await request.json()
    old_range = (clip["start"], clip["end"])
    for k, v in body.items():
        if k not in CLIP_FIELDS:
            continue
        if k in ("start", "end", "manual_x"):
            v = float(v)
        if k == "crop_mode" and v not in ("face", "center", "manual", "fit"):
            _err(400, "Invalid crop mode")
        if k == "caption_template" and v not in captions.TEMPLATES:
            _err(400, "Unknown caption template")
        if k == "caption_position" and v not in ("upper", "middle", "lower"):
            _err(400, "Invalid caption position")
        if k == "caption_style":
            try:
                v = captions.validate_style(v)
            except ValueError as e:
                _err(400, str(e))
        if k == "cut_style" and v not in ("jump", "zoom"):
            _err(400, "Invalid cut style")
        if k == "normalize_audio" and v is not None and not isinstance(v, bool):
            _err(400, "normalize_audio must be true, false or null")
        if k == "title":
            v = str(v).strip()[:120] or "Clip"
        if k == "music" and v:
            if not Path(v.get("path", "")).is_file():
                _err(400, "Music file not found")
            v = {"path": v["path"], "name": v.get("name") or Path(v["path"]).name,
                 "volume": max(0.0, min(1.0, float(v.get("volume", 0.15)))), "duck": bool(v.get("duck", True))}
        clip[k] = v
    dur = p["source"].get("duration", 0)
    clip["start"] = max(0.0, round(clip["start"], 3))
    clip["end"] = min(dur, round(clip["end"], 3))
    if clip["end"] - clip["start"] < 1:
        _err(400, "Clip must be at least 1 second long")
    if clip["end"] - clip["start"] > 600:
        _err(400, "Clips are limited to 10 minutes")
    words = store.load_transcript(pid).get("words", [])
    if (clip["start"], clip["end"]) != old_range and body.get("snap", True):
        # never start or end a clip in the middle of a word
        from . import highlights
        clip["start"], clip["end"] = highlights.snap_to_words(words, clip["start"], clip["end"], dur)
    clip["text"] = " ".join(w["w"] for w in words if clip["start"] <= w["s"] < clip["end"] and not w.get("event"))
    store.save_project(p)
    job = None
    range_changed = (clip["start"], clip["end"]) != old_range
    can_track = p["source"]["width"] / p["source"]["height"] > 9 / 16 + 0.01
    if range_changed and can_track:
        job = jobs.submit("track", "Track faces", lambda ctx: pipeline.retrack(ctx, pid, cid),
                          project_id=pid, clip_id=cid)
    elif "crop_mode" in body or "manual_x" in body:
        pipeline.make_thumb(p, clip)
        store.save_project(p)
    return {"clip": clip, "job": job}


@app.post("/api/projects/{pid}/clips/{cid}/duplicate")
def duplicate_clip(pid: str, cid: str):
    p = _project_or_404(pid)
    clip = dict(_clip_or_404(p, cid))
    clip["id"] = store.new_id()
    clip["title"] = f"{clip['title']} (copy)"
    p["clips"].append(clip)
    store.save_project(p)
    return clip


@app.delete("/api/projects/{pid}/clips/{cid}")
def delete_clip(pid: str, cid: str):
    p = _project_or_404(pid)
    _clip_or_404(p, cid)
    p["clips"] = [c for c in p["clips"] if c["id"] != cid]
    store.save_project(p)
    return {"ok": True}


def _preview_path(pid: str, cid: str) -> Path:
    return store.project_dir(pid) / "previews" / f"{cid}.mp4"


@app.post("/api/projects/{pid}/clips/{cid}/preview")
async def preview_clip(pid: str, cid: str, request: Request):
    p = _project_or_404(pid)
    _clip_or_404(p, cid)
    out = _preview_path(pid, cid)
    try:
        body = await request.json()
    except Exception:
        body = {}
    resolution = (body or {}).get("resolution")
    if resolution and resolution not in config.RESOLUTIONS:
        _err(400, "Unsupported resolution")

    def run(ctx: JobContext):
        proj = store.get_project(pid)
        clip = store.find_clip(proj, cid)
        if not clip:
            from .jobs import JobError
            raise JobError("Clip not found")
        settings = config.load_settings()
        res = config.PREVIEW_RES[resolution or settings["export_resolution"]]
        return render.render_clip(ctx, proj, clip, settings, out, res, "draft")

    return jobs.submit("preview", "Render preview", run, project_id=pid, clip_id=cid)


@app.get("/api/projects/{pid}/clips/{cid}/preview.mp4")
def get_preview(pid: str, cid: str):
    _project_or_404(pid)
    out = _preview_path(pid, cid)
    if not out.exists():
        _err(404, "No preview rendered yet")
    return FileResponse(out, media_type="video/mp4", headers={"Cache-Control": "no-store"})


# ---------------------------------------------------------------- export

@app.post("/api/export")
async def export(request: Request):
    body = await request.json()
    settings = config.load_settings()
    pid = body.get("project_id")
    p = _project_or_404(pid)
    ids = body.get("clip_ids") or [c["id"] for c in p["clips"]]
    resolution = body.get("resolution") or settings["export_resolution"]
    quality = body.get("quality") or settings["export_quality"]
    export_dir = body.get("export_dir") or settings["export_dir"]
    if resolution not in config.RESOLUTIONS:
        _err(400, "Unsupported resolution")
    if quality not in ("draft", "standard", "high"):
        _err(400, "Unsupported quality")
    if not Path(export_dir).expanduser().is_absolute():
        _err(400, "Export folder must be an absolute path")
    for cid in ids:
        _clip_or_404(p, cid)
    folder = Path(export_dir).expanduser()
    probe_dir = folder if folder.exists() else next((q for q in folder.parents if q.exists()), Path.home())
    _check_space(probe_dir, 0, "exporting")
    out = []
    for cid in ids:
        def run(ctx: JobContext, cid=cid):
            proj = store.get_project(pid)
            clip = store.find_clip(proj, cid)
            if not clip:
                from .jobs import JobError
                raise JobError("This clip was deleted before it could be exported.")
            return render.export_clip(ctx, proj, clip, config.load_settings(), resolution, quality, export_dir)
        title = _clip_or_404(p, cid).get("title", "clip")
        out.append(jobs.submit("export", f"Export “{title[:40]}” ({resolution})", run, project_id=pid, clip_id=cid))
    return out


@app.get("/api/history")
def history():
    hist = store.load_history()
    for h in hist:
        h["exists"] = Path(h["path"]).exists()
    return hist


@app.get("/api/history/{hid}/download")
def download_export(hid: str):
    """Download an exported MP4 through the browser (in addition to the export folder)."""
    entry = next((h for h in store.load_history() if h.get("id") == hid), None)
    if not entry:
        _err(404, "Export not found")
    path = Path(entry["path"])
    if not path.is_file():
        _err(404, "The exported file was moved or deleted.")
    return FileResponse(path, media_type="video/mp4", filename=path.name)


@app.delete("/api/history")
def clear_history():
    store.clear_history()
    return {"ok": True}


# ---------------------------------------------------------------- music

@app.get("/api/music")
def list_music():
    out = []
    for f in sorted(config.MUSIC_DIR.glob("*")):
        if f.suffix.lower() in AUDIO_EXTS:
            out.append({"name": f.name, "path": str(f), "size": f.stat().st_size})
    return out


@app.post("/api/music/upload")
async def upload_music(request: Request, filename: str):
    name = Path(filename).name
    if Path(name).suffix.lower() not in AUDIO_EXTS:
        _err(400, "Unsupported audio type")
    name = re.sub(r"[^\w\-. ]+", "_", name)
    dst = render.unique_path(config.MUSIC_DIR, Path(name).stem, Path(name).suffix.lower())
    with open(dst, "wb") as f:
        async for chunk in request.stream():
            f.write(chunk)
    return {"name": dst.name, "path": str(dst), "size": dst.stat().st_size}


@app.get("/api/music/file/{name}")
def music_file(name: str):
    p = config.MUSIC_DIR / Path(name).name
    if not p.exists():
        _err(404, "Not found")
    return FileResponse(p)


@app.delete("/api/music/{name}")
def delete_music(name: str):
    p = config.MUSIC_DIR / Path(name).name
    p.unlink(missing_ok=True)
    return {"ok": True}


# ---------------------------------------------------------------- frontend

if FRONTEND_DIST.exists():
    app.mount("/assets", StaticFiles(directory=FRONTEND_DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        if path.startswith("api/"):
            _err(404, "Not found")
        f = FRONTEND_DIST / path
        if path and f.is_file() and FRONTEND_DIST in f.resolve().parents:
            return FileResponse(f)
        # index.html must never be cached, or the browser keeps loading an old interface after an update
        return FileResponse(FRONTEND_DIST / "index.html", headers={"Cache-Control": "no-cache"})
else:
    @app.get("/")
    def no_frontend():
        return JSONResponse({"detail": "Frontend not built. Run ./setup.sh (or `npm run build` in frontend/)."})
