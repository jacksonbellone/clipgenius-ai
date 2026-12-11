"""Highlight detection and the "viral potential" estimate.

This is a transparent, local scoring model. It does not call any AI service.
It combines signals that tend to correlate with engaging short-form clips:

* hook     - does the clip open with a question, a bold claim, a number?
* energy   - is the speaker louder than their own average?
* dynamics - does loudness vary (emphasis, laughter) rather than drone?
* pace     - is speech faster than the speaker's average?
* emotion  - density of emotional / high-engagement words, '!' and laughter
* value    - informative cues (numbers, "how to", "the reason", "tip")
* complete - does the clip start and end on sentence boundaries?
* silence  - penalty for dead air

The resulting 0-100 number is an ESTIMATE of how well a clip may perform,
not a prediction or guarantee. The UI labels it that way.
"""
from __future__ import annotations

import math
import re

import numpy as np

from .media import ENVELOPE_HOP

HOOK_PHRASES = [
    "why", "how", "what if", "what happens", "secret", "nobody", "no one", "never", "stop", "mistake",
    "you need", "you should", "here's", "here is", "the truth", "the problem", "the reason", "imagine",
    "did you know", "the best", "the worst", "biggest", "most people", "everyone", "i was wrong",
    "let me tell you", "listen", "this is", "watch", "wait", "crazy", "insane",
]
EMOTION_WORDS = {
    "amazing", "awesome", "incredible", "insane", "crazy", "wild", "unbelievable", "love", "hate", "terrible",
    "horrible", "best", "worst", "shocking", "shocked", "scared", "afraid", "angry", "furious", "happy",
    "excited", "obsessed", "hilarious", "funny", "laugh", "laughing", "cried", "crying", "wow", "omg", "literally",
    "seriously", "honestly", "absolutely", "huge", "massive", "epic", "brilliant", "genius", "stupid", "ridiculous",
    "dangerous", "secret", "secrets", "mistake", "mistakes", "fail", "failed", "failure", "win", "won", "money",
    "free", "rich", "broke", "million", "billion", "dead", "died", "kill", "killed", "beautiful", "perfect",
    "disaster", "nightmare", "dream", "finally", "never", "always", "everything", "nothing", "impossible",
}
VALUE_CUES = [
    "how to", "step", "steps", "tip", "tips", "trick", "the reason", "because", "for example", "the key",
    "important", "remember", "learn", "lesson", "rule", "rules", "strategy", "framework", "first", "second",
    "third", "finally", "result", "results", "data", "research", "study", "percent", "%",
]
WEAK_STARTS = {"and", "but", "so", "because", "or", "um", "uh", "like", "then", "also", "which", "that"}

WEIGHTS = {
    "hook": 0.20, "energy": 0.11, "dynamics": 0.08, "pace": 0.08,
    "emotion": 0.15, "value": 0.10, "complete": 0.12, "natural_start": 0.08, "coherence": 0.08,
}
# Words that usually refer back to something said earlier: a clip starting with them lacks context.
DANGLING_STARTS = {"it", "it's", "that", "that's", "this", "they", "he", "she", "which", "those", "these",
                   "also", "too", "there", "them", "him", "her"}
REASON_TEXT = {
    "hook": "Strong opening hook",
    "energy": "High vocal energy",
    "dynamics": "Expressive delivery",
    "pace": "Fast, punchy pacing",
    "emotion": "Emotional / high-engagement language",
    "value": "Informative, practical content",
    "complete": "Self-contained (starts and ends cleanly)",
    "natural_start": "Starts at a natural break (new topic or speaker)",
    "coherence": "Stays on one topic",
}


def _sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-x))


def _clean(w: str) -> str:
    return re.sub(r"[^\w%']+", "", w.lower())


def build_sentences(words: list[dict], max_sentence: float = 15.0) -> list[dict]:
    """Group words into sentences using punctuation and pauses."""
    speech = [w for w in words if not w.get("event")]
    sentences: list[dict] = []
    cur: list[int] = []
    for i, w in enumerate(speech):
        cur.append(i)
        nxt = speech[i + 1] if i + 1 < len(speech) else None
        gap = (nxt["s"] - w["e"]) if nxt else 99
        ends = bool(re.search(r"[.!?…]['\"]?$", w["w"]))
        dur = w["e"] - speech[cur[0]]["s"]
        soft = bool(re.search(r"[,;:]$", w["w"])) and dur > max_sentence * 0.6
        if ends or gap > 0.8 or soft or dur > max_sentence:
            sentences.append({"i0": cur[0], "i1": cur[-1], "s": speech[cur[0]]["s"], "e": w["e"],
                              "text": " ".join(speech[k]["w"] for k in cur)})
            cur = []
    return sentences


