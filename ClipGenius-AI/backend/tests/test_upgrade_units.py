"""Unit tests for the upgrade: word alignment, speaker/topic detection, word-safe cuts,
caption styling, safe area, keyword emphasis and DTW transcript parsing."""
import wave

import numpy as np
import pytest

from clipgenius import alignment, captions, highlights, render, segments, transcribe
from clipgenius.media import ENVELOPE_HOP


def _env(voiced_ranges, total=10.0):
    env = np.full(int(total / ENVELOPE_HOP), -60.0, dtype=np.float32)
    for a, b in voiced_ranges:
        env[int(a / ENVELOPE_HOP):int(b / ENVELOPE_HOP)] = -20.0
    return env


def test_align_snaps_late_whisper_times_to_real_onsets():
    env = _env([(1.0, 1.5), (3.0, 3.6), (3.6, 4.2)])
    words = [{"w": "one", "s": 1.18, "e": 1.6}, {"w": "two", "s": 3.2, "e": 3.7}, {"w": "three", "s": 3.75, "e": 4.3}]
    out = alignment.align_words(words, env, -38)
    assert abs(out[0]["s"] - 1.0) < 0.06
    assert abs(out[0]["e"] - 1.5) < 0.06, "word should end where the voice stops"
    assert abs(out[1]["s"] - 3.0) < 0.06
    assert all(a["e"] <= b["s"] for a, b in zip(out, out[1:])), "words must not overlap"


def test_parse_dtw_tokens_joins_subwords_and_punctuation():
    data = {"transcription": [{"offsets": {"from": 0, "to": 3000}, "tokens": [
        {"text": "[_BEG_]", "offsets": {"from": 0, "to": 0}, "t_dtw": -1},
        {"text": " Fo", "offsets": {"from": 100, "to": 300}, "t_dtw": 12},
        {"text": "xt", "offsets": {"from": 300, "to": 400}, "t_dtw": 20},
        {"text": "rot", "offsets": {"from": 400, "to": 500}, "t_dtw": 25},
        {"text": ",", "offsets": {"from": 500, "to": 520}, "t_dtw": 30},
        {"text": " golf", "offsets": {"from": 900, "to": 1200}, "t_dtw": 95},
        {"text": ".", "offsets": {"from": 1200, "to": 1220}, "t_dtw": 120},
    ]}]}
    words = transcribe.parse_whisper_full(data, 10.0, "en")
    assert [w["w"] for w in words] == ["Foxtrot,", "golf."]
    assert words[0]["s"] == pytest.approx(10.12) and words[1]["s"] == pytest.approx(10.95)


def _tone_wav(path, segments_spec, sr=16000):
    parts = []
    for f0, dur in segments_spec:
        t = np.arange(int(sr * dur)) / sr
        sig = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, 8))
        sig *= 0.6 + 0.4 * (np.sin(2 * np.pi * 3 * t) > 0)  # syllable-like amplitude pattern
        parts.append(sig)
    x = (np.concatenate(parts) / 8 * 32767 * 0.5).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes(x.tobytes())


def test_speaker_change_found_where_voice_pitch_changes(tmp_path):
    p = tmp_path / "v.wav"
    _tone_wav(p, [(120, 10), (210, 10), (120, 10)])
    feats, voiced = segments.voice_features(p)
    changes = [c["t"] for c in segments.speaker_changes(feats, voiced)]
    assert any(abs(t - 10) <= 1.0 for t in changes) and any(abs(t - 20) <= 1.0 for t in changes), changes
    q = tmp_path / "same.wav"
    _tone_wav(q, [(150, 30)])
    f2, v2 = segments.voice_features(q)
    assert segments.speaker_changes(f2, v2) == [], "one constant voice has no speaker changes"


