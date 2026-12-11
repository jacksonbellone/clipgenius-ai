"""Project and export-history persistence (plain JSON files, saved atomically)."""
from __future__ import annotations

import shutil
import threading
import time
import uuid
from pathlib import Path

from . import config

_lock = threading.RLock()


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def project_dir(pid: str) -> Path:
    if not pid.isalnum():
        raise ValueError("Invalid project id")
    return config.PROJECTS_DIR / pid


def _project_file(pid: str) -> Path:
    return project_dir(pid) / "project.json"


def create_project(name: str, source: dict) -> dict:
    pid = new_id()
    now = time.time()
    project = {
        "id": pid,
        "name": name,
        "created": now,
        "updated": now,
        "source": source,
        "proxy": None,
        "status": "new",
        "stage": None,
        "error": None,
        "clips": [],
        "generation": {},
    }
    project_dir(pid).mkdir(parents=True, exist_ok=True)
    save_project(project)
    return project


def save_project(project: dict) -> dict:
    with _lock:
        project["updated"] = time.time()
        config.atomic_write_json(_project_file(project["id"]), project)
    return project


def get_project(pid: str) -> dict | None:
    with _lock:
        return config.read_json(_project_file(pid), None)


def update_project(pid: str, **fields) -> dict:
    with _lock:
        project = get_project(pid)
        if project is None:
            raise KeyError(pid)
        project.update(fields)
        return save_project(project)


def list_projects() -> list[dict]:
    out = []
    if not config.PROJECTS_DIR.exists():
        return out
    for d in config.PROJECTS_DIR.iterdir():
        if d.is_dir():
            p = config.read_json(d / "project.json", None)
            if p:
                out.append(p)
    out.sort(key=lambda p: p.get("updated", 0), reverse=True)
    return out


def delete_project(pid: str) -> None:
    """Delete the project folder. Linked (imported-by-path) originals live outside
    it and are never touched; uploaded copies inside it are removed."""
    d = project_dir(pid)
    with _lock:
        if d.exists():
            shutil.rmtree(d)


def find_clip(project: dict, cid: str) -> dict | None:
    for c in project.get("clips", []):
        if c["id"] == cid:
            return c
    return None


def transcript_path(pid: str) -> Path:
    return project_dir(pid) / "transcript.json"


def analysis_path(pid: str) -> Path:
    return project_dir(pid) / "analysis.json"


def load_transcript(pid: str) -> dict:
    return config.read_json(transcript_path(pid), {"words": [], "language": None})


def save_transcript(pid: str, transcript: dict) -> None:
    config.atomic_write_json(transcript_path(pid), transcript)


def load_analysis(pid: str) -> dict:
    return config.read_json(analysis_path(pid), {})


# ---------------------------------------------------------------- history

def load_history() -> list[dict]:
    return config.read_json(config.HISTORY_FILE, [])


def add_history(entry: dict) -> None:
    with _lock:
        hist = load_history()
        hist.insert(0, entry)
        config.atomic_write_json(config.HISTORY_FILE, hist[:1000])


def clear_history() -> None:
    with _lock:
        config.atomic_write_json(config.HISTORY_FILE, [])
