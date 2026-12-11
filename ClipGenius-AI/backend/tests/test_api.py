"""API behaviour: safety, validation and graceful error handling."""
import hashlib
import os
import time

import pytest


def sha(path):
    return hashlib.sha256(open(path, "rb").read()).hexdigest()


def test_health(client):
    r = client.get("/api/health").json()
    assert r["app"] == "ClipGenius AI"
    assert "ffmpeg" in r and "whisper" in r


def test_rejects_non_local_host_header(client):
    r = client.get("/api/health", headers={"Host": "evil.example.com"})
    assert r.status_code == 403


def test_settings_roundtrip_and_validation(client, tmp_path):
    r = client.put("/api/settings", json={"export_dir": str(tmp_path), "num_clips": 4})
    assert r.status_code == 200 and r.json()["num_clips"] == 4
    assert client.put("/api/settings", json={"num_clips": 500}).status_code == 400
    assert client.put("/api/settings", json={"min_clip_seconds": 90, "max_clip_seconds": 30}).status_code == 400


def test_upload_rejects_unsupported_extension(client):
    r = client.post("/api/projects/upload?filename=notes.txt", content=b"hello")
    assert r.status_code == 400


def test_import_missing_file_is_a_clear_error(client):
    r = client.post("/api/projects/import", json={"paths": ["/definitely/not/here.mp4"]})
    assert r.status_code == 400 and "not found" in r.json()["detail"].lower()


def test_corrupt_video_fails_gracefully_and_original_untouched(client, jobs, tmp_path):
    bad = tmp_path / "broken.mp4"
    bad.write_bytes(os.urandom(50_000))
    before = sha(bad)
    r = client.post("/api/projects/import", json={"paths": [str(bad)]}).json()[0]
    job = jobs.wait(r["job"]["id"], 60)
    assert job["status"] == "error"
    assert "could not be read" in job["error"].lower()
    p = client.get(f"/api/projects/{r['project']['id']}").json()
    assert p["status"] == "error" and p["error"]
    assert sha(bad) == before, "the original file must never be modified"
    # deleting a linked project must not delete the user's file
    assert client.delete(f"/api/projects/{p['id']}").status_code == 200
    assert bad.exists()


def test_upload_streams_to_disk_and_can_be_retried(client, jobs, tmp_path):
    r = client.post("/api/projects/upload?filename=junk.mov&analyze=false", content=b"\x00" * 1024)
    assert r.status_code == 200
    p = r.json()["project"]
    assert p["source"]["size"] == 1024 and os.path.exists(p["source"]["path"])
    job = client.post(f"/api/projects/{p['id']}/analyze").json()
    assert jobs.wait(job["id"], 60)["status"] == "error"


def test_cancel_queued_job(client, jobs):
    from clipgenius.jobs import JobContext

    gate = {"go": False}

    def slow(ctx: JobContext):
        while not gate["go"]:
            ctx.check_cancel()
            time.sleep(0.05)

    first = jobs.submit("test", "blocker", slow)
    second = jobs.submit("test", "victim", lambda ctx: "ran")
    assert jobs.cancel(second["id"])
    gate["go"] = True
    jobs.wait(first["id"], 10)
    assert jobs.get(second["id"])["status"] == "cancelled"
    # cancelling a running job stops it
    third = jobs.submit("test", "running", slow)
    gate["go"] = False
    time.sleep(0.3)
    assert jobs.cancel(third["id"])
    assert jobs.wait(third["id"], 10)["status"] == "cancelled"
    gate["go"] = True


def test_unexpected_exception_is_reported_not_crashing(jobs):
    def boom(ctx):
        raise RuntimeError("kaboom")
    j = jobs.wait(jobs.submit("test", "boom", boom)["id"], 10)
    assert j["status"] == "error" and "kaboom" in j["error"]


def test_templates_and_previews(client):
    ts = client.get("/api/templates").json()
    assert len(ts) >= 5
    for t in ts:
        r = client.get(f"/api/templates/{t['id']}/preview.png")
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"


def test_unknown_project_404(client):
    assert client.get("/api/projects/abc123").status_code == 404
    # an encoded path-traversal attempt must not escape the projects folder
    assert client.get("/api/projects/..%2F..%2Fetc").status_code == 404
