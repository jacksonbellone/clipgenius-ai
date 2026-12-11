"""Test setup: every test session uses a throwaway ClipGenius data folder."""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

_HOME = Path(tempfile.mkdtemp(prefix="clipgenius_test_home_"))
os.environ["CLIPGENIUS_HOME"] = str(_HOME)

# Reuse an already-downloaded speech model instead of downloading it again.
_real_models = Path.home() / "ClipGenius" / "models"
(_HOME / "models").mkdir(parents=True, exist_ok=True)
for f in _real_models.glob("ggml-*.bin") if _real_models.exists() else []:
    (_HOME / "models" / f.name).symlink_to(f)


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_HOME, ignore_errors=True)


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient
    from clipgenius.app import app
    return TestClient(app)


@pytest.fixture(scope="session")
def jobs():
    from clipgenius.app import jobs
    return jobs


def have(binary: str) -> bool:
    return shutil.which(binary) is not None or Path(f"/opt/homebrew/bin/{binary}").exists()


@pytest.fixture(scope="session")
def media_dir(tmp_path_factory):
    return tmp_path_factory.mktemp("media")


@pytest.fixture(scope="session")
def speech_video(media_dir):
    """A 1080p talking video with real synthesized speech and deliberate pauses (macOS `say`)."""
    if not (have("ffmpeg") and shutil.which("say")):
        pytest.skip("needs ffmpeg and macOS `say`")
    script = (
        "Why do most people fail at building new habits? Here is the secret nobody tells you. [[slnc 1800]] "
        "It is not about motivation. Motivation is a terrible strategy, because it disappears when things get hard. "
        "[[slnc 1200]] Instead, you need a system. The first step is to make the habit ridiculously small. "
        "[[slnc 2500]] Okay, something else. I went to the store yesterday and bought some groceries. "
        "It was a normal day. The weather was fine. I came home and made dinner. [[slnc 2000]] "
        "Now, here's the crazy part. Research shows people who track habits are forty percent more likely to succeed! "
        "That is insane. Seriously, it is the best tip I can give you. [[slnc 1500]] "
        "So remember three rules. Rule number one, start tiny. Rule number two, never miss twice. "
        "Rule number three, celebrate every win, because your brain loves rewards."
    )
    aiff = media_dir / "speech.aiff"
    subprocess.run(["say", "-o", str(aiff), script], check=True)
    out = media_dir / "talk.mp4"
    face = os.environ.get("CLIPGENIUS_TEST_FACE")  # optional photo of a face for the tracking test
    if face and Path(face).exists():
        # the face sits on the left for 30 s, then jumps to the right
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=0x2a3040:s=1920x1080:r=30",
               "-loop", "1", "-i", face, "-i", str(aiff), "-filter_complex",
               "[1:v]scale=420:420[f];[0:v][f]overlay=x='if(lt(t,30),250,1250)':y=280:shortest=1[v]",
               "-map", "[v]", "-map", "2:a"]
    else:
        cmd = ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=1920x1080:r=30", "-i", str(aiff),
               "-map", "0:v", "-map", "1:a"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(out)]
    subprocess.run(cmd, check=True)
    return out
