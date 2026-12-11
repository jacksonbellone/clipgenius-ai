"""Fast unit tests for the core logic (no video processing)."""
import re

import numpy as np
import pytest

from clipgenius import captions, config, faces, highlights, render, transcribe
from clipgenius.media import ENVELOPE_HOP, detect_silences


# ------------------------------------------------------------ silence cuts

def test_detect_silences_finds_quiet_runs():
    env = np.full(200, -20.0)  # 10 s of speech
    env[40:80] = -60  # 2 s silence
    env[100:105] = -60  # 0.25 s: too short
    spans = detect_silences(env, -38, 0.6)
    assert spans == [[40 * ENVELOPE_HOP, 80 * ENVELOPE_HOP]]


def test_keep_segments_cuts_long_silences_and_keeps_padding():
    keep = render.keep_segments(10.0, 30.0, [[15.0, 18.0], [25.0, 25.3]], 0.6, True)
    # 15-18 is cut (minus padding), 25-25.3 is too short to cut
    assert len(keep) == 2
    assert keep[0][0] == 0.0
    assert abs(keep[0][1] - (5.0 + render.PAD)) < 0.04
    assert abs(keep[1][0] - (8.0 - render.PAD)) < 0.04
    assert abs(keep[1][1] - 20.0) < 0.04
    for a, b in keep:  # frame aligned
        assert abs(a * render.FPS - round(a * render.FPS)) < 1e-6
        assert abs(b * render.FPS - round(b * render.FPS)) < 1e-6


def test_keep_segments_disabled_returns_whole_clip():
    assert render.keep_segments(0, 12, [[2, 6]], 0.6, False) == [(0.0, 12.0)]


def test_map_time_skips_removed_parts():
    keep = [(0.0, 5.0), (8.0, 10.0)]
    assert render.map_time(2.0, keep) == 2.0
    assert render.map_time(6.0, keep) == 5.0  # inside a cut: snaps to the cut point
    assert render.map_time(9.0, keep) == 6.0
    assert render.output_duration(keep) == 7.0


def test_clip_words_are_remapped():
    words = [{"w": "a", "s": 11, "e": 11.5}, {"w": "b", "s": 19, "e": 19.4}, {"w": "c", "s": 40, "e": 41}]
    keep = [(0.0, 5.0), (8.0, 10.0)]
    out = render.clip_words(words, {"start": 10, "end": 20}, keep)
    assert [w["w"] for w in out] == ["a", "b"]
    assert out[0]["s"] == 1.0 and out[1]["s"] == 6.0


# ------------------------------------------------------------ face tracking

def test_crop_size_vertical_from_landscape():
    assert faces.crop_size(1920, 1080) == (608, 1080)
    cw, ch = faces.crop_size(1080, 1920)  # already vertical
    assert (cw, ch) == (1080, 1920)


def test_camera_path_holds_then_moves_once():
    samples = [{"t": i * 0.5, "cx": 0.25 if i < 20 else 0.75} for i in range(40)]
    keys = faces.camera_path(samples, 20.0)
    xs = [x for _, x in keys]
    assert xs[0] == pytest.approx(0.25)
    assert xs[-1] == pytest.approx(0.75)
    # one glide: start hold, glide start, glide end, final hold
    assert len(keys) == 4


def test_camera_path_ignores_single_frame_glitches():
    samples = [{"t": i * 0.5, "cx": 0.5} for i in range(20)]
    samples[7]["cx"] = 0.95  # false positive
    keys = faces.camera_path(samples, 10.0)
    assert all(abs(x - 0.5) < 0.01 for _, x in keys)


def test_camera_path_without_faces_is_centred():
    keys = faces.camera_path([{"t": 0, "cx": None}, {"t": 0.5, "cx": None}], 5.0)
    assert all(x == 0.5 for _, x in keys)


def test_x_expression_matches_python_interpolation():
    keys = [(0.0, 0.25), (5.0, 0.25), (5.5, 0.75), (10.0, 0.75)]
    expr = faces.x_expression(keys, 1920, 608)

    def ff_eval(t):  # evaluate the FFmpeg expression in Python
        py = expr.replace("clip(", "_clip(").replace("t", str(t))  # 't' only appears as the variable
        return eval(py, {"_clip": lambda v, lo, hi: max(lo, min(hi, v))})

    for t, cx in [(0, 0.25), (5.25, 0.5), (9, 0.75)]:
        expected = min(1920 - 608, max(0, cx * 1920 - 304))
        assert ff_eval(t) == pytest.approx(expected, abs=1.0)


# ------------------------------------------------------------ highlights

def _words(text, start=0.0, rate=0.4):
    out, t = [], start
    for w in text.split():
        out.append({"w": w, "s": round(t, 2), "e": round(t + rate * 0.8, 2)})
        t += rate
    return out


def test_build_sentences_splits_on_punctuation_and_pauses():
    words = _words("Hello there. How are you?") + _words("Long pause after", start=10)
    sents = highlights.build_sentences(words)
    assert [s["text"] for s in sents] == ["Hello there.", "How are you?", "Long pause after"]


