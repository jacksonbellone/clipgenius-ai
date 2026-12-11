"""Speaker-change and topic-change detection (lightweight, local, no models).

Speaker changes: every 0.5 s of voiced audio is summarised by MFCC means (a
classic "voice fingerprint"). A change is flagged where the 3 s before and
after a point sound clearly different compared with the rest of the video.
This is an estimate: it reliably catches switches between distinct voices
(e.g. host vs guest) but can miss similar-sounding speakers.

Topic changes: TextTiling, a standard text-segmentation method. Vocabulary in
neighbouring blocks of sentences is compared; deep dips in similarity mark
where the subject changes.
"""
from __future__ import annotations

import re
import wave
from pathlib import Path

import numpy as np

SR = 16000
HOP_S = 0.5
N_FFT = 512
N_MELS = 26
N_MFCC = 13

STOPWORDS = set("""a an the and or but so if then than that this these those it its it's is are was were be been being
i me my we our you your he him his she her they them their what which who whom whose when where why how all any both
each few more most other some such no nor not only own same too very can will just don't should now to of in on at by
for with about against between into through during before after above below from up down out off over under again
further once here there do does did doing have has had having would could also like yeah okay oh um uh really get got
going go know think mean thing things right well one two lot much even way say said see""".split())


def _mel_filters(n_mels=N_MELS, n_fft=N_FFT, sr=SR, fmin=60, fmax=7600) -> np.ndarray:
    def hz2mel(f): return 2595 * np.log10(1 + f / 700)
    def mel2hz(m): return 700 * (10 ** (m / 2595) - 1)
    mels = np.linspace(hz2mel(fmin), hz2mel(fmax), n_mels + 2)
    bins = np.floor((n_fft + 1) * mel2hz(mels) / sr).astype(int)
    fb = np.zeros((n_mels, n_fft // 2 + 1))
    for m in range(1, n_mels + 1):
        a, b, c = bins[m - 1], bins[m], bins[m + 1]
        for k in range(a, b):
            fb[m - 1, k] = (k - a) / max(1, b - a)
        for k in range(b, c):
            fb[m - 1, k] = (c - k) / max(1, c - b)
    return fb


_FB = _mel_filters()
_DCT = np.cos(np.pi / N_MELS * (np.arange(N_MELS) + 0.5)[None, :] * np.arange(N_MFCC)[:, None])
_WIN = np.hanning(N_FFT)


def _block_pitch(x: np.ndarray) -> float:
    """Median fundamental frequency (as log2 Hz) of the voiced frames in a block, or nan."""
    n, hop = 1024, 512
    if len(x) < n:
        return float("nan")
    f0s = []
    for i in range(0, len(x) - n + 1, hop):
        fr = x[i:i + n] * np.hanning(n)
        if np.sqrt(np.mean(fr ** 2)) < 0.01:
            continue
        spec = np.fft.rfft(fr, 2 * n)
        ac = np.fft.irfft(np.abs(spec) ** 2)[:n]
        if ac[0] <= 0:
            continue
        ac = ac / ac[0]
        lo, hi = SR // 400, SR // 70
        lag = lo + int(np.argmax(ac[lo:hi]))
        if ac[lag] > 0.35:
            f0s.append(SR / lag)
    if len(f0s) < 3:
        return float("nan")
    return float(np.log2(np.median(f0s)))


def voice_features(wav_path: Path, ctx=None) -> tuple[np.ndarray, np.ndarray]:
    """Per 0.5 s block (streamed): MFCC 1-12 means plus median pitch (last column, log2 Hz, nan if
    unvoiced), and the voiced fraction of each block."""
    block = int(SR * HOP_S)
    feats, voiced = [], []
    with wave.open(str(wav_path), "rb") as w:
        while True:
            raw = w.readframes(block)
            if len(raw) < 2 * N_FFT:
                break
            x = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
            n = 1 + (len(x) - N_FFT) // (N_FFT // 2)
            idx = np.arange(N_FFT)[None, :] + (N_FFT // 2) * np.arange(n)[:, None]
            frames = x[idx]
            rms = np.sqrt(np.mean(frames ** 2, axis=1) + 1e-12)
            keep = 20 * np.log10(rms) > -45
            if keep.sum() < 3:
                feats.append(np.concatenate([np.zeros(N_MFCC - 1), [np.nan]]).astype(np.float32))
                voiced.append(0.0)
            else:
                spec = np.abs(np.fft.rfft(frames[keep] * _WIN, axis=1)) ** 2
                mel = np.log(spec @ _FB.T + 1e-10)
                mfcc = mel @ _DCT.T
                feats.append(np.concatenate([mfcc[:, 1:].mean(axis=0),  # drop c0 (loudness)
                                             [_block_pitch(x)]]).astype(np.float32))
                voiced.append(float(keep.mean()))
            if ctx is not None and len(feats) % 200 == 0:
                ctx.check_cancel()
    if not feats:
        return np.zeros((0, N_MFCC), np.float32), np.zeros(0, np.float32)
    return np.stack(feats), np.array(voiced, dtype=np.float32)


def change_curve(feats: np.ndarray, voiced: np.ndarray, window_s: float = 3.0) -> np.ndarray:
    """Per-block speaker-change strength: pitch shift (semitones) + timbre shift, 0 where unknown."""
    n = len(feats)
    win = int(window_s / HOP_S)
    curve = np.zeros(n)
    if n < 2 * win + 1:
        return curve
    mf = feats[:, :-1]
    pitch = feats[:, -1]
    good = voiced > 0.3
    if good.sum() < 2 * win:
        return curve
    mu, sd = mf[good].mean(axis=0), mf[good].std(axis=0) + 1e-6
    z = (mf - mu) / sd
    for i in range(win, n - win):
        lg, rg = good[i - win:i], good[i:i + win]
        if lg.sum() < win // 2 or rg.sum() < win // 2:
            continue
        timbre = np.linalg.norm(z[i - win:i][lg].mean(axis=0) - z[i:i + win][rg].mean(axis=0)) / np.sqrt(z.shape[1])
        lp, rp = pitch[i - win:i], pitch[i:i + win]
        lp, rp = lp[~np.isnan(lp)], rp[~np.isnan(rp)]
        semis = abs(np.median(lp) - np.median(rp)) * 12 if len(lp) >= 2 and len(rp) >= 2 else 0.0
        # A pitch jump of ~3+ semitones sustained over 3 s is a strong speaker cue; timbre adds support.
        curve[i] = semis / 3.0 + max(0.0, timbre - 0.6)
    return curve


def speaker_changes(feats: np.ndarray, voiced: np.ndarray, window_s: float = 3.0, threshold: float = 1.0,
                    min_gap_s: float = 4.0) -> list[dict]:
    """Return [{t, score}] at local peaks of the change curve above `threshold`."""
    if feats.ndim != 2 or feats.shape[1] != N_MFCC:  # features from an older version: no pitch column
        return []
    curve = change_curve(feats, voiced, window_s)
    out: list[dict] = []
    for i in np.argsort(-curve):
        if curve[i] < threshold:
            break
        t = float(i * HOP_S)
        if all(abs(t - o["t"]) >= min_gap_s for o in out):
            out.append({"t": round(t, 2), "score": round(float(curve[i]), 2)})
    return sorted(out, key=lambda o: o["t"])


# ------------------------------------------------------------------- topics

def _tokens(text: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-zA-Z']+|\d+", text.lower()):
        if w in STOPWORDS or len(w) < 3:
            continue
        for suf in ("ing", "ed", "es", "s"):
            if w.endswith(suf) and len(w) - len(suf) >= 3:
                w = w[: -len(suf)]
                break
        out.append(w)
    return out


def _cos(a: dict, b: dict) -> float:
    if not a or not b:
        return 0.0
    num = sum(v * b.get(k, 0) for k, v in a.items())
    da = sum(v * v for v in a.values()) ** 0.5
    db = sum(v * v for v in b.values()) ** 0.5
    return num / (da * db) if da and db else 0.0


def topic_boundaries(sentences: list[dict], block: int = 3, min_gap_s: float = 20.0) -> list[dict]:
    """TextTiling over sentences. Returns [{t, depth, index}] at sentence starts where topics shift."""
    n = len(sentences)
    if n < 2 * block + 2:
        return []
    bags = []
    for s in sentences:
        bag: dict = {}
        for t in _tokens(s["text"]):
            bag[t] = bag.get(t, 0) + 1
        bags.append(bag)

    def merged(lo, hi):
        out: dict = {}
        for b in bags[max(0, lo):min(n, hi)]:
            for k, v in b.items():
                out[k] = out.get(k, 0) + v
        return out

    sims = [None] * n
    for i in range(1, n):
        sims[i] = _cos(merged(i - block, i), merged(i, i + block))
    depths = [0.0] * n
    for i in range(1, n):
        if sims[i] is None:
            continue
        lpeak = sims[i]
        j = i - 1
        while j >= 1 and sims[j] is not None and sims[j] >= lpeak:
            lpeak = sims[j]
            j -= 1
        rpeak = sims[i]
        j = i + 1
        while j < n and sims[j] is not None and sims[j] >= rpeak:
            rpeak = sims[j]
            j += 1
        depths[i] = (lpeak - sims[i]) + (rpeak - sims[i])
    vals = [d for d in depths[1:] if d > 0]
    if not vals:
        return []
    cutoff = max(0.25, float(np.mean(vals) + 0.5 * np.std(vals)))
    out: list[dict] = []
    for i in sorted(range(1, n), key=lambda k: -depths[k]):
        if depths[i] < cutoff:
            break
        t = sentences[i]["s"]
        if all(abs(t - o["t"]) >= min_gap_s for o in out):
            out.append({"t": round(t, 2), "depth": round(depths[i], 3), "index": i})
    return sorted(out, key=lambda o: o["t"])