def _window_env(env: np.ndarray, s: float, e: float) -> np.ndarray:
    a = int(s / ENVELOPE_HOP)
    b = max(a + 1, int(e / ENVELOPE_HOP))
    return env[a:b]


def score_window(text_words: list[str], first_sentence: str, s: float, e: float, env: np.ndarray,
                 stats: dict, silences: list[list[float]], ends_clean: bool, events: int = 0,
                 natural: float = 0.0, coherence: float = 1.0) -> tuple[float, dict]:
    dur = max(0.1, e - s)
    lower_first = first_sentence.lower()
    cleaned = [_clean(w) for w in text_words]
    n = max(1, len(cleaned))

    # hook
    hook = 0.0
    if "?" in first_sentence:
        hook += 0.45
    if any(re.search(r"\b" + re.escape(p) + r"\b", lower_first) for p in HOOK_PHRASES):
        hook += 0.35
    if re.search(r"\d", first_sentence):
        hook += 0.15
    if len(first_sentence.split()) <= 12:
        hook += 0.15
    if cleaned and cleaned[0] in WEAK_STARTS:
        hook -= 0.35
    hook = min(1.0, max(0.0, hook))

    # audio energy / dynamics relative to this video
    w = _window_env(env, s, e)
    voiced = w[w > stats["speech_floor"]] if len(w) else w
    if len(voiced) >= 5:
        energy = _sigmoid((float(np.mean(voiced)) - stats["mean"]) / max(1.0, stats["std"]) * 2.0)
        dynamics = _sigmoid((float(np.std(voiced)) - stats["dyn_mean"]) / max(0.5, stats["dyn_std"]))
    else:
        energy, dynamics = 0.3, 0.3

    # pace
    wps = n / dur
    pace = _sigmoid((wps - stats["wps_mean"]) / max(0.3, stats["wps_std"]) * 1.5)

    # emotion
    hits = sum(1 for c in cleaned if c in EMOTION_WORDS)
    excl = sum(1 for t in text_words if "!" in t)
    density = (hits + 1.5 * excl + 3 * events) / n * 100
    emotion = 1 - math.exp(-density / 6)

    # value
    joined = " " + " ".join(cleaned) + " "
    vhits = sum(joined.count(" " + v + " ") for v in VALUE_CUES) + sum(1 for c in cleaned if c.isdigit())
    value = 1 - math.exp(-(vhits / n * 100) / 5)

    # completeness
    complete = (0.5 if ends_clean else 0.0) + (0.5 if cleaned and cleaned[0] not in WEAK_STARTS else 0.0)
    if cleaned and cleaned[0] in DANGLING_STARTS:
        complete = max(0.0, complete - 0.3)

    # dead air
    silent = 0.0
    for a, b in silences:
        ov = min(b, e) - max(a, s)
        if ov > 0:
            silent += ov
    silence_frac = min(1.0, silent / dur)

    feats = {"hook": hook, "energy": energy, "dynamics": dynamics, "pace": pace,
             "emotion": emotion, "value": value, "complete": complete,
             "natural_start": natural, "coherence": coherence}
    raw = sum(WEIGHTS[k] * v for k, v in feats.items()) - 0.35 * silence_frac
    # map the weighted sum (typically 0.2-0.8) onto a readable 0-100 scale
    score = 100 * _sigmoid((raw - 0.45) * 6)
    feats["silence"] = silence_frac
    return round(score, 1), {k: round(v, 3) for k, v in feats.items()}


