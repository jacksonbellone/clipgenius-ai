"""Rendering clips with a single FFmpeg pass.

Pipeline for one clip:
  seek to clip (input -ss, so FFmpeg only decodes what it needs)
  -> constant 30 fps
  -> drop silent stretches (select/aselect on frame-aligned segments)
  -> crop (face-tracked / centred / manual) or fit with blurred background
  -> scale to 1080x1920, 1080x1080 or 1920x1080
  -> optional punch-in zoom on alternate segments (hides jump cuts)
  -> overlay animated captions
  -> 12 ms fades at every audio cut (no clicks), loudness normalised to -16 LUFS
  -> mix optional background music (ducked under speech)
  -> H.264 (VideoToolbox hardware encoder, or libx264) + AAC MP4
The output is written to a temporary name and renamed only on success, so a
failed or cancelled export never leaves a half-written file behind.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import captions, config, faces, store
from .jobs import JobContext, JobError
from .media import ffmpeg_bin, run_ffmpeg

FPS = 30
PAD = 0.12  # seconds of silence kept either side of a cut so speech isn't clipped
WORD_GUARD = 0.06  # a cut never comes closer than this to a spoken word
DECLICK = 0.012  # audio fade length at each cut point
RESOLUTIONS = {"1080x1920": "vertical", "1080x1080": "square", "1920x1080": "landscape"}
ZOOM = 1.08


# ------------------------------------------------------------- silence cuts

def keep_segments(clip_start: float, clip_end: float, silences: list[list[float]],
                  min_silence: float, enabled: bool, words: list[dict] | None = None) -> list[tuple[float, float]]:
    """Segments (relative to clip start) to keep, aligned to the frame grid.

    If `words` (absolute times) are given, no cut is allowed to touch a word, so
    quiet word endings ("...so") and soft starts are never clipped.
    """
    dur = clip_end - clip_start
    if not enabled:
        return [(0.0, _snap(dur))]
    cuts = []
    for a, b in silences:
        a, b = max(a, clip_start) - clip_start, min(b, clip_end) - clip_start
        if b - a < min_silence:
            continue
        ca = a + PAD if a > 0.01 else 0.0  # leading silence at clip start can go completely
        cb = b - PAD if b < dur - 0.01 else dur
        if words:
            for w in words:
                ws, we = w["s"] - clip_start, w["e"] - clip_start
                if we <= ca - WORD_GUARD or ws >= cb + WORD_GUARD:
                    continue
                if ws - WORD_GUARD <= ca:          # word overlaps the start of the cut
                    ca = max(ca, we + WORD_GUARD)
                else:                               # word inside / at the end of the cut
                    cb = min(cb, ws - WORD_GUARD)
        if cb - ca >= 0.25:
            cuts.append((ca, cb))
    keep = []
    t = 0.0
    for a, b in cuts:
        if a > t:
            keep.append((t, a))
        t = max(t, b)
    if t < dur:
        keep.append((t, dur))
    keep = [(_snap(a), _snap(b)) for a, b in keep]
    keep = [(a, b) for a, b in keep if b - a >= 1 / FPS]
    if sum(b - a for a, b in keep) < 1.0:  # nothing meaningful left: don't cut
        return [(0.0, _snap(dur))]
    return keep


def _snap(t: float) -> float:
    return round(t * FPS) / FPS


def map_time(t: float, keep: list[tuple[float, float]]) -> float:
    """Map a time relative to the clip start onto the output timeline after cuts."""
    out = 0.0
    for a, b in keep:
        if t < a:
            return out
        if t <= b:
            return out + (t - a)
        out += b - a
    return out


def output_duration(keep: list[tuple[float, float]]) -> float:
    return sum(b - a for a, b in keep)


def clip_words(words: list[dict], clip: dict, keep: list[tuple[float, float]]) -> list[dict]:
    out = []
    for w in words:
        if w.get("event") or w["e"] <= clip["start"] or w["s"] >= clip["end"]:
            continue
        s = map_time(w["s"] - clip["start"], keep)
        e = map_time(w["e"] - clip["start"], keep)
        if e - s < 0.02:
            e = s + 0.08
        out.append({"w": w["w"], "s": round(s, 3), "e": round(e, 3)})
    return out


# ---------------------------------------------------------- filter building

def _select_expr(keep: list[tuple[float, float]]) -> str:
    # Boundaries sit exactly on the 1/30 s frame grid; the small margins make sure a
    # frame whose timestamp equals a boundary is included at the start and excluded at the end.
    return "+".join(f"between(t,{a - 0.001:.4f},{b - 0.002:.4f})" for a, b in keep)


def _declick_expr(keep: list[tuple[float, float]], dur: float) -> str | None:
    """Per-sample gain (source timeline) that fades out/in for DECLICK seconds around every cut."""
    terms = []
    for i, (a, b) in enumerate(keep):
        if a > 0.001:  # fade in after a cut
            terms.append(f"if(between(t,{a:.4f},{a + DECLICK:.4f}),(t-{a:.4f})/{DECLICK},1)")
        if b < dur - 0.001:  # fade out before a cut
            terms.append(f"if(between(t,{b - DECLICK:.4f},{b:.4f}),({b:.4f}-t)/{DECLICK},1)")
    return "*".join(terms) if terms else None


def zoom_windows(keep: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Output-timeline windows (every second segment) that get the punch-in zoom."""
    out, t = [], 0.0
    for i, (a, b) in enumerate(keep):
        d = b - a
        if i % 2 == 1:
            out.append((t, t + d))
        t += d
    return out


