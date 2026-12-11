"""A small sequential job queue.

Jobs run one at a time on a single worker thread so an 8 GB laptop is never
asked to transcribe and encode several videos at once. Each job reports
progress, can be cancelled (its running subprocess is terminated) and records
errors instead of crashing the server.
"""
from __future__ import annotations

import logging
import queue
import subprocess
import threading
import time
import traceback
from typing import Callable

from .store import new_id

log = logging.getLogger("clipgenius.jobs")


class Cancelled(Exception):
    pass


class JobError(Exception):
    """An expected failure with a message that is safe to show the user."""


class JobContext:
    def __init__(self, job: dict):
        self.job = job
        self._proc: subprocess.Popen | None = None
        self._cancel = threading.Event()

    # progress -------------------------------------------------------------
    def progress(self, fraction: float | None = None, stage: str | None = None, message: str | None = None):
        if fraction is not None:
            self.job["progress"] = max(0.0, min(1.0, float(fraction)))
        if stage is not None:
            self.job["stage"] = stage
        if message is not None:
            self.job["message"] = message
            logs = self.job.setdefault("log", [])
            logs.append(f"{time.strftime('%H:%M:%S')}  {message}")
            del logs[:-200]
        self.check_cancel()

    def log(self, message: str):
        self.progress(message=message)

    # cancellation ---------------------------------------------------------
    def cancel(self):
        self._cancel.set()
        proc = self._proc
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check_cancel(self):
        if self._cancel.is_set():
            raise Cancelled()

    # subprocesses ---------------------------------------------------------
    def run(self, cmd: list[str], on_line: Callable[[str], None] | None = None,
            stream: str = "stdout", error_hint: str = "Command failed") -> str:
        """Run a command, streaming one output stream line by line to on_line.

        Returns the captured text of the *other* stream (trimmed), which is
        usually stderr and holds the useful error message on failure.
        """
        self.check_cancel()
        log.debug("run: %s", " ".join(cmd))
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            errors="replace",
            bufsize=1,
        )
        self._proc = proc
        other_chunks: list[str] = []
        watched = proc.stdout if stream == "stdout" else proc.stderr
        other = proc.stderr if stream == "stdout" else proc.stdout

        def drain():
            for line in other:
                other_chunks.append(line)
                if len(other_chunks) > 400:
                    del other_chunks[:200]

        t = threading.Thread(target=drain, daemon=True)
        t.start()
        try:
            for line in watched:
                if on_line:
                    try:
                        on_line(line.rstrip("\n"))
                    except Cancelled:
                        self.cancel()
                        raise
            proc.wait()
        finally:
            t.join(timeout=5)
            self._proc = None
        if self._cancel.is_set():
            raise Cancelled()
        other_text = "".join(other_chunks).strip()
        if proc.returncode != 0:
            tail = "\n".join(other_text.splitlines()[-8:])
            raise JobError(f"{error_hint} (exit code {proc.returncode}).\n{tail}")
        return other_text


class JobQueue:
    def __init__(self):
        self.jobs: dict[str, dict] = {}
        self._contexts: dict[str, JobContext] = {}
        self._funcs: dict[str, Callable[[JobContext], object]] = {}
        self._hooks: dict[str, Callable[[dict], None]] = {}
        self._queue: queue.Queue[str] = queue.Queue()
        self._lock = threading.Lock()
        self._worker = threading.Thread(target=self._loop, name="clipgenius-worker", daemon=True)
        self._worker.start()

    def submit(self, kind: str, title: str, func: Callable[[JobContext], object],
               on_finish: Callable[[dict], None] | None = None, **meta) -> dict:
        jid = new_id()
        job = {
            "id": jid,
            "kind": kind,
            "title": title,
            "status": "queued",
            "progress": 0.0,
            "stage": "Waiting in queue",
            "message": None,
            "error": None,
            "result": None,
            "created": time.time(),
            "started": None,
            "finished": None,
            "log": [],
            **meta,
        }
        with self._lock:
            self.jobs[jid] = job
            self._funcs[jid] = func
            self._contexts[jid] = JobContext(job)
            if on_finish:
                self._hooks[jid] = on_finish
        self._queue.put(jid)
        return job

    def get(self, jid: str) -> dict | None:
        return self.jobs.get(jid)

    def list(self) -> list[dict]:
        with self._lock:
            jobs = list(self.jobs.values())
        jobs.sort(key=lambda j: j["created"], reverse=True)
        return jobs[:100]

    def active_for(self, **meta) -> list[dict]:
        return [j for j in self.list()
                if j["status"] in ("queued", "running")
                and all(j.get(k) == v for k, v in meta.items())]

    def cancel(self, jid: str) -> bool:
        job = self.jobs.get(jid)
        ctx = self._contexts.get(jid)
        if not job or not ctx or job["status"] not in ("queued", "running"):
            return False
        ctx.cancel()
        if job["status"] == "queued":
            job["status"] = "cancelled"
            job["stage"] = "Cancelled"
            job["finished"] = time.time()
            hook = self._hooks.pop(jid, None)
            if hook:
                hook(job)
        return True

    def wait(self, jid: str, timeout: float = 600) -> dict:
        """Block until a job finishes (used by tests)."""
        end = time.time() + timeout
        while time.time() < end:
            job = self.jobs[jid]
            if job["status"] in ("done", "error", "cancelled"):
                return job
            time.sleep(0.1)
        raise TimeoutError(jid)

    def _loop(self):
        while True:
            jid = self._queue.get()
            job = self.jobs.get(jid)
            ctx = self._contexts.get(jid)
            func = self._funcs.pop(jid, None)
            if not job or not ctx or not func or job["status"] == "cancelled":
                continue
            job["status"] = "running"
            job["started"] = time.time()
            job["stage"] = "Starting"
            try:
                job["result"] = func(ctx)
                job["status"] = "done"
                job["progress"] = 1.0
                job["stage"] = "Done"
            except Cancelled:
                job["status"] = "cancelled"
                job["stage"] = "Cancelled"
            except JobError as e:
                job["status"] = "error"
                job["error"] = str(e)
                job["stage"] = "Failed"
                log.warning("job %s failed: %s", jid, e)
            except Exception as e:  # unexpected bug: keep the server alive
                job["status"] = "error"
                job["error"] = f"Unexpected error: {e}"
                job["stage"] = "Failed"
                log.error("job %s crashed:\n%s", jid, traceback.format_exc())
            finally:
                job["finished"] = time.time()
                hooks = self._hooks.pop(jid, None)
                if hooks:
                    try:
                        hooks(job)
                    except Exception:
                        log.error("finish hook failed:\n%s", traceback.format_exc())
