"""End-to-end: real video in, real MP4s out (FFmpeg + whisper.cpp + face tracking + captions)."""
import hashlib
import json
import os
import subprocess

import pytest

from conftest import have

pytestmark = pytest.mark.skipif(not (have("ffmpeg") and have("whisper-cli")), reason="needs ffmpeg and whisper-cli")


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,duration",
                          "-of", "json", str(path)], capture_output=True, text=True, check=True).stdout
    return {s["codec_type"]: s for s in json.loads(out)["streams"]}


@pytest.fixture(scope="module")
def ready_project(client, jobs, speech_video, tmp_path_factory):
    exports = tmp_path_factory.mktemp("exports")
    client.put("/api/settings", json={"export_dir": str(exports), "num_clips": 3, "min_clip_seconds": 12,
                                      "max_clip_seconds": 30, "language": "en", "whisper_model": "base"})
    before = hashlib.sha256(speech_video.read_bytes()).hexdigest()
    r = client.post("/api/projects/import", json={"paths": [str(speech_video)]}).json()[0]
    job = jobs.wait(r["job"]["id"], 900)
    assert job["status"] == "done", job["error"]
    project = client.get(f"/api/projects/{r['project']['id']}").json()
    return project, exports, before


def test_analysis_produces_scored_clips_with_transcript(client, ready_project):
    project, _, _ = ready_project
    assert project["status"] == "ready"
    clips = project["clips"]
    assert 1 <= len(clips) <= 3
    for c in clips:
        assert 12 - 0.5 <= c["end"] - c["start"] <= 30 + 0.5
        assert 0 <= c["score"] <= 100
        assert c["thumb"]
    words = client.get(f"/api/projects/{project['id']}/transcript").json()["words"]
    text = " ".join(w["w"] for w in words).lower()
    assert "habits" in text and "secret" in text, "speech should be transcribed"
    # the boring groceries passage should not be the top clip
    top = max(clips, key=lambda c: c["score"])
    assert "groceries" not in top["text"].lower()


def test_face_tracking_follows_face(ready_project):
    if not os.environ.get("CLIPGENIUS_TEST_FACE"):
        pytest.skip("set CLIPGENIUS_TEST_FACE=/path/to/face.jpg to test face tracking")
    project, _, _ = ready_project
    tracked = [c for c in project["clips"] if c["camera"]]
    assert tracked, "faces should be detected"
    for c in tracked:
        assert c["faces_found"] > 0.8
        for t, x in c["camera"]:
            abs_t = c["start"] + t
            expected = (250 + 210) / 1920 if abs_t < 29.5 else (1250 + 210) / 1920
            if abs(abs_t - 30) > 1.5:
                assert abs(x - expected) < 0.06, (abs_t, x, expected)


def test_export_vertical_with_captions_silence_removal_and_music(client, jobs, ready_project, media_dir):
    project, exports, original_hash = ready_project
    clip = project["clips"][0]
    music = media_dir / "music.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=330:duration=8", str(music)],
                   check=True)
    r = client.patch(f"/api/projects/{project['id']}/clips/{clip['id']}",
                     json={"music": {"path": str(music), "volume": 0.2}, "caption_template": "karaoke"})
    assert r.status_code == 200
    j = client.post("/api/export", json={"project_id": project["id"], "clip_ids": [clip["id"]]}).json()[0]
    job = jobs.wait(j["id"], 600)
    assert job["status"] == "done", job["error"]
    out = job["result"]["path"]
    assert out.startswith(str(exports))
    info = probe(out)
    assert (info["video"]["width"], info["video"]["height"]) == (1080, 1920)
    assert "audio" in info
    vd, ad = float(info["video"]["duration"]), float(info["audio"]["duration"])
    assert abs(vd - ad) < 0.1, "audio and video must stay in sync after silence cuts"
    assert vd < (clip["end"] - clip["start"]) - 0.5, "silence removal should shorten the clip"
    # no leftover temp files
    assert not [f for f in os.listdir(exports) if "partial" in f]
    hist = client.get("/api/history").json()
    assert hist[0]["path"] == out and hist[0]["exists"]
    assert hashlib.sha256(open(project["source"]["path"], "rb").read()).hexdigest() == original_hash


