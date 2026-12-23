"""Tests for the 23 Dec 2026 unblocking changes: yt-dlp JS runtime + cooldown, window selection,
line extraction, pitch tie-break, portrait crop size, relaxed framing thresholds."""
import json, subprocess, types


def test_ytdlp_cmd_enables_node_runtime():
    from es import ytdlp
    c = ytdlp.cmd("-J", "https://example.invalid")
    assert c[0] == "yt-dlp" and c[-2:] == ["-J", "https://example.invalid"]
    assert "--cookies" not in c and "--cookies-from-browser" not in c
    if "--js-runtimes" in c:
        assert c[c.index("--js-runtimes") + 1].startswith(("node", "bun"))


def test_bot_block_detection_and_cooldown(tmp_path, monkeypatch):
    from es import ytdlp
    monkeypatch.setattr(ytdlp, "COOLDOWN", tmp_path / "cd.json")
    assert ytdlp.is_bot_block("ERROR: [youtube] x: Sign in to confirm you're not a bot.")
    assert ytdlp.is_bot_block("HTTP Error 429: Too Many Requests")
    assert not ytdlp.is_bot_block("ERROR: Requested format is not available")
    assert ytdlp.cooldown_left() == 0
    assert ytdlp.note_result("Sign in to confirm you're not a bot", False) is True
    left1 = ytdlp.cooldown_left()
    assert 25 * 60 < left1 <= 30 * 60
    ytdlp.note_result("HTTP Error 429", False)
    assert ytdlp.cooldown_left() > 55 * 60          # exponential backoff
    assert json.loads((tmp_path / "cd.json").read_text())["strikes"] == 2
    ytdlp.note_result("", True)                      # a success clears the cooldown
    assert ytdlp.cooldown_left() == 0


def test_cooldown_skips_network(tmp_path, monkeypatch):
    from es import ytdlp
    monkeypatch.setattr(ytdlp, "COOLDOWN", tmp_path / "cd.json")
    ytdlp.note_result("Too Many Requests", False)
    called = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: called.append(a))
    r = ytdlp.run(["-J", "https://example.invalid"])
    assert r.returncode == 9 and not called and "cooldown" in r.stderr


def test_window_lines_keeps_segments_straddling_edges():
    from es.draft import window_lines
    en = [{"start": 8.0, "end": 12.0, "text": "starts before"},
          {"start": 12.0, "end": 20.0, "text": "inside"},
          {"start": 38.0, "end": 45.0, "text": "ends after"},
          {"start": 60.0, "end": 64.0, "text": "outside"}]
    got = window_lines(en, 10.0, 40.0)
    assert [l[3] for l in got] == ["starts before", "inside", "ends after"]
    assert got[0][0] == 9.5 and got[-1][1] == 40.5


def _niche():
    from es.common import load_yaml
    return load_yaml("niche.yaml")


def test_relaxed_window_and_density_fallback():
    from es.draft import choose_window
    n = _niche()
    # emotion term inside a 26 s stretch: too short for 30-55 s windows if the rest is silent-ish? build 26 s of speech
    segs = [{"start": 0.0, "end": 13.0, "text": "my mother worked hard"}, {"start": 13.0, "end": 26.0, "text": "we had no money"}]
    w = choose_window({"native": segs, "en": segs, "language": "hi"}, n)
    assert w and w["how"] == "lexicon_relaxed_length"
    # terms exist but only in a segment longer than every window: density fallback still needs a fitting window
    plain = [{"start": i * 10.0, "end": i * 10.0 + 10.0, "text": "and then we went there again"} for i in range(8)]
    assert choose_window({"native": plain, "en": plain, "language": "hi"}, n) is None   # no emotion term anywhere
    mixed = [dict(s) for s in plain]
    mixed[0]["end"] = 5.0
    long_seg = [{"start": 0.0, "end": 80.0, "text": "my father died and mother struggled"}] + \
        [{"start": 80.0 + i * 10.0, "end": 90.0 + i * 10.0, "text": "then we went there"} for i in range(4)]
    w2 = choose_window({"native": long_seg, "en": long_seg, "language": "hi"}, n)
    assert w2 is not None


def test_strict_window_still_preferred():
    from es.draft import choose_window
    segs = [{"start": i * 10.0, "end": i * 10.0 + 10.0, "text": t} for i, t in enumerate(
        ["my mother", "worked all night", "we had no money", "today she is proud", "and we built a home", "thank you"])]
    w = choose_window({"native": segs, "en": segs, "language": "hi"}, _niche())
    assert w["how"] == "lexicon" and 30 <= w["end"] - w["start"] <= 55


def test_pitch_borderline_only_when_clearly_leaning(monkeypatch):
    import pytest
    np = pytest.importorskip("numpy")
    from es import quality
    def fake_audio(values):
        def run(*a, **k):
            x = np.ones(8000 * 10, dtype=np.float32)
            return types.SimpleNamespace(stdout=x.tobytes(), returncode=0)
        monkeypatch.setattr(quality.subprocess, "run", run)
        monkeypatch.setattr(quality, "_f0", lambda x, sr: list(values))
    fake_audio([120] * 60 + [160] * 25 + [200] * 15)     # median borderline, mostly clearly male
    assert quality.speaker_gender("x", 0, 10)[0] == "male"
    fake_audio([120] * 45 + [160] * 10 + [200] * 45)     # mixed speakers: stays unsure
    assert quality.speaker_gender("x", 0, 10)[0] == "unsure"
    fake_audio([210] * 70 + [160] * 20 + [120] * 10)
    assert quality.speaker_gender("x", 0, 10)[0] == "female"
    fake_audio([120] * 80 + [200] * 20)                  # clear male unchanged
    assert quality.speaker_gender("x", 0, 10)[0] == "male"


def test_portrait_crop_uses_full_width():
    from es.frames import crop_size
    assert crop_size(1920, 1080) == (1170, 915)
    cw, ch = crop_size(360, 640)
    assert cw == 360 and abs(ch - round(360 * 610 / 780)) <= 1
    cw, ch = crop_size(608, 1080)
    assert cw == 608


def test_framing_thresholds_slightly_relaxed_only():
    from es.common import load_yaml
    r = load_yaml("sources.yaml")["rights"]
    assert r["min_face_h"] == 0.08 and r["min_face_share"] == 0.33
    assert r["head_check"] == {"max_cut_share": 0.3, "max_two_person_share": 0.45}
    assert r["max_subtitle_share"] == 0.5          # burned-in subtitle check unchanged
    assert r["min_height"] == 720


def test_caption_track_choice():
    from es.captions import pick_tracks
    assert pick_tracks({"language": "hi", "subtitles": {}, "automatic_captions": {"hi-orig": [], "en": []}})[:2] == ("hi", "auto")
    assert pick_tracks({"language": "ta", "subtitles": {"ta": []}, "automatic_captions": {}})[:2] == ("ta", "manual")
    assert pick_tracks({"language": "en", "subtitles": {}, "automatic_captions": {"en-orig": []}})[0] == "en"
    assert pick_tracks({"language": None, "subtitles": {}, "automatic_captions": {}})[0] is None
