"""The one-click analysis pipeline and per-clip helpers."""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from . import alignment, config, faces, highlights, media, segments, store, transcribe
from .jobs import JobContext, JobError

STAGES = ["Reading video", "Extracting audio", "Analyzing audio", "Transcribing speech",
          "Aligning words", "Detecting speakers", "Finding highlights", "Tracking faces", "Creating thumbnails", "Creating preview copy"]


def _set_stage(ctx: JobContext, pid: str, stage: str, frac: float | None = None, msg: str | None = None):
    ctx.progress(frac, stage, msg or stage)
    try:
        store.update_project(pid, stage=stage)
    except KeyError:
        pass


def envelope_path(pid: str) -> Path:
    return store.project_dir(pid) / "envelope.npy"


def new_clip(c: dict, settings: dict, tracking: bool) -> dict:
    return {
        "id": store.new_id(),
        "start": c["start"], "end": c["end"],
        "title": c.get("title", "Clip"),
        "score": c.get("score"),
        "features": c.get("features", {}),
        "reasons": c.get("reasons", []),
        "text": c.get("text", ""),
        "method": c.get("method", "manual"),
        "captions": True,
        "caption_template": settings["caption_template"],
        "caption_position": settings.get("caption_position", "lower"),
        "caption_style": {},
        "cut_style": settings.get("cut_style", "jump"),
        "remove_silence": bool(settings["remove_silence"]),
        "crop_mode": "face" if tracking else "center",
        "manual_x": 0.5,
        "camera": None,
        "faces_found": None,
        "music": None,
        "thumb": None,
        "created": time.time(),
    }


def track_clip(ctx: JobContext | None, project: dict, clip: dict) -> None:
    """Fill in clip['camera'] (face-tracking keyframes) and clip['faces_found']."""
    src = project["source"]
    dur = clip["end"] - clip["start"]
    samples = faces.sample_faces(ctx, src["path"], clip["start"], dur, src["width"], src["height"])
    found = sum(1 for s in samples if s["cx"] is not None)
    clip["faces_found"] = round(found / max(1, len(samples)), 3)
    clip["camera"] = faces.camera_path(samples, dur) if found else None


