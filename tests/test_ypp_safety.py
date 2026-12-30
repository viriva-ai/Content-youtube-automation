"""YPP-safety upgrade (25 Dec 2026): single subtitle track + secondary 429, theme/track rotation, commentary,
metadata variety, Shorts-first long gate. Optional media deps are skipped cleanly on CI."""
import json, subprocess, types
import pytest


def _cp(rc, out="", err=""):
    return subprocess.CompletedProcess([], rc, out, err)


def test_best_track_prefers_original_language_and_is_single():
    from es import captions
    info = {"language": "hi", "subtitles": {}, "automatic_captions": {"hi-orig": [{}], "en": [{}], "ta-orig": [{}]}}
    assert captions.best_track(info) == ("hi-orig", "auto")
    info = {"language": "ta", "subtitles": {"ta": [{}]}, "automatic_captions": {"ta-orig": [{}], "en": [{}]}}
    assert captions.best_track(info) == ("ta", "manual")
    assert captions.best_track({"language": "kn", "subtitles": {}, "automatic_captions": {"en": [{}]}}, hint="te")[0] in (None, "en")


def test_captions_download_only_one_subtitle_track(monkeypatch):
    from es import captions
    calls = []
    info = {"language": "hi", "subtitles": {}, "automatic_captions": {"hi-orig": [{}], "en": [{}]}}
    events = {"events": [{"tStartMs": i * 1000, "dDurationMs": 900, "segs": [{"utf8": f"line {i}"}]} for i in range(10)]}

    def runner(args, timeout=300):
        calls.append(list(args))
        if "-J" in args:
            return _cp(0, json.dumps(info))
        import pathlib
        out = pathlib.Path(args[args.index("-o") + 1])
        (out.parent / "s.hi.json3").write_text(json.dumps(events))
        return _cp(0)
    res = captions.for_candidate({"id": "x", "url": "https://example.invalid/watch?v=x"}, runner=runner)
    sub_calls = [c for c in calls if "-J" not in c]
    assert len(sub_calls) == 1
    assert sub_calls[0][sub_calls[0].index("--sub-langs") + 1] == "hi-orig"
    assert res["language"] == "hi" and res["en"] == [] and res["translated_window"] is None


def test_secondary_subtitle_429_does_not_trip_cooldown(tmp_path, monkeypatch):
    from es import ytdlp
    monkeypatch.setattr(ytdlp, "COOLDOWN", tmp_path / "cd.json")
    assert ytdlp.note_result("ERROR: Unable to download video subtitles for 'en': HTTP Error 429: Too Many Requests",
                             False, secondary_subtitle=True) is False
    assert ytdlp.cooldown_left() == 0
    # a real bot check on the subtitle request still trips it
    assert ytdlp.note_result("Sign in to confirm you're not a bot", False, secondary_subtitle=True) is True
    assert ytdlp.cooldown_left() > 0
    (tmp_path / "cd.json").unlink()
    # main-page 429 still trips the cooldown
    assert ytdlp.note_result("HTTP Error 429: Too Many Requests", False) is True
    assert ytdlp.cooldown_left() > 0
    # a secondary subtitle success does not clear an existing cooldown
    ytdlp.note_result("", True, secondary_subtitle=True)
    assert ytdlp.cooldown_left() > 0


def test_theme_and_track_rotation_never_repeats_previous(tmp_path, monkeypatch):
    monkeypatch.setenv("FELT_STYLE_STATE", str(tmp_path / "style.json"))
    from es import style
    tracks = ["emotional_piano.ogg", "lovely_piano_song.ogg", "nostalgic_piano.ogg"]
    prev = None
    seen_themes = set()
    for i in range(14):
        got = style.choose(f"proj{i}", tracks)
        if prev:
            assert got["theme"] != prev["theme"]
            assert got["track"] != prev["track"]
        seen_themes.add(got["theme"])
        assert style.choose(f"proj{i}", tracks) == got      # same project -> same choice
        prev = got
    assert len(style.THEMES) >= 5 and len(seen_themes) >= 3
    before = (tmp_path / "style.json").read_text()
    style.choose("preview_only", tracks, persist=False)
    assert (tmp_path / "style.json").read_text() == before


