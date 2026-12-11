"""FFmpeg / FFprobe helpers and audio analysis.

Video is always streamed through FFmpeg; Python never holds a whole video (or
even a whole audio track) in memory. Audio analysis reads a 16 kHz mono WAV in
one-second blocks.
"""
from __future__ import annotations

import json
import math
import subprocess
import wave
from pathlib import Path

import numpy as np

from . import config
from .jobs import JobContext, JobError

ENVELOPE_HOP = 0.05  # seconds per loudness frame
SAMPLE_RATE = 16000

BROWSER_CONTAINERS = {"mov", "mp4", "m4a", "3gp", "3g2", "mj2", "webm", "matroska"}
BROWSER_VIDEO_CODECS = {"h264", "hevc", "vp8", "vp9", "av1"}


def ffmpeg_bin() -> str:
    b = config.find_binary("ffmpeg")
    if not b:
        raise JobError("FFmpeg is not installed. Run ./setup.sh or `brew install ffmpeg`.")
    return b


def ffprobe_bin() -> str:
    b = config.find_binary("ffprobe")
    if not b:
        raise JobError("FFprobe is not installed. Run ./setup.sh or `brew install ffmpeg`.")
    return b


def _parse_rate(rate: str | None) -> float:
    if not rate or rate in ("0/0", "0"):
        return 0.0
    if "/" in rate:
        n, d = rate.split("/")
        return float(n) / float(d) if float(d) else 0.0
    return float(rate)


def probe(path: str | Path) -> dict:
    """Return basic stream info. Raises JobError for unreadable / non-video files."""
    cmd = [ffprobe_bin(), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except subprocess.TimeoutExpired:
        raise JobError("Timed out reading the video file.")
    if out.returncode != 0:
        raise JobError(f"This file could not be read as a video: {out.stderr.strip()[-300:]}")
    data = json.loads(out.stdout or "{}")
    streams = data.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not s.get("disposition", {}).get("attached_pic")), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if v is None:
        raise JobError("No video stream was found in this file.")
    fmt = data.get("format", {})
    duration = float(fmt.get("duration") or v.get("duration") or 0)
    if duration <= 0:
        raise JobError("Could not determine the video duration.")
    width, height = int(v.get("width", 0)), int(v.get("height", 0))
    rotation = 0
    for sd in v.get("side_data_list", []) or []:
        if "rotation" in sd:
            rotation = int(sd["rotation"])
    if "rotate" in (v.get("tags") or {}):
        rotation = int(v["tags"]["rotate"])
    if abs(rotation) % 180 == 90:  # phone videos: displayed size is swapped
        width, height = height, width
    container = (fmt.get("format_name") or "").split(",")
    vcodec = v.get("codec_name")
    playable = bool(set(container) & BROWSER_CONTAINERS) and vcodec in BROWSER_VIDEO_CODECS
    if a is not None and a.get("codec_name") not in ("aac", "mp3", "opus", "vorbis", "flac", "alac", None):
        playable = False
    return {
        "duration": duration,
        "width": width,
        "height": height,
        "fps": round(_parse_rate(v.get("avg_frame_rate")) or _parse_rate(v.get("r_frame_rate")) or 30.0, 3),
        "video_codec": vcodec,
        "audio_codec": a.get("codec_name") if a else None,
        "has_audio": a is not None,
        "container": fmt.get("format_name"),
        "size": int(fmt.get("size") or Path(path).stat().st_size),
        "browser_playable": playable,
    }


def run_ffmpeg(ctx: JobContext, args: list[str], duration: float,
               on_progress=None, error_hint="FFmpeg failed") -> None:
    """Run ffmpeg with machine-readable progress on stdout."""
    cmd = [ffmpeg_bin(), "-hide_banner", "-nostdin", "-y", "-progress", "pipe:1", "-nostats", *args]

    def on_line(line: str):
        if on_progress and line.startswith("out_time_us=") and duration > 0:
            try:
                us = int(line.split("=", 1)[1])
            except ValueError:
                return
            on_progress(max(0.0, min(1.0, us / 1e6 / duration)))

    ctx.run(cmd, on_line=on_line, stream="stdout", error_hint=error_hint)


def extract_audio(ctx: JobContext, src: str, dst: Path, duration: float, on_progress=None) -> None:
    run_ffmpeg(ctx, ["-i", src, "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", str(dst)],
               duration, on_progress, error_hint="Could not extract audio")