def test_export_landscape_and_batch(client, jobs, ready_project):
    project, exports, _ = ready_project
    ids = [c["id"] for c in project["clips"]]
    js = client.post("/api/export", json={"project_id": project["id"], "clip_ids": ids, "resolution": "1920x1080",
                                          "quality": "draft"}).json()
    assert len(js) == len(ids)
    for j in js:
        job = jobs.wait(j["id"], 600)
        assert job["status"] == "done", job["error"]
        info = probe(job["result"]["path"])
        assert (info["video"]["width"], info["video"]["height"]) == (1920, 1080)


def test_edit_trim_and_preview(client, jobs, ready_project):
    project, _, _ = ready_project
    clip = project["clips"][0]
    r = client.patch(f"/api/projects/{project['id']}/clips/{clip['id']}",
                     json={"start": clip["start"] + 1, "end": clip["start"] + 9, "crop_mode": "fit", "captions": False})
    assert r.status_code == 200
    if r.json()["job"]:
        jobs.wait(r.json()["job"]["id"], 120)
    j = client.post(f"/api/projects/{project['id']}/clips/{clip['id']}/preview").json()
    job = jobs.wait(j["id"], 300)
    assert job["status"] == "done", job["error"]
    assert client.get(f"/api/projects/{project['id']}/clips/{clip['id']}/preview.mp4").status_code == 200
    info = probe(job["result"]["path"])
    assert (info["video"]["width"], info["video"]["height"]) == (540, 960)
    assert float(info["video"]["duration"]) <= 8.2
    # bad edits are rejected
    assert client.patch(f"/api/projects/{project['id']}/clips/{clip['id']}", json={"end": clip["start"] + 1.5,
                                                                                    "start": clip["start"] + 1.4}).status_code == 400


def test_regenerate_reuses_transcript(client, jobs, ready_project):
    project, _, _ = ready_project
    j = client.post(f"/api/projects/{project['id']}/regenerate", json={"num_clips": 2, "min_len": 8, "max_len": 15}).json()
    job = jobs.wait(j["id"], 120)
    assert job["status"] == "done", job["error"]
    p = client.get(f"/api/projects/{project['id']}").json()
    assert 1 <= len(p["clips"]) <= 2


def test_media_supports_range_requests(client, ready_project):
    project, _, _ = ready_project
    r = client.get(f"/api/projects/{project['id']}/media", headers={"Range": "bytes=0-1023"})
    assert r.status_code == 206 and len(r.content) == 1024


def test_silent_non_browser_format_gets_preview_copy_and_audio_free_clips(client, jobs, media_dir):
    """An AVI (MPEG-4 Part 2) with no audio: no captions possible, a browser preview copy is made."""
    src = media_dir / "silent.avi"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1280x720:r=25:d=40",
                    "-c:v", "mpeg4", "-q:v", "6", str(src)], check=True)
    r = client.post("/api/projects/import", json={"paths": [str(src)]}).json()[0]
    job = jobs.wait(r["job"]["id"], 300)
    assert job["status"] == "done", job["error"]
    p = client.get(f"/api/projects/{r['project']['id']}").json()
    assert p["source"]["has_audio"] is False
    assert p["source"]["browser_playable"] is False
    assert p["proxy"] and os.path.exists(p["proxy"])
    assert p["clips"] and p["clips"][0]["method"] == "audio"
    j = client.post("/api/export", json={"project_id": p["id"], "clip_ids": [p["clips"][0]["id"]],
                                         "quality": "draft"}).json()[0]
    job = jobs.wait(j["id"], 300)
    assert job["status"] == "done", job["error"]
    info = probe(job["result"]["path"])
    assert (info["video"]["width"], info["video"]["height"]) == (1080, 1920)
    assert "audio" not in info