def test_commentary_varies_and_is_short():
    from es import commentary
    lines = [[0, 3, "s1", "I'm so happy that my daughter cleared the UPSC."],
             [3, 6, "s1", "I'm a farmer. I work in the fields."],
             [6, 9, "s1", "She did all the housework, and studied right here at home."],
             [9, 12, "s1", "She just worked hard. It was her fourth attempt."]]
    a = commentary.generate("A farmer's daughter cracked UPSC at home", lines, project_key="p1", previous={})
    b = commentary.generate("A farmer's daughter cracked UPSC at home", lines, project_key="p2", previous=a)
    assert a["intro_style"] != b["intro_style"] and a["closing_style"] != b["closing_style"]
    for c in (a, b):
        assert len(c["intro"].split()) <= commentary.MAX_WORDS and len(c["closing"].split()) <= commentary.MAX_WORDS
        assert c["original_commentary"] is True


def test_metadata_variety_keeps_attribution_and_disclosure():
    from es import metadata
    item = {"title": "src", "channel": "CCA", "url": "https://example.invalid", "tier_reason": "Creative Commons BY"}
    styles_t, styles_d = set(), set()
    prev_t = prev_d = None
    for i in range(12):
        t, ts = metadata.vary_title("A farmer's daughter cracked UPSC at home", f"k{i}", prev_t)
        d, ds = metadata.description_variant(item, "A farmer's daughter cracked UPSC at home", ["#Shorts"],
                                             {"closing": "Keep going."}, f"k{i}", prev_d)
        assert ts != prev_t and ds != prev_d
        assert metadata.ATTRIB_MARK in d and metadata.DISCLOSURE in d and "CCA" in d
        assert len(t) <= 100 and t.endswith("#Shorts")
        styles_t.add(ts); styles_d.add(ds)
        prev_t, prev_d = ts, ds
    assert len(styles_t) >= 3 and len(styles_d) >= 3
    assert metadata.repeats_previous({"title": "A", "title_style": 1}, {"title": "a", "title_style": 2})
    assert not metadata.repeats_previous({"title": "A", "title_style": 1, "description_style": 1},
                                         {"title": "B", "title_style": 2, "description_style": 2})


def test_for_project_metadata_has_attribution(tmp_path, monkeypatch):
    monkeypatch.setenv("FELT_STYLE_STATE", str(tmp_path / "style.json"))
    from es import metadata
    cfg = {"title": ["A farmer's daughter", "cracked UPSC at home"], "source_meta": {"id": "zz"}}
    m = metadata.for_project(cfg, [{"text": "hello"}], {"title": "s", "channel": "c", "url": "u"}, ["family"])
    assert metadata.ATTRIB_MARK in m["description"] and metadata.DISCLOSURE in m["description"]
    assert m["containsSyntheticMedia"] is True and "title_style" in m


def test_long_gate_winning_short(tmp_path):
    from es import cadence
    up = tmp_path / "uploaded.json"
    up.write_text(json.dumps({"uploads": [{"video_id": "a", "kind": "short"}, {"video_id": "b"}]}))
    assert cadence.long_gate(up, views={"a": 241, "b": 99})["open"] is False
    g = cadence.long_gate(up, views={"a": 1000, "b": 99})
    assert g["open"] is True and g["winners"] == ["a"]

    def boom(ids):
        raise RuntimeError("offline")
    assert cadence.long_gate(up, fetch=boom)["open"] is False
    empty = tmp_path / "none.json"
    assert cadence.long_gate(empty, views={})["open"] is False


def test_schedule_is_shorts_first_and_upload_locked():
    from es.common import load_yaml
    sch = load_yaml("pipeline.yaml")["schedule"]
    assert sch["slots"] == {"20:30": "short"} and sch["max_shorts_per_day"] == 1
    assert sch["long_gate"]["min_views"] == 1000
    assert load_yaml("schedule.yaml")["upload"]["enabled"] is False


def test_caption_wrap_and_themes_render_helpers():
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    from es import render, style
    for th in style.THEMES:
        band = render.theme_band(th)
        assert band.size == (1080, 300)
        assert render.theme_vignette(th) is not None
    assert render.CAPTION_CY == 980