def build_video_filter(clip: dict, source: dict, out_w: int, out_h: int, keep: list[tuple[float, float]],
                       cutting: bool) -> str:
    """Video chain from [0:v] to [vbase]."""
    src_w, src_h = source["width"], source["height"]
    chain = f"[0:v]fps={FPS}"
    if cutting:
        chain += f",select='{_select_expr(keep)}'"
    mode = clip.get("crop_mode", "face")
    out_aspect = out_w / out_h
    src_aspect = src_w / src_h
    want_crop = mode in ("face", "center", "manual") and out_aspect < src_aspect - 0.01
    if want_crop:
        cw, ch = faces.crop_size(src_w, src_h, out_aspect)
        y = (src_h - ch) // 2
        if mode == "face" and clip.get("camera"):
            x = faces.x_expression([tuple(k) for k in clip["camera"]], src_w, cw)
        elif mode == "manual":
            x = f"{(src_w - cw) * float(clip.get('manual_x', 0.5)):.1f}"
        else:
            x = f"{(src_w - cw) / 2:.1f}"
        # crop runs before setpts, so its 't' is still the time from the clip start
        chain += f",crop=w={cw}:h={ch}:x='{x}':y={y}"
        if cutting:
            chain += f",setpts=N/{FPS}/TB"
        chain += f",scale={out_w}:{out_h}:flags=lanczos,setsar=1[vbase]"
        return _with_zoom(chain, clip, keep, cutting, out_w, out_h)
    # Fit inside the frame over a blurred, zoomed copy of itself.
    if cutting:
        chain += f",setpts=N/{FPS}/TB"
    if abs(out_aspect - src_aspect) < 0.01:
        return _with_zoom(chain + f",scale={out_w}:{out_h}:flags=lanczos,setsar=1[vbase]", clip, keep, cutting,
                          out_w, out_h)
    bw, bh = max(2, out_w // 8 // 2 * 2), max(2, out_h // 8 // 2 * 2)
    chain += (f",split[fga][bga];"
              f"[bga]scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},boxblur=8:2,"
              f"scale={out_w}:{out_h},eq=brightness=-0.08[bgb];"
              f"[fga]scale={out_w}:{out_h}:force_original_aspect_ratio=decrease:flags=lanczos[fgb];"
              f"[bgb][fgb]overlay=(W-w)/2:(H-h)/2,setsar=1[vbase]")
    return _with_zoom(chain, clip, keep, cutting, out_w, out_h)


def _with_zoom(chain: str, clip: dict, keep, cutting: bool, out_w: int, out_h: int) -> str:
    """Optionally punch in ~8% on every other segment, so silence cuts read as deliberate edits."""
    if clip.get("cut_style") != "zoom" or not cutting or len(keep) < 2:
        return chain
    wins = zoom_windows(keep)
    if not wins:
        return chain
    zw, zh = int(out_w * ZOOM) // 2 * 2, int(out_h * ZOOM) // 2 * 2
    enable = "+".join(f"between(t,{a:.4f},{b - 0.001:.4f})" for a, b in wins)
    chain = chain[: -len("[vbase]")] + "[vpre]"
    chain += (f";[vpre]split[vz0][vz1];[vz1]scale={zw}:{zh}:flags=lanczos,"
              f"crop={out_w}:{out_h}:{(zw - out_w) // 2}:{(zh - out_h) // 3}[vzz];"
              f"[vz0][vzz]overlay=0:0:enable='{enable}',setsar=1[vbase]")
    return chain


def encoder_args(settings: dict, quality: str, out_w: int, out_h: int, force_x264=False) -> list[str]:
    enc = settings.get("encoder", "auto")
    pixels = out_w * out_h
    use_vt = not force_x264 and enc in ("auto", "videotoolbox") and _has_encoder("h264_videotoolbox")
    if use_vt:
        mbps = {"draft": 3, "standard": 8, "high": 14}[quality] * pixels / (1080 * 1920)
        return ["-c:v", "h264_videotoolbox", "-b:v", f"{max(1.0, mbps):.1f}M", "-profile:v", "high",
                "-pix_fmt", "yuv420p"]
    preset, crf = {"draft": ("ultrafast", 28), "standard": ("veryfast", 21), "high": ("medium", 18)}[quality]
    return ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-pix_fmt", "yuv420p",
            "-threads", str(int(settings.get("threads", 4)))]