def _stats(env: np.ndarray, words: list[dict], sentences: list[dict]) -> dict:
    if len(env):
        floor = float(np.percentile(env, 30))
        voiced = env[env > floor] if np.any(env > floor) else env
        mean, std = float(np.mean(voiced)), float(np.std(voiced))
        # loudness variation over ~5 s windows
        win = int(5 / ENVELOPE_HOP)
        dyns = [float(np.std(env[i:i + win])) for i in range(0, max(1, len(env) - win), win)] or [6.0]
        dyn_mean, dyn_std = float(np.mean(dyns)), float(np.std(dyns)) or 1.0
    else:
        floor, mean, std, dyn_mean, dyn_std = -60.0, -30.0, 6.0, 6.0, 1.0
    rates = []
    for s in sentences:
        d = s["e"] - s["s"]
        if d > 1:
            rates.append((s["i1"] - s["i0"] + 1) / d)
    wps_mean = float(np.mean(rates)) if rates else 2.5
    wps_std = float(np.std(rates)) if len(rates) > 1 else 0.5
    return {"speech_floor": floor, "mean": mean, "std": std, "dyn_mean": dyn_mean, "dyn_std": dyn_std,
            "wps_mean": wps_mean, "wps_std": wps_std}


def make_title(text: str, limit: int = 60) -> str:
    text = text.strip().strip("\"'")
    first = re.split(r"(?<=[.!?])\s+", text)[0] if text else ""
    if not first:
        return "Untitled clip"
    if len(first) <= limit:
        return first
    cut = first[:limit].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + "…"


def reasons_for(feats: dict) -> list[str]:
    contrib = sorted(((WEIGHTS[k] * feats.get(k, 0), k) for k in WEIGHTS), reverse=True)
    out = [REASON_TEXT[k] for c, k in contrib[:3] if feats.get(k, 0) >= 0.5]
    if feats.get("silence", 0) > 0.25:
        out.append("Contains pauses (silence removal will tighten it)")
    return out or ["Balanced segment"]


def sentence_marks(sentences: list[dict], markers: dict | None) -> list[dict]:
    """Per sentence: is it the start of a new topic / speaker turn, and the pause before it."""
    markers = markers or {}
    topics = {m.get("index") for m in markers.get("topics", [])}
    marks = []
    for i, snt in enumerate(sentences):
        gap = snt["s"] - sentences[i - 1]["e"] if i else 99.0
        marks.append({"topic": i in topics, "speaker": False, "pause": gap})
    for sp in markers.get("speakers", []):  # attach each voice change to the nearest sentence start
        if not sentences:
            break
        j = min(range(len(sentences)), key=lambda k: abs(sentences[k]["s"] - sp["t"]))
        if abs(sentences[j]["s"] - sp["t"]) <= 2.5:
            marks[j]["speaker"] = True
    return marks


def refine_bounds(speech: list[dict], i0: int, i1: int, duration: float,
                  pre: float = 0.12, post: float = 0.35) -> tuple[float, float]:
    """Clip start/end around words i0..i1 with a little breathing room, never into a neighbouring word."""
    start = speech[i0]["s"] - pre
    if i0 > 0:
        start = max(start, speech[i0 - 1]["e"] + 0.03)
    end = speech[i1]["e"] + post
    if i1 + 1 < len(speech):
        end = min(end, speech[i1 + 1]["s"] - 0.04)
    start = max(0.0, min(start, speech[i0]["s"]))
    end = min(duration, max(end, speech[i1]["e"]))
    return round(start, 3), round(end, 3)


def snap_to_words(words: list[dict], start: float, end: float, duration: float) -> tuple[float, float]:
    """Move a user-chosen range outward so it never cuts through a word.

    A word counts as cut if the boundary falls inside it; the boundary is moved to
    just before (start) / after (end) that word, into the gap around it.
    """
    speech = [w for w in words if not w.get("event")]
    if not speech:
        return start, end
    for k, w in enumerate(speech):
        if w["s"] < start < w["e"]:
            lo = speech[k - 1]["e"] + 0.03 if k else 0.0
            start = min(max(lo, w["s"] - 0.08), w["s"])  # words may touch: never land inside one
            break
    for k, w in enumerate(speech):
        if w["s"] < end < w["e"]:
            hi = speech[k + 1]["s"] - 0.04 if k + 1 < len(speech) else duration
            end = max(min(hi, w["e"] + 0.15), w["e"])
            break
    start = max(0.0, min(start, end - 0.5))
    end = min(duration, max(end, start + 0.5))
    return round(start, 3), round(end, 3)