def make_thumb(project: dict, clip: dict) -> None:
    src = project["source"]
    d = store.project_dir(project["id"]) / "thumbs"
    d.mkdir(exist_ok=True)
    mid = (clip["end"] - clip["start"]) * 0.35
    cw, ch = faces.crop_size(src["width"], src["height"], 9 / 16)
    if clip.get("crop_mode") == "face" and clip.get("camera"):
        cx = faces.x_at([tuple(k) for k in clip["camera"]], mid)
    elif clip.get("crop_mode") == "manual":
        cx = None
    else:
        cx = 0.5
    if cw < src["width"]:
        if cx is None:
            x = int((src["width"] - cw) * float(clip.get("manual_x", 0.5)))
        else:
            x = int(min(src["width"] - cw, max(0, cx * src["width"] - cw / 2)))
        crop = (cw, ch, x, (src["height"] - ch) // 2)
    else:
        crop = None
    name = f"{clip['id']}_{int(time.time())}.jpg"
    if media.thumbnail(src["path"], clip["start"] + mid, d / name, crop):
        old = clip.get("thumb")
        if old and old != name:
            (d / old).unlink(missing_ok=True)
        clip["thumb"] = name


def analyze(ctx: JobContext, pid: str) -> dict:
    project = store.get_project(pid)
    if project is None:
        raise JobError("Project not found")
    settings = config.load_settings()
    pdir = store.project_dir(pid)
    store.update_project(pid, status="processing", error=None, stage=STAGES[0], job_id=ctx.job["id"])
    try:
        return _analyze(ctx, pid, project, settings, pdir)
    except BaseException as e:
        from .jobs import Cancelled
        if isinstance(e, Cancelled):
            store.update_project(pid, status="cancelled", stage="Cancelled", error=None)
        else:
            store.update_project(pid, status="error", error=str(e))
        raise
    finally:
        (pdir / "audio.wav").unlink(missing_ok=True)


def _analyze(ctx, pid, project, settings, pdir) -> dict:
    src_path = project["source"]["path"]
    if not Path(src_path).exists():
        raise JobError(f"The original video is missing: {src_path}")

    # 1. probe
    _set_stage(ctx, pid, "Reading video", 0.01)
    info = media.probe(src_path)
    project["source"].update(info)
    store.update_project(pid, source=project["source"])
    duration = info["duration"]
    ctx.log(f"{info['width']}x{info['height']}, {duration:.1f}s, video={info['video_codec']}, "
            f"audio={info['audio_codec']}")
    needs_proxy = not info["browser_playable"]
    hi = 0.85 if needs_proxy else 1.0  # leave room on the bar for the preview copy
    S = lambda f: f * hi  # noqa: E731

    words: list[dict] = []
    env = np.zeros(0, dtype=np.float32)
    silences: list[list[float]] = []
    language = None
    if info["has_audio"]:
        # 2. audio
        _set_stage(ctx, pid, "Extracting audio", S(0.02))
        wav = pdir / "audio.wav"
        media.extract_audio(ctx, src_path, wav, duration, lambda f: ctx.progress(S(0.02 + 0.08 * f)))
        # 3. loudness + silence
        _set_stage(ctx, pid, "Analyzing audio", S(0.10))
        env = media.loudness_envelope(wav, ctx)
        silences = media.detect_silences(env, float(settings["silence_threshold_db"]),
                                         float(settings["min_silence_seconds"]))
        np.save(envelope_path(pid), env)
        config.atomic_write_json(store.analysis_path(pid), {
            "duration": duration, "silences": silences,
            "silence_threshold_db": settings["silence_threshold_db"],
            "waveform": media.downsample_envelope(env, 4), "waveform_rate": 4,
        })
        ctx.log(f"Found {len(silences)} silent stretches")
        # 4. speech
        _set_stage(ctx, pid, "Transcribing speech", S(0.13))
        tr = transcribe.transcribe(ctx, wav, pdir, silences, settings, progress_range=(S(0.13), S(0.70)))
        _set_stage(ctx, pid, "Aligning words", S(0.70))
        tr = refine_transcript(tr, env, settings)
        words = tr["words"]
        language = tr["language"]
        store.save_transcript(pid, tr)
        ctx.log(f"Transcribed {len(words)} words (language: {language}, model: {tr['model']})")
        # speaker changes (voice fingerprint); stored for highlight selection and the timeline
        _set_stage(ctx, pid, "Detecting speakers", S(0.72))
        feats, voiced = segments.voice_features(wav, ctx)
        speakers = segments.speaker_changes(feats, voiced)
        analysis = store.load_analysis(pid)
        analysis["speakers"] = speakers
        config.atomic_write_json(store.analysis_path(pid), analysis)
        ctx.log(f"Detected {len(speakers)} likely speaker changes")
    else:
        ctx.log("This video has no audio track: captions and speech-based highlights are unavailable.")
        config.atomic_write_json(store.analysis_path(pid), {"duration": duration, "silences": [], "waveform": []})
        store.save_transcript(pid, {"words": [], "language": None})

    # 5. highlights
    _set_stage(ctx, pid, "Finding highlights", S(0.76))
    gen = {"num_clips": int(settings["num_clips"]), "min_len": float(settings["min_clip_seconds"]),
           "max_len": float(settings["max_clip_seconds"])}
    clips = _find(project, words, env, silences, duration, gen, settings, ctx, S)
    store.update_project(pid, generation=gen, language=language)

    # 8. browser preview copy if needed
    proxy = project.get("proxy")
    if needs_proxy:
        _set_stage(ctx, pid, "Creating preview copy", 0.86)
        dst = pdir / "preview.mp4"
        media.make_proxy(ctx, src_path, dst, duration, lambda f: ctx.progress(0.86 + 0.13 * f))
        proxy = str(dst)

    store.update_project(pid, clips=clips, status="ready", stage="Done", proxy=proxy, error=None)
    return {"clips": len(clips), "words": len(words)}


def refine_transcript(tr: dict, env: np.ndarray, settings: dict) -> dict:
    """Snap word timings to real voice onsets (keeps captions in sync)."""
    tr = dict(tr)
    tr["words"] = alignment.align_words(tr.get("words", []), env, float(settings["silence_threshold_db"]),
                                        bias=0.1 if tr.get("dtw") else 0.0)
    tr["aligned"] = True
    return tr


def _find(project, words, env, silences, duration, gen, settings, ctx, S=lambda f: f) -> list[dict]:
    analysis = store.load_analysis(project["id"])
    sentences = highlights.build_sentences(words, max_sentence=min(15.0, gen["max_len"]))
    topics = segments.topic_boundaries(sentences)
    markers = {"speakers": analysis.get("speakers", []), "topics": topics}
    if analysis:
        analysis["topics"] = [{"t": t["t"], "depth": t["depth"]} for t in topics]
        config.atomic_write_json(store.analysis_path(project["id"]), analysis)
    cands = highlights.find_highlights(words, env, silences, duration, gen["num_clips"], gen["min_len"],
                                       gen["max_len"], markers)
    if not cands:
        raise JobError("No clips could be found. The video may be shorter than the minimum clip length.")
    ctx.log(f"Selected {len(cands)} highlight clips")
    src = project["source"]
    tracking = bool(settings["face_tracking"]) and src["width"] / src["height"] > 9 / 16 + 0.01
    clips = [new_clip(c, settings, tracking) for c in cands]
    if tracking:
        _set_stage(ctx, project["id"], "Tracking faces", S(0.78))
        for i, c in enumerate(clips):
            track_clip(ctx, project, c)
            if not c["camera"]:
                c["crop_mode"] = "center"
            ctx.progress(S(0.78 + 0.14 * (i + 1) / len(clips)),
                         message=f"Clip {i + 1}: face visible in {int((c['faces_found'] or 0) * 100)}% of frames")
    _set_stage(ctx, project["id"], "Creating thumbnails", S(0.93))
    for c in clips:
        make_thumb(project, c)
    return clips


def regenerate(ctx: JobContext, pid: str, gen: dict) -> dict:
    """Find clips again with new count/length settings, reusing the saved transcript."""
    project = store.get_project(pid)
    if project is None:
        raise JobError("Project not found")
    settings = config.load_settings()
    words = store.load_transcript(pid).get("words", [])
    analysis = store.load_analysis(pid)
    ep = envelope_path(pid)
    env = np.load(ep) if ep.exists() else np.zeros(0, dtype=np.float32)
    store.update_project(pid, status="processing", stage="Finding highlights", job_id=ctx.job["id"])
    try:
        clips = _find(project, words, env, analysis.get("silences", []), project["source"]["duration"],
                      gen, settings, ctx)
    except BaseException as e:
        store.update_project(pid, status="ready", stage="Done", error=None)
        raise e
    store.update_project(pid, clips=clips, generation=gen, status="ready", stage="Done")
    return {"clips": len(clips)}


def retrack(ctx: JobContext, pid: str, cid: str) -> dict:
    project = store.get_project(pid)
    clip = store.find_clip(project, cid) if project else None
    if not clip:
        raise JobError("Clip not found")
    ctx.progress(0.1, "Tracking faces")
    track_clip(ctx, project, clip)
    if not clip["camera"] and clip.get("crop_mode") == "face":
        clip["crop_mode"] = "center"
    ctx.progress(0.9, "Creating thumbnail")
    make_thumb(project, clip)
    # re-read and merge, in case the user edited other fields meanwhile
    fresh = store.get_project(pid)
    for c in fresh["clips"]:
        if c["id"] == cid:
            c.update(camera=clip["camera"], faces_found=clip["faces_found"], thumb=clip["thumb"])
            if not clip["camera"] and c.get("crop_mode") == "face":
                c["crop_mode"] = "center"
    store.save_project(fresh)
    return {"faces_found": clip["faces_found"]}


def retranscribe(ctx: JobContext, pid: str, model: str | None = None, language: str | None = None) -> dict:
    """Regenerate captions: transcribe the whole video again (optionally with another model or
    language), re-align the words, and refresh every clip's text. Clip ranges and edits are kept."""
    project = store.get_project(pid)
    if project is None:
        raise JobError("Project not found")
    src = project["source"]
    if not src.get("has_audio", True):
        raise JobError("This video has no audio track, so there is nothing to transcribe.")
    if not Path(src["path"]).exists():
        raise JobError(f"The original video is missing: {src['path']}")
    settings = dict(config.load_settings())
    if model:
        if model not in config.WHISPER_MODELS:
            raise JobError("Unknown speech model")
        settings["whisper_model"] = model
    if language:
        settings["language"] = language
    pdir = store.project_dir(pid)
    wav = pdir / "audio.wav"
    try:
        ctx.progress(0.01, "Extracting audio")
        media.extract_audio(ctx, src["path"], wav, src["duration"], lambda f: ctx.progress(0.01 + 0.09 * f))
        ep = envelope_path(pid)
        env = np.load(ep) if ep.exists() else media.loudness_envelope(wav, ctx)
        silences = store.load_analysis(pid).get("silences", [])
        tr = transcribe.transcribe(ctx, wav, pdir, silences, settings, progress_range=(0.10, 0.92))
        ctx.progress(0.93, "Aligning words")
        tr = refine_transcript(tr, env, settings)
    finally:
        wav.unlink(missing_ok=True)
    store.save_transcript(pid, tr)
    words = tr["words"]
    fresh = store.get_project(pid)
    for c in fresh["clips"]:
        c["text"] = " ".join(w["w"] for w in words if c["start"] <= w["s"] < c["end"] and not w.get("event"))
    fresh["language"] = tr["language"]
    store.save_project(fresh)
    ctx.progress(1.0, "Done", f"Captions regenerated: {len(words)} words ({tr['model']}, {tr['language']})")
    return {"words": len(words), "model": tr["model"], "language": tr["language"]}
