"""Local speech recognition with whisper.cpp (free, offline, Metal-accelerated on Apple Silicon).

The audio is transcribed in chunks of about 10 minutes, cut at quiet moments,
so memory use stays flat no matter how long the video is.
"""
from __future__ import annotations

import json
import re
import urllib.request
from pathlib import Path

from . import config
from .jobs import JobContext, JobError
from .media import wav_duration, write_wav_slice

MODEL_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-{name}.bin"
CHUNK_SECONDS = 600
NON_SPEECH = re.compile(r"^\s*[\[\(].*[\]\)]\s*$")
EVENT_WORDS = ("laugh", "applause", "cheer")


def whisper_bin() -> str | None:
    return config.find_binary("whisper-cli")


def model_status() -> dict:
    out = {}
    for base in config.WHISPER_MODELS:
        for name in (base, f"{base}.en"):
            p = config.model_path(name)
            out[name] = {"installed": p.exists(), "size": p.stat().st_size if p.exists() else 0}
    return out


def _valid_model_file(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            magic = f.read(4)
        # ggml files start with the 'ggml' magic number written little-endian.
        return magic in (b"lmgg", b"ggml") and path.stat().st_size > 30_000_000
    except OSError:
        return False


def download_model(ctx: JobContext, name: str) -> str:
    """Download a ggml Whisper model from the official whisper.cpp Hugging Face repo."""
    dst = config.model_path(name)
    if dst.exists() and _valid_model_file(dst):
        return str(dst)
    config.MODELS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".part")
    url = MODEL_URL.format(name=name)
    ctx.progress(0, f"Downloading speech model '{name}'", f"Downloading {url}")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "ClipGeniusAI/1.0"})
        with urllib.request.urlopen(req, timeout=60) as r, open(tmp, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if total:
                    ctx.progress(done / total, f"Downloading speech model '{name}' "
                                               f"({done >> 20} / {total >> 20} MB)")
                else:
                    ctx.check_cancel()
    except (OSError, ValueError) as e:
        tmp.unlink(missing_ok=True)
        raise JobError(f"Could not download the speech model (are you online?): {e}")
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    if not _valid_model_file(tmp):
        tmp.unlink(missing_ok=True)
        raise JobError("The downloaded model file is not a valid Whisper model. Please try again.")
    tmp.replace(dst)
    ctx.log(f"Model saved to {dst}")
    return str(dst)


def _chunk_bounds(duration: float, silences: list[list[float]]) -> list[tuple[float, float]]:
    """Split into ~CHUNK_SECONDS pieces, cutting in the middle of a nearby silence."""
    bounds = []
    start = 0.0
    while duration - start > CHUNK_SECONDS * 1.2:
        target = start + CHUNK_SECONDS
        best = target
        best_d = 60.0
        for s, e in silences:
            mid = (s + e) / 2
            d = abs(mid - target)
            if d < best_d and mid > start + 60:
                best, best_d = mid, d
        bounds.append((start, best))
        start = best
    bounds.append((start, duration))
    return bounds


def parse_whisper_json(data: dict, offset: float) -> list[dict]:
    """Turn whisper.cpp word-level segments (-ml 1 -sow) into word dicts."""
    words: list[dict] = []
    for seg in data.get("transcription", []):
        text = (seg.get("text") or "").strip()
        off = seg.get("offsets") or {}
        if not text or "from" not in off:
            continue
        start = offset + off["from"] / 1000.0
        end = offset + off["to"] / 1000.0
        if NON_SPEECH.match(text):
            low = text.lower()
            if any(k in low for k in EVENT_WORDS):
                words.append({"w": text, "s": round(start, 3), "e": round(end, 3), "event": True})
            continue
        if re.fullmatch(r"[^\w]+", text) and words and not words[-1].get("event"):
            words[-1]["w"] += text  # punctuation-only segment: attach to previous word
            continue
        words.append({"w": text, "s": round(start, 3), "e": round(max(end, start + 0.05), 3)})
    return words


NO_SPACE_LANGS = {"zh", "ja", "th", "lo", "my", "km"}
DTW_MODELS = {"tiny", "tiny.en", "base", "base.en", "small", "small.en", "medium", "medium.en"}


def parse_whisper_full(data: dict, offset: float, language: str | None = None) -> list[dict]:
    """Build words from whisper.cpp's full JSON (-ojf), preferring DTW token times (t_dtw, centiseconds).

    Tokens that start with a space begin a new word; others (sub-words, punctuation)
    are appended to the current word. For languages written without spaces each
    token becomes its own caption unit.
    """
    per_token = (language or "") in NO_SPACE_LANGS
    raw: list[dict] = []
    for seg in data.get("transcription", []):
        seg_end = (seg.get("offsets") or {}).get("to", 0) / 1000.0
        for tok in seg.get("tokens", []):
            text = tok.get("text") or ""
            if text.startswith("[_") or not text.strip():
                continue
            dtw = tok.get("t_dtw", -1)
            t = dtw / 100.0 if isinstance(dtw, (int, float)) and dtw >= 0 else (tok.get("offsets") or {}).get("from", 0) / 1000.0
            t_end = (tok.get("offsets") or {}).get("to", 0) / 1000.0
            starts_word = text.startswith(" ") or not raw or per_token
            punct_only = re.fullmatch(r"[^\w\[\]\(\)]+", text.strip()) is not None
            if starts_word and not (punct_only and raw):
                raw.append({"w": text.strip(), "s": t, "e": max(t_end, t + 0.05), "seg_end": seg_end,
                            "dtw": dtw is not None and dtw >= 0})
            else:
                raw[-1]["w"] += text.strip() if not per_token else text
                raw[-1]["e"] = max(raw[-1]["e"], t_end)
    words: list[dict] = []
    for i, w in enumerate(raw):
        text = w["w"].strip()
        if not text:
            continue
        nxt = raw[i + 1]["s"] if i + 1 < len(raw) else w["seg_end"]
        start = offset + w["s"]
        end = offset + max(w["s"] + 0.08, min(nxt, w["s"] + 1.5))
        if NON_SPEECH.match(text):
            if any(k in text.lower() for k in EVENT_WORDS):
                words.append({"w": text, "s": round(start, 3), "e": round(end, 3), "event": True})
            continue
        words.append({"w": text, "s": round(start, 3), "e": round(end, 3)})
    return words


def whisper_cmd(binary: str, model_path, model_name: str, wav, out_base, language: str, threads: int) -> list[str]:
    cmd = [binary, "-m", str(model_path), "-f", str(wav), "-l", language, "-t", str(threads),
           "-ojf", "-of", str(out_base), "-pp", "-np"]
    if model_name in DTW_MODELS:
        # DTW gives far more accurate word timing; it requires flash attention to be off.
        cmd += ["-dtw", model_name, "-nfa"]
    return cmd


def ensure_model(ctx: JobContext, settings: dict, model: str | None = None, language: str | None = None,
                 progress_range=(0.0, 0.1)) -> tuple[str, Path]:
    language = language or settings.get("language", "en")
    name = config.resolve_model_name(model or settings.get("whisper_model", "base"), language)
    path = config.model_path(name)
    if not _valid_model_file(path):
        download_model(_SubProgress(ctx, *progress_range), name)
    return name, path


def transcribe(ctx: JobContext, wav: Path, workdir: Path, silences: list[list[float]],
               settings: dict, progress_range=(0.0, 1.0)) -> dict:
    binary = whisper_bin()
    if not binary:
        raise JobError("whisper.cpp is not installed. Run ./setup.sh or `brew install whisper-cpp`.")
    language = settings.get("language", "en")
    p0, p1 = progress_range
    if not _valid_model_file(config.model_path(config.resolve_model_name(settings.get("whisper_model", "base"),
                                                                          language))):
        name, model = ensure_model(ctx, settings, progress_range=(p0, p0 + (p1 - p0) * 0.1))
        p0 = p0 + (p1 - p0) * 0.1
    else:
        name, model = ensure_model(ctx, settings)

    duration = wav_duration(wav)
    chunks = _chunk_bounds(duration, silences)
    words: list[dict] = []
    detected_lang = None
    for i, (cs, ce) in enumerate(chunks):
        chunk_wav = workdir / f"chunk_{i}.wav"
        write_wav_slice(wav, chunk_wav, cs, ce)
        out_base = workdir / f"chunk_{i}"
        frac_lo = p0 + (p1 - p0) * (cs / duration)
        frac_span = (p1 - p0) * ((ce - cs) / duration)
        label = f"Transcribing speech (part {i + 1} of {len(chunks)})" if len(chunks) > 1 else "Transcribing speech"
        ctx.progress(frac_lo, label)

        def on_line(line: str, lo=frac_lo, span=frac_span, label=label):
            m = re.search(r"progress\s*=\s*(\d+)%", line)
            if m:
                ctx.progress(lo + span * int(m.group(1)) / 100.0, label)
            m = re.search(r"auto-detected language:\s*(\w+)", line)
            if m:
                nonlocal detected_lang
                detected_lang = m.group(1)

        cmd = whisper_cmd(binary, model, name, chunk_wav, out_base, language, int(settings.get("threads", 4)))
        try:
            ctx.run(cmd, on_line=on_line, stream="stderr", error_hint="Speech recognition failed")
            data = json.loads((out_base.with_suffix(".json")).read_text(encoding="utf-8", errors="replace"))
        except json.JSONDecodeError:
            raise JobError("Speech recognition produced unreadable output.")
        finally:
            chunk_wav.unlink(missing_ok=True)
        detected_lang = detected_lang or (data.get("result") or {}).get("language")
        words.extend(parse_whisper_full(data, cs, detected_lang or language))
        (out_base.with_suffix(".json")).unlink(missing_ok=True)
    return {"words": words, "language": detected_lang or language, "model": name, "dtw": name in DTW_MODELS}


class _SubProgress:
    """Maps a 0..1 progress range onto part of a parent job's progress bar."""

    def __init__(self, ctx: JobContext, lo: float, hi: float):
        self.ctx, self.lo, self.hi = ctx, lo, hi

    def progress(self, fraction=None, stage=None, message=None):
        f = None if fraction is None else self.lo + (self.hi - self.lo) * fraction
        self.ctx.progress(f, stage, message)

    def log(self, message):
        self.ctx.log(message)

    def check_cancel(self):
        self.ctx.check_cancel()