def find_highlights(words: list[dict], env: np.ndarray, silences: list[list[float]], duration: float,
                    num_clips: int = 5, min_len: float = 20, max_len: float = 60,
                    markers: dict | None = None) -> list[dict]:
    """Return up to num_clips non-overlapping clip candidates, best first.

    `markers` may hold {"topics": [...], "speakers": [...]} from segments.py; clips
    then prefer to start at natural breaks and to stay within one topic.
    """
    min_len = min(min_len, max(5.0, duration))
    max_len = max(min_len, min(max_len, duration))
    sentences = build_sentences(words, max_sentence=min(15.0, max_len))
    speech = [w for w in words if not w.get("event")]
    events = [w for w in words if w.get("event")]
    stats = _stats(env, words, sentences)
    markers = dict(markers or {})
    if "topics" not in markers:
        from .segments import topic_boundaries
        markers["topics"] = topic_boundaries(sentences)
    marks = sentence_marks(sentences, markers)
    candidates = []

    if len(sentences) >= 1 and sum(s["e"] - s["s"] for s in sentences) >= min_len * 0.5:
        for i in range(len(sentences)):
            for j in range(i, len(sentences)):
                s, e = sentences[i]["s"], sentences[j]["e"]
                d = e - s
                if d > max_len:
                    break
                if d < min_len:
                    continue
                toks = [w["w"] for w in speech[sentences[i]["i0"]: sentences[j]["i1"] + 1]]
                ev = sum(1 for x in events if s <= x["s"] <= e)
                ends_clean = bool(re.search(r"[.!?…]['\"]?$", toks[-1])) if toks else False
                m = marks[i]
                natural = 1.0 if (m["topic"] or m["speaker"] or i == 0) else (0.6 if m["pause"] >= 0.9 else 0.0)
                inner_topics = sum(1 for k in range(i + 1, j + 1) if marks[k]["topic"])
                coherence = 1.0 if inner_topics == 0 else (0.3 if inner_topics == 1 else 0.0)
                score, feats = score_window(toks, sentences[i]["text"], s, e, env, stats, silences, ends_clean, ev,
                                            natural, coherence)
                candidates.append({"start": s, "end": e, "score": score, "features": feats,
                                   "text": " ".join(toks), "i0": sentences[i]["i0"], "i1": sentences[j]["i1"],
                                   "speaker_start": m["speaker"], "topic_start": m["topic"]})
        method = "speech"
    else:
        # No usable speech: fall back to audio energy alone (loudest, most dynamic stretches).
        method = "audio"
        length = (min_len + max_len) / 2
        g_mean = float(np.mean(env)) if len(env) else -40.0
        g_std = max(1.0, float(np.std(env))) if len(env) else 6.0
        t = 0.0
        while t + min_len <= duration:
            s, e = t, min(duration, t + length)
            w = _window_env(env, s, e)
            if len(w):
                energy = _sigmoid((float(np.mean(w)) - g_mean) / g_std * 2)
                dynamics = _sigmoid((float(np.std(w)) - g_std) / g_std)
            else:
                energy = dynamics = 0.0
            score = round(100 * _sigmoid((0.75 * energy + 0.25 * dynamics - 0.5) * 6), 1)
            feats = {k: 0.0 for k in WEIGHTS} | {"energy": round(energy, 3), "dynamics": round(dynamics, 3),
                                                  "silence": 0.0}
            candidates.append({"start": s, "end": e, "score": score, "features": feats, "text": ""})
            t += 2.5
    candidates.sort(key=lambda c: c["score"], reverse=True)
    picked: list[dict] = []
    for c in candidates:
        if all(c["end"] + 1.0 <= p["start"] or c["start"] >= p["end"] + 1.0 for p in picked):
            picked.append(c)
        if len(picked) >= num_clips:
            break
    for c in picked:
        if "i0" in c:
            c["start"], c["end"] = refine_bounds(speech, c.pop("i0"), c.pop("i1"), duration)
        else:
            c["start"], c["end"] = round(max(0.0, c["start"]), 3), round(min(duration, c["end"]), 3)
        c["title"] = make_title(c["text"]) if c["text"] else f"Highlight at {int(c['start'] // 60)}:{int(c['start'] % 60):02d}"
        c["reasons"] = reasons_for(c["features"]) if method == "speech" else ["High audio energy (no speech detected)"]
        c["method"] = method
    return picked