def make_proxy(ctx: JobContext, src: str, dst: Path, duration: float, on_progress=None) -> None:
    """A small H.264 copy for in-browser preview when the original can't play in a browser."""
    tmp = dst.with_suffix(".tmp.mp4")
    run_ffmpeg(ctx, ["-i", src, "-vf", "scale=-2:540", "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
                     "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(tmp)],
               duration, on_progress, error_hint="Could not create preview copy")
    tmp.replace(dst)


def thumbnail(src: str, t: float, dst: Path, crop: tuple[int, int, int, int] | None = None, height: int = 480) -> bool:
    vf = []
    if crop:
        w, h, x, y = crop
        vf.append(f"crop={w}:{h}:{x}:{y}")
    vf.append(f"scale=-2:{height}")
    cmd = [ffmpeg_bin(), "-hide_banner", "-nostdin", "-y", "-ss", f"{max(0, t):.3f}", "-i", src,
           "-frames:v", "1", "-vf", ",".join(vf), "-q:v", "4", str(dst)]
    r = subprocess.run(cmd, capture_output=True, timeout=60)
    return r.returncode == 0 and dst.exists()


# ------------------------------------------------------------ audio analysis

def loudness_envelope(wav_path: Path, ctx: JobContext | None = None) -> np.ndarray:
    """RMS loudness in dBFS per ENVELOPE_HOP seconds, read block by block."""
    hop = int(SAMPLE_RATE * ENVELOPE_HOP)
    out: list[np.ndarray] = []
    with wave.open(str(wav_path), "rb") as w:
        if w.getsampwidth() != 2 or w.getnchannels() != 1:
            raise JobError("Unexpected audio format during analysis")
        block = hop * 20  # one second
        carry = np.zeros(0, dtype=np.float32)
        while True:
            raw = w.readframes(block)
            if not raw:
                break
            x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
            x = np.concatenate([carry, x])
            n = len(x) // hop
            if n:
                frames = x[: n * hop].reshape(n, hop)
                rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
                out.append(20 * np.log10(rms))
            carry = x[n * hop:]
            if ctx:
                ctx.check_cancel()
    if not out:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(out).astype(np.float32)


def detect_silences(env: np.ndarray, threshold_db: float, min_silence: float) -> list[list[float]]:
    """Return [start, end] spans (seconds) where loudness stays below threshold."""
    quiet = env < threshold_db
    spans = []
    start = None
    for i, q in enumerate(quiet):
        if q and start is None:
            start = i
        elif not q and start is not None:
            if (i - start) * ENVELOPE_HOP >= min_silence:
                spans.append([round(start * ENVELOPE_HOP, 3), round(i * ENVELOPE_HOP, 3)])
            start = None
    if start is not None and (len(quiet) - start) * ENVELOPE_HOP >= min_silence:
        spans.append([round(start * ENVELOPE_HOP, 3), round(len(quiet) * ENVELOPE_HOP, 3)])
    return spans


def downsample_envelope(env: np.ndarray, per_second: int = 4) -> list[float]:
    """Compact envelope for the UI waveform (values 0..1)."""
    step = max(1, int(round(1 / ENVELOPE_HOP / per_second)))
    n = len(env) // step
    if n == 0:
        return []
    e = env[: n * step].reshape(n, step).max(axis=1)
    norm = np.clip((e + 60) / 60, 0, 1)
    return [round(float(v), 3) for v in norm]


def wav_duration(path: Path) -> float:
    with wave.open(str(path), "rb") as w:
        return w.getnframes() / float(w.getframerate())


def write_wav_slice(src: Path, dst: Path, start: float, end: float) -> None:
    """Copy part of a WAV file without loading the whole thing."""
    with wave.open(str(src), "rb") as r, wave.open(str(dst), "wb") as w:
        w.setparams(r.getparams())
        sr = r.getframerate()
        r.setpos(min(r.getnframes(), int(start * sr)))
        remaining = int((end - start) * sr)
        while remaining > 0:
            chunk = r.readframes(min(remaining, sr * 10))
            if not chunk:
                break
            w.writeframes(chunk)
            remaining -= len(chunk) // r.getsampwidth()


def is_finite(x: float) -> bool:
    return not (math.isnan(x) or math.isinf(x))
