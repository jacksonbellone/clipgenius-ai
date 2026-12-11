"""Face tracking and smart 9:16 cropping.

Frames are streamed from FFmpeg as small grayscale images (480 px wide, a few
per second) and scanned with OpenCV's bundled Haar cascades: no model download
and very little CPU or memory. The detections drive a "virtual camera" that
holds still while the speaker stays roughly in frame and glides smoothly when
they move, which looks far less jittery than following every detection.
"""
from __future__ import annotations

import subprocess

import numpy as np

from .jobs import JobContext
from .media import ffmpeg_bin

ANALYSIS_WIDTH = 480
SAMPLE_FPS = 2.0

_cascades = None


def _load_cascades():
    global _cascades
    if _cascades is None:
        import cv2
        base = cv2.data.haarcascades
        _cascades = (cv2.CascadeClassifier(base + "haarcascade_frontalface_default.xml"),
                     cv2.CascadeClassifier(base + "haarcascade_profileface.xml"))
    return _cascades


def detect_faces(gray: np.ndarray) -> list[tuple[int, int, int, int]]:
    import cv2
    frontal, profile = _load_cascades()
    h, w = gray.shape
    min_size = (max(18, w // 24), max(18, w // 24))
    # Try the plain frame first; histogram equalisation helps dark footage but can
    # wash out faces on flat backgrounds, so it is only a fallback.
    for img in (gray, cv2.equalizeHist(gray)):
        faces = list(frontal.detectMultiScale(img, scaleFactor=1.1, minNeighbors=5, minSize=min_size))
        if not faces:
            faces = list(profile.detectMultiScale(img, scaleFactor=1.1, minNeighbors=5, minSize=min_size))
        if not faces:  # the profile cascade only finds faces looking one way: try the mirror image
            flipped = cv2.flip(img, 1)
            for (x, y, fw, fh) in profile.detectMultiScale(flipped, 1.1, 5, minSize=min_size):
                faces.append((w - x - fw, y, fw, fh))
        if faces:
            return [tuple(int(v) for v in f) for f in faces]
    return []


def sample_faces(ctx: JobContext | None, src: str, start: float, duration: float,
                 src_w: int, src_h: int, fps: float = SAMPLE_FPS) -> list[dict]:
    """Return [{t, cx, cy, size}] with values normalised to 0..1 (cx None if no face)."""
    aw = ANALYSIS_WIDTH
    ah = max(2, int(round(aw * src_h / src_w / 2)) * 2)
    cmd = [ffmpeg_bin(), "-hide_banner", "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{duration:.3f}",
           "-i", src, "-an", "-vf", f"fps={fps},scale={aw}:{ah},format=gray", "-f", "rawvideo", "pipe:1"]
    frame_bytes = aw * ah
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    samples = []
    prev = None
    i = 0
    try:
        while True:
            buf = proc.stdout.read(frame_bytes)
            if len(buf) < frame_bytes:
                break
            gray = np.frombuffer(buf, dtype=np.uint8).reshape(ah, aw)
            faces = detect_faces(gray)
            t = i / fps
            if faces:
                # Prefer large faces, and faces near the previous one (stick to one speaker).
                def rank(f):
                    x, y, fw, fh = f
                    cx = (x + fw / 2) / aw
                    area = fw * fh / (aw * ah)
                    stick = 0 if prev is None else abs(cx - prev) * 0.5
                    return area - stick * 0.05
                x, y, fw, fh = max(faces, key=rank)
                cx, cy = (x + fw / 2) / aw, (y + fh / 2) / ah
                prev = cx
                samples.append({"t": round(t, 3), "cx": round(cx, 4), "cy": round(cy, 4), "size": round(fw / aw, 4)})
            else:
                samples.append({"t": round(t, 3), "cx": None, "cy": None, "size": 0})
            i += 1
            if ctx:
                ctx.check_cancel()
    finally:
        if proc.poll() is None:
            proc.kill()
        proc.wait()
    return samples


def crop_size(src_w: int, src_h: int, aspect: float = 9 / 16) -> tuple[int, int]:
    """Largest crop of the given aspect (w/h) that fits the source, even-sized."""
    if src_w / src_h > aspect:
        ch = src_h
        cw = int(round(ch * aspect / 2)) * 2
    else:
        cw = src_w
        ch = int(round(cw / aspect / 2)) * 2
    return min(cw, src_w - src_w % 2), min(ch, src_h - src_h % 2)


def camera_path(samples: list[dict], duration: float, dead_zone: float = 0.07,
                move_time: float = 0.5) -> list[tuple[float, float]]:
    """Turn noisy face centres (0..1) into smooth keyframes [(t, cx)].

    The camera holds position until the face drifts outside a dead zone,
    then glides to the new position over `move_time` seconds.
    """
    xs = [s["cx"] for s in samples]
    if not any(x is not None for x in xs):
        return [(0.0, 0.5), (max(duration, 0.1), 0.5)]
    # fill gaps by holding the nearest known position
    filled = list(xs)
    last = next(x for x in xs if x is not None)
    for i, x in enumerate(filled):
        if x is None:
            filled[i] = last
        else:
            last = x
    # median filter (window 5) to drop single-frame false positives
    arr = np.array(filled, dtype=float)
    k = 2
    med = np.array([np.median(arr[max(0, i - k): i + k + 1]) for i in range(len(arr))])
    times = [s["t"] for s in samples]

    keys = [(0.0, float(med[0]))]
    cam = float(med[0])
    i = 1
    while i < len(med):
        target = float(med[i])
        if abs(target - cam) > dead_zone:
            # settle on the average position over the next second to avoid overshoot
            j = min(len(med), i + int(SAMPLE_FPS))
            target = float(np.mean(med[i:j]))
            t0 = max(times[i] - 0.1, keys[-1][0] + 0.01)
            keys.append((t0, cam))
            keys.append((t0 + move_time, target))
            cam = target
            i = j
        else:
            i += 1
    keys.append((max(duration, keys[-1][0] + 0.01), cam))
    return [(round(t, 3), round(x, 4)) for t, x in keys]


def x_expression(keys: list[tuple[float, float]], src_w: int, crop_w: int) -> str:
    """FFmpeg expression for the crop's left edge (pixels) as a function of t.

    Built as a sum of clamped linear ramps (no deep nesting), so long clips
    stay well within FFmpeg's expression limits.
    """
    span = src_w - crop_w

    def px(cx: float) -> float:
        return float(min(span, max(0.0, cx * src_w - crop_w / 2)))

    expr = f"{px(keys[0][1]):.1f}"
    for (t0, x0), (t1, x1) in zip(keys, keys[1:]):
        dx = px(x1) - px(x0)
        if abs(dx) < 0.5:
            continue
        dt = max(0.001, t1 - t0)
        expr += f"+({dx:.1f})*clip((t-{t0:.3f})/{dt:.3f},0,1)"
    return expr


def x_at(keys: list[tuple[float, float]], t: float) -> float:
    """Camera centre (0..1) at time t: used for thumbnails and the editor overlay."""
    if t <= keys[0][0]:
        return keys[0][1]
    for (t0, x0), (t1, x1) in zip(keys, keys[1:]):
        if t0 <= t <= t1:
            return x0 + (x1 - x0) * ((t - t0) / max(1e-6, t1 - t0))
    return keys[-1][1]