_encoders: set[str] | None = None


def _has_encoder(name: str) -> bool:
    global _encoders
    if _encoders is None:
        try:
            out = subprocess.run([ffmpeg_bin(), "-hide_banner", "-encoders"], capture_output=True, text=True,
                                 timeout=20).stdout
            _encoders = set(re.findall(r"^\s*[VAS][\.\w]{5}\s+(\S+)", out, re.M))
        except Exception:
            _encoders = set()
    return name in _encoders


def build_command(project: dict, clip: dict, settings: dict, out_path: Path, workdir: Path,
                  out_w: int, out_h: int, quality: str, force_x264=False,
                  ctx: JobContext | None = None) -> tuple[list[str], float]:
    source = project["source"]
    src = source["path"]
    analysis = store.load_analysis(project["id"])
    transcript = store.load_transcript(project["id"])
    start, end = float(clip["start"]), float(clip["end"])
    if end - start < 1.0:
        raise JobError("Clip is shorter than one second; adjust its start and end.")
    keep = keep_segments(start, end, analysis.get("silences", []), float(settings.get("min_silence_seconds", 0.6)),
                         bool(clip.get("remove_silence", True)),
                         [w for w in transcript.get("words", []) if not w.get("event")])
    cutting = len(keep) > 1 or keep[0][0] > 0.001
    out_dur = output_duration(keep)

    inputs = ["-ss", f"{start:.3f}", "-t", f"{end - start:.3f}", "-i", src]
    graph = [build_video_filter(clip, source, out_w, out_h, keep, cutting)]
    vlabel = "[vbase]"

    if clip.get("captions", True):
        if ctx:
            ctx.progress(stage="Rendering captions")
        words = clip_words(transcript.get("words", []), clip, keep)
        list_path, band_y = captions.build_caption_track(
            words, out_dur, clip.get("caption_template") or settings["caption_template"], out_w, out_h,
            clip.get("caption_position") or settings.get("caption_position", "lower"), workdir / "captions",
            clip.get("caption_style"))
        if list_path:
            inputs += ["-f", "concat", "-safe", "0", "-i", str(list_path)]
            idx = inputs.count("-i") - 1
            graph.append(f"[{idx}:v]format=rgba[cap]")
            graph.append(f"{vlabel}[cap]overlay=x=0:y={band_y}:eof_action=pass:format=auto[vcap]")
            vlabel = "[vcap]"

    alabel = None
    if source.get("has_audio"):
        a = "[0:a]aresample=48000"
        if cutting:
            # 1600 samples = exactly one video frame at 48 kHz / 30 fps, so audio and video cut identically
            a += ",asetnsamples=n=1600:p=0"
            dc = _declick_expr(keep, end - start)
            if dc:
                a += f",aeval='val(ch)*{dc}':c=same"
            a += f",aselect='{_select_expr(keep)}',asetpts=N/SR/TB"
        if clip.get("normalize_audio", settings.get("normalize_audio", True)):
            # consistent speech loudness across clips (social platforms target about -14 to -16 LUFS)
            a += ",loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000"
        # gentle fade at the very start/end so clips never start or stop with a click
        a += f",afade=t=in:d=0.04,afade=t=out:st={max(0.0, out_dur - 0.08):.3f}:d=0.08"
        graph.append(a + "[aspeech]")
        alabel = "[aspeech]"

    music = clip.get("music") or {}
    music_path = music.get("path")
    if music_path:
        if not Path(music_path).exists():
            raise JobError("The background music file for this clip is missing. Choose it again in the editor.")
        inputs += ["-stream_loop", "-1", "-i", music_path]
        midx = inputs.count("-i") - 1
        vol = max(0.0, min(1.0, float(music.get("volume", 0.15))))
        graph.append(f"[{midx}:a]aresample=48000,volume={vol:.3f},atrim=0:{out_dur:.3f},"
                     f"afade=t=out:st={max(0, out_dur - 1.5):.3f}:d=1.5[mus]")
        if alabel:
            if music.get("duck", True):
                graph.append(f"{alabel}asplit[sp1][sp2]")
                graph.append("[mus][sp2]sidechaincompress=threshold=0.03:ratio=8:attack=15:release=350[musd]")
                graph.append("[sp1][musd]amix=inputs=2:duration=first:normalize=0[amix]")
            else:
                graph.append(f"{alabel}[mus]amix=inputs=2:duration=first:normalize=0[amix]")
            alabel = "[amix]"
        else:
            alabel = "[mus]"

    cmd = [*inputs, "-filter_complex", ";".join(graph), "-map", vlabel]
    if alabel:
        cmd += ["-map", alabel, "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    cmd += encoder_args(settings, quality, out_w, out_h, force_x264)
    cmd += ["-r", str(FPS), "-t", f"{out_dur:.3f}", "-movflags", "+faststart", "-f", "mp4", str(out_path)]
    return cmd, out_dur


def render_clip(ctx: JobContext, project: dict, clip: dict, settings: dict, out_path: Path,
                resolution: str = "1080x1920", quality: str = "standard",
                progress_range=(0.0, 1.0)) -> dict:
    src = Path(project["source"]["path"])
    if not src.exists():
        raise JobError(f"The original video is missing: {src}. Was it moved or deleted?")
    out_path = Path(out_path)
    if out_path.resolve() == src.resolve():
        raise JobError("Refusing to overwrite the original video.")
    out_w, out_h = (int(v) for v in resolution.split("x"))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_out = out_path.with_name(f".{out_path.stem}.partial.mp4")
    workdir = Path(tempfile.mkdtemp(prefix="clipgenius_"))
    p0, p1 = progress_range
    try:
        for attempt in range(2):
            cmd, out_dur = build_command(project, clip, settings, tmp_out, workdir, out_w, out_h, quality,
                                         force_x264=attempt == 1, ctx=ctx)
            ctx.progress(p0, "Encoding video", f"Rendering {out_w}x{out_h} ({out_dur:.1f}s)")
            try:
                run_ffmpeg(ctx, cmd, out_dur, lambda f: ctx.progress(p0 + (p1 - p0) * f),
                           error_hint="Video rendering failed")
                break
            except JobError as e:
                if attempt == 0 and "videotoolbox" in " ".join(cmd):
                    ctx.log(f"Hardware encoder failed, retrying with software encoder. ({str(e)[:200]})")
                    continue
                raise
        if not tmp_out.exists() or tmp_out.stat().st_size < 1000:
            raise JobError("Rendering produced an empty file.")
        os.replace(tmp_out, out_path)
    finally:
        tmp_out.unlink(missing_ok=True)
        shutil.rmtree(workdir, ignore_errors=True)
    return {"path": str(out_path), "duration": round(out_dur, 2), "size": out_path.stat().st_size,
            "resolution": resolution}


def safe_filename(text: str, limit: int = 50) -> str:
    s = re.sub(r"[^\w\- ]+", "", text).strip().replace(" ", "_")
    return (s[:limit] or "clip").strip("_")


def unique_path(folder: Path, base: str, ext: str = ".mp4") -> Path:
    p = folder / f"{base}{ext}"
    i = 2
    while p.exists():
        p = folder / f"{base}-{i}{ext}"
        i += 1
    return p


def export_clip(ctx: JobContext, project: dict, clip: dict, settings: dict, resolution: str, quality: str,
                export_dir: str, progress_range=(0.0, 1.0)) -> dict:
    folder = Path(export_dir).expanduser()
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise JobError(f"Cannot create the export folder {folder}: {e}")
    if not os.access(folder, os.W_OK):
        raise JobError(f"The export folder is not writable: {folder}")
    tag = RESOLUTIONS.get(resolution, "clip")
    base = f"{safe_filename(project['name'], 30)}_{safe_filename(clip.get('title', 'clip'), 40)}_{tag}"
    out = unique_path(folder, base)
    result = render_clip(ctx, project, clip, settings, out, resolution, quality, progress_range)
    entry = {"id": store.new_id(), "project_id": project["id"], "project_name": project["name"],
             "clip_id": clip["id"], "clip_title": clip.get("title"), "created": time.time(), **result}
    store.add_history(entry)
    return entry
