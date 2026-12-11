"""Refine word timestamps against the actual audio.

Whisper's timestamps (even with DTW) are typically 50-250 ms late and word
ends are unreliable. Captions feel "off" at that error level, so each word is
snapped to the real voice onset in the loudness envelope, and its end is set
to where the voice actually stops (bounded by the next word).
"""
from __future__ import annotations

import numpy as np

from .media import ENVELOPE_HOP

ONSET_BACK = 0.30   # how far before whisper's start we look for the real onset
ONSET_FWD = 0.12    # ... and after it
END_SILENCE = 0.12  # a word ends at the first quiet stretch at least this long
MIN_WORD = 0.08


def _voiced(env: np.ndarray, threshold_db: float) -> np.ndarray:
    # A little hysteresis below the silence threshold keeps soft consonants voiced.
    return env >= (threshold_db - 3.0)


def align_words(words: list[dict], env: np.ndarray, threshold_db: float, offset: float = 0.0,
                bias: float = 0.0) -> list[dict]:
    """Return new word dicts with refined 's'/'e'. `offset` is the time of env[0].

    `bias` is subtracted from whisper's starts first (DTW starts run ~0.1 s late).
    """
    if not len(env) or not words:
        return [dict(w) for w in words]
    voiced = _voiced(env, threshold_db)
    n = len(env)

    def idx(t: float) -> int:
        return int(round((t - offset) / ENVELOPE_HOP))

    def tm(i: int) -> float:
        return offset + i * ENVELOPE_HOP

    out = [dict(w) for w in words]
    speech = [w for w in out if not w.get("event")]
    prev_end = -1e9
    for k, w in enumerate(speech):
        s0 = w["s"] - bias
        lo, hi = max(1, idx(s0 - ONSET_BACK)), min(n - 1, idx(s0 + ONSET_FWD))
        start = s0
        # earliest silence->voice transition in the search window
        onset = None
        for i in range(lo, hi + 1):
            if voiced[i] and not voiced[i - 1]:
                onset = i
                break
        if onset is not None:
            start = tm(onset)
        elif 0 <= idx(s0) < n and not voiced[idx(s0)]:
            # whisper put the word in silence: move to the next voiced frame (within 0.4 s)
            j = idx(s0)
            limit = min(n, j + int(0.4 / ENVELOPE_HOP))
            while j < limit and not voiced[j]:
                j += 1
            if j < limit:
                start = tm(j)
        start = max(start, prev_end + 0.01)
        nxt = speech[k + 1]["s"] if k + 1 < len(speech) else start + 2.0
        # end: first quiet run after the start, never past the next word's (raw) start
        j = max(0, idx(start) + 1)
        quiet_needed = max(1, int(END_SILENCE / ENVELOPE_HOP))
        quiet = 0
        end = None
        limit = min(n, idx(min(nxt, start + 3.0)) + 1)
        while j < limit:
            if not voiced[j]:
                quiet += 1
                if quiet >= quiet_needed:
                    end = tm(j - quiet + 1)
                    break
            else:
                quiet = 0
            j += 1
        if end is None:
            end = min(nxt, max(w["e"], start + MIN_WORD))
        end = max(end, start + MIN_WORD)
        w["s"], w["e"] = round(start, 3), round(end, 3)
        prev_end = w["s"] + MIN_WORD * 0.5  # allow fast speech: only keep starts ordered
    # make ends non-overlapping with the next word's refined start
    for a, b in zip(speech, speech[1:]):
        if a["e"] > b["s"]:
            a["e"] = round(max(a["s"] + 0.04, b["s"]), 3)
    return out