def test_hooky_segment_scores_higher_than_bland_one():
    bland = _words("I went to the store and then I came back home and made some dinner and then I sat down. " * 3)
    hook = _words("Why do most people fail? Here is the secret nobody tells you. It is insane! "
                  "The best tip is to start tiny, because three small steps beat one huge mistake. " * 2,
                  start=bland[-1]["e"] + 2)
    words = bland + hook
    dur = words[-1]["e"] + 1
    env = np.full(int(dur / ENVELOPE_HOP), -25.0, dtype=np.float32)
    clips = highlights.find_highlights(words, env, [], dur, num_clips=2, min_len=10, max_len=40)
    assert clips, "expected at least one clip"
    assert clips[0]["start"] >= bland[-1]["e"] - 0.5, "the hook segment should rank first"
    assert 0 <= clips[0]["score"] <= 100
    assert clips[0]["reasons"]


def test_highlights_do_not_overlap():
    words = _words("This is amazing. " * 200)
    dur = words[-1]["e"] + 1
    env = np.full(int(dur / ENVELOPE_HOP), -25.0, dtype=np.float32)
    clips = highlights.find_highlights(words, env, [], dur, num_clips=6, min_len=10, max_len=20)
    spans = sorted((c["start"], c["end"]) for c in clips)
    for (a0, a1), (b0, b1) in zip(spans, spans[1:]):
        assert a1 <= b0


def test_audio_only_fallback_when_no_speech():
    dur = 120.0
    env = np.full(int(dur / ENVELOPE_HOP), -40.0, dtype=np.float32)
    env[1000:1400] = -10  # loud section at 50-70 s
    clips = highlights.find_highlights([], env, [], dur, num_clips=1, min_len=20, max_len=30)
    assert clips and clips[0]["method"] == "audio"
    assert clips[0]["start"] <= 55 and clips[0]["end"] >= 60


# ------------------------------------------------------------ captions

def test_paginate_respects_size_and_sentence_breaks():
    words = _words("one two three four. five six")
    pages = captions.paginate(words, 3)
    # a short one-word sentence ending stays with its phrase instead of flashing up alone
    assert [[w["w"] for w in p] for p in pages] == [["one", "two", "three", "four."], ["five", "six"]]
    long_tail = captions.paginate(_words("one two three fourteenth. five"), 3)
    assert [[w["w"] for w in p] for p in long_tail] == [["one", "two", "three"], ["fourteenth."], ["five"]]
    commas = captions.paginate(_words("well, honestly, this is it"), 4)
    assert [[w["w"] for w in p] for p in commas] == [["well,", "honestly,"], ["this", "is", "it"]]


@pytest.mark.parametrize("tpl", list(captions.TEMPLATES))
def test_caption_track_covers_whole_clip(tmp_path, tpl):
    words = _words("Why do most people fail at building new habits? Here is the secret.", start=0.5)
    list_path, band_y = captions.build_caption_track(words, 8.0, tpl, 1080, 1920, "lower", tmp_path)
    text = list_path.read_text()
    durations = [float(x) for x in re.findall(r"duration ([\d.]+)", text)]
    assert sum(durations) == pytest.approx(8.0, abs=0.01)
    assert all(d > 0 for d in durations)
    assert 0 < band_y < 1920
    pngs = list(tmp_path.glob("c*.png"))
    assert pngs, "caption frames should be rendered"


def test_no_words_means_no_caption_track(tmp_path):
    assert captions.build_caption_track([], 5.0, "bold_pop", 1080, 1920, "lower", tmp_path) == (None, 0)


# ------------------------------------------------------------ whisper parsing

def test_parse_whisper_json():
    data = {"transcription": [
        {"offsets": {"from": 0, "to": 100}, "text": ""},
        {"offsets": {"from": 100, "to": 400}, "text": " Hello"},
        {"offsets": {"from": 400, "to": 450}, "text": "."},
        {"offsets": {"from": 500, "to": 900}, "text": " [BLANK_AUDIO]"},
        {"offsets": {"from": 900, "to": 1500}, "text": " [Laughter]"},
        {"offsets": {"from": 1500, "to": 1800}, "text": " world"},
    ]}
    words = transcribe.parse_whisper_json(data, 10.0)
    assert [w["w"] for w in words] == ["Hello.", "[Laughter]", "world"]
    assert words[0]["s"] == 10.1
    assert words[1].get("event") is True


def test_chunk_bounds_cut_at_silences():
    bounds = transcribe._chunk_bounds(1500, [[590.0, 594.0], [1205.0, 1207.0]])
    assert bounds[0] == (0.0, 592.0)
    assert bounds[-1][1] == 1500
    assert all(b - a <= transcribe.CHUNK_SECONDS * 1.25 for a, b in bounds)


# ------------------------------------------------------------ config & files

def test_settings_validation_rejects_bad_values():
    with pytest.raises(ValueError):
        config.validate_settings({"whisper_model": "gigantic"})
    with pytest.raises(ValueError):
        config.validate_settings({"export_dir": "relative/path"})
    with pytest.raises(ValueError):
        config.validate_settings({"num_clips": 99})
    assert config.validate_settings({"num_clips": "4", "unknown": 1}) == {"num_clips": 4}


def test_english_uses_en_model():
    assert config.resolve_model_name("base", "en") == "base.en"
    assert config.resolve_model_name("base", "auto") == "base"


def test_unique_path_never_overwrites(tmp_path):
    (tmp_path / "clip.mp4").write_bytes(b"x")
    assert render.unique_path(tmp_path, "clip").name == "clip-2.mp4"
    assert render.safe_filename("Why? Do / this: now!") == "Why_Do__this_now"
