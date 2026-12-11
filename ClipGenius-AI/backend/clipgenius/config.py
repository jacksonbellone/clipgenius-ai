"""Paths and user settings for ClipGenius AI.

All app data lives in one folder (default ~/ClipGenius, override with the
CLIPGENIUS_HOME environment variable). Source videos are never written to.
"""
from __future__ import annotations

import json
import os
import shutil
import threading
from pathlib import Path

APP_NAME = "ClipGenius AI"
VERSION = "1.0.0"

HOME = Path(os.environ.get("CLIPGENIUS_HOME", Path.home() / "ClipGenius")).expanduser()
PROJECTS_DIR = HOME / "projects"
MODELS_DIR = HOME / "models"
MUSIC_DIR = HOME / "music"
SETTINGS_FILE = HOME / "settings.json"
HISTORY_FILE = HOME / "export_history.json"

DEFAULT_EXPORT_DIR = Path.home() / "Movies" / "ClipGenius Exports"

WHISPER_MODELS = {
    # name: (approx size MB, description)
    "tiny": (75, "Fastest, least accurate"),
    "base": (142, "Good balance (recommended for 8 GB Macs)"),
    "small": (466, "More accurate, ~3x slower than base"),
}

DEFAULT_SETTINGS = {
    "export_dir": str(DEFAULT_EXPORT_DIR),
    "whisper_model": "base",
    "language": "en",  # 'auto' or ISO code
    "num_clips": 5,
    "min_clip_seconds": 20,
    "max_clip_seconds": 60,
    "remove_silence": True,
    "silence_threshold_db": -38,
    "min_silence_seconds": 0.6,
    "caption_template": "bold_pop",
    "caption_position": "lower",
    "face_tracking": True,
    "export_resolution": "1080x1920",  # 1080x1920 (9:16) | 1080x1080 (1:1) | 1920x1080 (16:9)
    "normalize_audio": True,  # even out loudness to -16 LUFS
    "cut_style": "jump",  # jump | zoom (punch-in on alternate segments after silence cuts)
    "export_quality": "standard",  # draft | standard | high
    "encoder": "auto",  # auto | videotoolbox | x264
    "threads": max(2, min(6, (os.cpu_count() or 4) - 1)),
}

RESOLUTIONS = ("1080x1920", "1080x1080", "1920x1080")
PREVIEW_RES = {"1080x1920": "540x960", "1080x1080": "720x720", "1920x1080": "960x540"}

_lock = threading.Lock()


def ensure_dirs() -> None:
    for d in (HOME, PROJECTS_DIR, MODELS_DIR, MUSIC_DIR):
        d.mkdir(parents=True, exist_ok=True)


def atomic_write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def read_json(path: Path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def load_settings() -> dict:
    with _lock:
        data = read_json(SETTINGS_FILE, {})
        merged = dict(DEFAULT_SETTINGS)
        merged.update({k: v for k, v in data.items() if k in DEFAULT_SETTINGS})
        return merged


def validate_settings(patch: dict) -> dict:
    """Return a cleaned copy of a settings patch, raising ValueError on bad input."""
    out = {}
    for key, value in patch.items():
        if key not in DEFAULT_SETTINGS:
            continue
        if key == "whisper_model" and value not in WHISPER_MODELS:
            raise ValueError(f"Unknown Whisper model '{value}'")
        if key == "export_dir":
            p = Path(str(value)).expanduser()
            if not p.is_absolute():
                raise ValueError("Export folder must be an absolute path")
            value = str(p)
        if key in ("num_clips",):
            value = int(value)
            if not 1 <= value <= 30:
                raise ValueError("Number of clips must be between 1 and 30")
        if key in ("min_clip_seconds", "max_clip_seconds"):
            value = float(value)
            if not 5 <= value <= 180:
                raise ValueError("Clip duration must be between 5 and 180 seconds")
        if key == "silence_threshold_db":
            value = float(value)
            if not -70 <= value <= -10:
                raise ValueError("Silence threshold must be between -70 and -10 dB")
        if key == "min_silence_seconds":
            value = float(value)
            if not 0.2 <= value <= 5:
                raise ValueError("Minimum silence must be between 0.2 and 5 seconds")
        if key == "threads":
            value = int(value)
            if not 1 <= value <= 16:
                raise ValueError("Threads must be between 1 and 16")
        if key == "normalize_audio":
            if not isinstance(value, bool):
                raise ValueError("normalize_audio must be true or false")
        if key == "cut_style" and value not in ("jump", "zoom"):
            raise ValueError("Cut style must be 'jump' or 'zoom'")
        if key == "export_resolution" and value not in RESOLUTIONS:
            raise ValueError("Unsupported resolution")
        if key == "export_quality" and value not in ("draft", "standard", "high"):
            raise ValueError("Unsupported quality")
        if key == "encoder" and value not in ("auto", "videotoolbox", "x264"):
            raise ValueError("Unsupported encoder")
        out[key] = value
    return out


def save_settings(patch: dict) -> dict:
    clean = validate_settings(patch)
    with _lock:
        current = dict(DEFAULT_SETTINGS)
        current.update(read_json(SETTINGS_FILE, {}))
        current.update(clean)
        if float(current["min_clip_seconds"]) > float(current["max_clip_seconds"]):
            raise ValueError("Minimum clip length cannot exceed maximum clip length")
        atomic_write_json(SETTINGS_FILE, current)
    return load_settings()


def find_binary(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for prefix in ("/opt/homebrew/bin", "/usr/local/bin"):
        candidate = Path(prefix) / name
        if candidate.exists():
            return str(candidate)
    return None


def model_path(name: str) -> Path:
    return MODELS_DIR / f"ggml-{name}.bin"


def resolve_model_name(model: str, language: str) -> str:
    """English-only models are more accurate for English; use them when the language is 'en'."""
    if language == "en" and model in ("tiny", "base", "small"):
        return f"{model}.en"
    return model