def test_topic_boundary_between_unrelated_subjects():
    a = ["Habits start small every single morning.", "Small habits compound into big habit results.",
         "Track your habits daily and morning routines stick.", "Habit tracking keeps the morning streak alive.",
         "Never miss a habit twice in a row."]
    b = ["Bitcoin mining uses enormous electricity.", "Mining rigs and electricity costs decide bitcoin profit.",
         "Bitcoin price swings change mining profit.", "Electricity prices make bitcoin mining risky.",
         "Mining pools share bitcoin rewards."]
    sents = [{"s": i * 5.0, "e": i * 5.0 + 4.5, "text": t} for i, t in enumerate(a + b)]
    tb = segments.topic_boundaries(sents, min_gap_s=5)
    assert any(abs(x["t"] - 25.0) <= 5.0 for x in tb), tb


def test_snap_to_words_never_cuts_a_word():
    words = [{"w": "hello", "s": 1.0, "e": 1.5}, {"w": "world.", "s": 1.7, "e": 2.3}, {"w": "next", "s": 3.0, "e": 3.4}]
    s, e = highlights.snap_to_words(words, 1.2, 2.0, 10)
    assert s <= 1.0 and s > 0.5 and e >= 2.3 and e < 3.0


def test_silence_cuts_avoid_words():
    # a "silence" detected over a quiet word ending must not cut into the word
    words = [{"w": "so", "s": 1.0, "e": 2.2}, {"w": "then", "s": 3.5, "e": 4.0}]
    keep = render.keep_segments(0, 6, [[1.8, 3.4]], 0.5, True, words)
    gaps = [(a2, b1) for (a1, a2), (b1, b2) in zip(keep, keep[1:])]
    assert gaps, "a cut should still happen in the real pause"
    for a, b in gaps:
        assert a >= 2.2 and b <= 3.5, (a, b)


def test_declick_expression_fades_at_every_cut():
    expr = render._declick_expr([(0.0, 2.0), (3.0, 5.0)], 5.0)
    assert expr.count("if(") == 2  # fade out at 2.0, fade in at 3.0, none at clip edges


def test_caption_style_validation_and_overrides():
    with pytest.raises(ValueError):
        captions.validate_style({"fill": "red"})
    with pytest.raises(ValueError):
        captions.validate_style({"nonsense": 1})
    with pytest.raises(ValueError):
        captions.validate_style({"size": 500})
    tpl, st = captions.resolve("bold_pop", {"font": "georgia", "size": 150, "fill": "#112233", "upper": False})
    assert tpl.font == "georgia" and tpl.fill == "#112233" and tpl.upper is False
    assert tpl.size == int(captions.TEMPLATES["bold_pop"].size * 1.5)


@pytest.mark.parametrize("w,h", [(1080, 1920), (1080, 1080), (1920, 1080)])
@pytest.mark.parametrize("y", [0.0, 0.5, 1.0])
def test_captions_stay_inside_safe_area(w, h, y):
    r = captions.CaptionRenderer("bold_pop", w, h, "lower", {"y": y, "size": 200})
    left, right, top, bottom = captions.safe_area(w, h)
    assert r.band_y >= top * h - 1
    assert r.band_y + r.band_h <= bottom * h + 1 or r.band_y == int(top * h)
    page = captions.mark_keywords([{"w": x, "s": 0, "e": 1} for x in "THIS IS A VERY LONG CAPTION LINE".split()])
    img = r.render(page, 0)
    box = img.getbbox()
    assert box[0] >= left * w - 2 and box[2] <= right * w + 2, "text must stay inside the side margins"


def test_keyword_marks_and_phrase_breaks():
    ws = captions.mark_keywords([{"w": t, "s": i, "e": i + 0.5} for i, t in
                                 enumerate("I made $500 in 3 days, it was insane".split())])
    keys = [w["w"] for w in ws if w["key"]]
    assert "$500" in keys and "3" in keys and "insane" in keys and "I" not in keys


def test_non_latin_text_uses_unicode_font():
    r = captions.CaptionRenderer("bold_pop", 1080, 1920)
    img = r.render([{"w": "Привет", "s": 0, "e": 1}, {"w": "мир", "s": 1, "e": 2}], 0)
    assert img.getbbox() is not None
    assert captions._needs_unicode("Привет") and not captions._needs_unicode("Café")
