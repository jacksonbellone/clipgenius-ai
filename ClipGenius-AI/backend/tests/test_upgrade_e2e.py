"""End-to-end checks for the upgrade: square export, styled captions, zoom cuts, loudness,
phrase editing, regenerate captions, downloads."""
import json
import re
import subprocess

import pytest

from conftest import have

pytestmark = pytest.mark.skipif(not (have("ffmpeg") and have("whisper-cli")), reason="needs ffmpeg and whisper-cli")


@pytest.fixture(scope="module")
def proj(client, jobs, speech_video, tmp_path_factory):
    exports = tmp_path_factory.mktemp("exports2")
    client.put("/api/settings", json={"export_dir": str(exports), "num_clips": 2, "min_clip_seconds": 12,
                                      "max_clip_seconds": 30, "language": "en", "whisper_model": "base"})
    r = client.post("/api/projects/import", json={"paths": [str(speech_video)]}).json()[0]
    job = jobs.wait(r["job"]["id"], 900)
    assert job["status"] == "done", job["error"]
    return client.get(f"/api/projects/{r['project']['id']}").json(), exports


def test_analysis_records_markers_and_aligned_words(client, proj):
    p, _ = proj
    an = client.get(f"/api/projects/{p['id']}/analysis").json()
    assert "speakers" in an and "topics" in an
    tr = client.get(f"/api/projects/{p['id']}/transcript").json()
    assert tr.get("aligned") is True
    ws = [w for w in tr["words"] if not w.get("event")]
    assert all(a["s"] <= b["s"] for a, b in zip(ws, ws[1:]))
    for c in p["clips"]:  # clips start/end between words, never inside one
        for w in ws:
            assert not (w["s"] + 0.02 < c["start"] < w["e"] - 0.02), (c["start"], w)
            assert not (w["s"] + 0.02 < c["end"] < w["e"] - 0.02), (c["end"], w)


def test_square_export_with_styled_captions_zoom_and_loudness(client, jobs, proj):
    p, exports = proj
    cid = p["clips"][0]["id"]
    bad = client.patch(f"/api/projects/{p['id']}/clips/{cid}", json={"caption_style": {"fill": "nope"}})
    assert bad.status_code == 400
    ok = client.patch(f"/api/projects/{p['id']}/clips/{cid}", json={
        "caption_style": {"font": "futura", "size": 120, "active_fill": "#00E0FF", "box": True, "y": 0.6},
        "cut_style": "zoom", "remove_silence": True, "normalize_audio": True})
    assert ok.status_code == 200, ok.text
    pages = client.get(f"/api/projects/{p['id']}/clips/{cid}/caption-pages").json()
    assert pages and all(1 <= len(pg) <= 3 for pg in pages)
    r = client.post("/api/export", json={"project_id": p["id"], "clip_ids": [cid], "resolution": "1080x1080",
                                         "quality": "draft"}).json()
    job = jobs.wait(r[0]["id"], 600)
    assert job["status"] == "done", job["error"]
    path = job["result"]["path"]
    assert path.endswith("_square.mp4")
    pr = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height,duration",
                                    "-of", "json", path], capture_output=True, text=True).stdout)["streams"]
    v = next(s for s in pr if s["codec_type"] == "video")
    a = next(s for s in pr if s["codec_type"] == "audio")
    assert (v["width"], v["height"]) == (1080, 1080)
    assert abs(float(v["duration"]) - float(a["duration"])) < 0.05, "audio and video must stay in sync"
    ln = subprocess.run(["ffmpeg", "-hide_banner", "-i", path, "-af", "ebur128", "-f", "null", "-"],
                        capture_output=True, text=True).stderr
    lufs = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", ln)[-1])
    assert -19 <= lufs <= -13, lufs
    # download endpoint serves the file as an attachment
    hist = client.get("/api/history").json()
    d = client.get(f"/api/history/{hist[0]['id']}/download")
    assert d.status_code == 200 and "attachment" in d.headers["content-disposition"]
    assert client.get("/api/history/nope/download").status_code == 404


def test_phrase_edit_and_regenerate_captions(client, jobs, proj):
    p, _ = proj
    cid = p["clips"][0]["id"]
    pages = client.get(f"/api/projects/{p['id']}/clips/{cid}/caption-pages").json()
    idx = [w["i"] for w in pages[0]]
    r = client.patch(f"/api/projects/{p['id']}/transcript", json={"phrase": {"indices": idx, "text": "Totally new caption words here"}})
    assert r.status_code == 200, r.text
    tr = client.get(f"/api/projects/{p['id']}/transcript").json()["words"]
    assert " ".join(w["w"] for w in tr[idx[0]: idx[0] + 5]) == "Totally new caption words here"
    assert client.patch(f"/api/projects/{p['id']}/transcript", json={"phrase": {"indices": [0, 5], "text": "x"}}).status_code == 400
    job = client.post(f"/api/projects/{p['id']}/captions/regenerate", json={"model": "base"}).json()
    done = jobs.wait(job["id"], 600)
    assert done["status"] == "done", done["error"]
    text = " ".join(w["w"] for w in client.get(f"/api/projects/{p['id']}/transcript").json()["words"])
    assert "Totally new caption" not in text and "habits" in text.lower()
    assert client.post(f"/api/projects/{p['id']}/captions/regenerate", json={"model": "huge"}).status_code == 400


def test_trim_snaps_to_word_edges(client, proj):
    p, _ = proj
    c = p["clips"][0]
    words = [w for w in client.get(f"/api/projects/{p['id']}/transcript").json()["words"] if not w.get("event")]
    w = next(w for w in words if w["s"] > c["start"] + 2 and w["e"] - w["s"] > 0.2)
    mid = (w["s"] + w["e"]) / 2
    r = client.patch(f"/api/projects/{p['id']}/clips/{c['id']}", json={"start": mid}).json()["clip"]
    assert r["start"] <= w["s"], "start moved before the word instead of cutting it"
