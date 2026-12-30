"""Tests for bounded yt-dlp section downloads (Task 1) and multi-language localization (Task 3)."""
import io, json, subprocess, urllib.error
from pathlib import Path
from es import ytdlp, localize


# --- Task 1: Bounded downloads & timeout handling ---

def test_ytdlp_run_timeout_kills_process_and_never_trips_cooldown(monkeypatch, tmp_path):
    monkeypatch.setattr(ytdlp, "COOLDOWN", tmp_path / "cd.json")
    monkeypatch.setattr(ytdlp, "cmd", lambda *a: ["python3", "-c", "import time; time.sleep(10)"])
    r = ytdlp.run(["dummy"], timeout=0.3)
    assert r.returncode == ytdlp.TIMEOUT_RC
    assert "timed out" in r.stderr.lower()
    assert ytdlp.cooldown_left() == 0.0
    assert not (tmp_path / "cd.json").exists()


def test_download_section_falls_back_on_section_timeout(monkeypatch, tmp_path):
    monkeypatch.setattr(ytdlp, "COOLDOWN", tmp_path / "cd.json")
    dst = tmp_path / "vid.mp4"
    calls = []

    def fake_runner(args, timeout=180):
        calls.append((args, timeout))
        if "--download-sections" in args:
            return subprocess.CompletedProcess(args, ytdlp.TIMEOUT_RC, "", "command timed out after 180s")
        # Fallback full download writes a valid >10KB file
        out_path = Path(args[args.index("-o") + 1])
        out_path.write_bytes(b"0" * 20_000)
        return subprocess.CompletedProcess(args, 0, "", "")

    def fake_ffmpeg(argv, timeout=180):
        Path(argv[-1]).write_bytes(b"1" * 15_000)
        return subprocess.CompletedProcess(argv, 0, "", "")

    ok, method, err = ytdlp.download_section(
        "https://example.invalid/watch?v=abc", 10.0, 65.0, dst,
        section_timeout=120, full_timeout=240, cut_timeout=120,
        runner=fake_runner, ffmpeg_runner=fake_ffmpeg,
    )
    assert ok is True
    assert method == "fallback_cut"
    assert dst.exists() and dst.stat().st_size == 15_000
    assert not dst.with_name("vid.full.mp4").exists()
    assert len(calls) == 2
    assert calls[0][1] == 120 and calls[1][1] == 240
    assert ytdlp.cooldown_left() == 0.0


def test_download_section_stops_immediately_on_bot_block(monkeypatch, tmp_path):
    monkeypatch.setattr(ytdlp, "COOLDOWN", tmp_path / "cd.json")
    dst = tmp_path / "vid.mp4"
    calls = []

    def fake_runner(args, timeout=180):
        calls.append(args)
        return subprocess.CompletedProcess(args, 1, "", "ERROR: Sign in to confirm you're not a bot")

    ok, method, err = ytdlp.download_section(
        "https://example.invalid/watch?v=abc", 0.0, 50.0, dst, runner=fake_runner
    )
    assert ok is False
    assert method == "cooldown"
    assert len(calls) == 1  # did not hammer YouTube with a second fallback request


# --- Task 3: Multi-language captions & localized metadata ---

def test_target_languages_priority_and_quota_cap():
    langs = localize.target_languages(source_language="ur", include_english=True, max_tracks=15)
    assert langs[0] == "en"
    assert langs[1] == "ur"
    for ind in ("hi", "ta", "te", "kn", "ml", "mr", "bn", "gu", "pa"):
        assert ind in langs
    assert len(langs) == 15  # 15 * 400 = 6000 quota units <= 10,000 daily quota


def test_build_srt_and_quality_checks():
    cues = [(0.0, 3.2, "She worked every night for her daughter."), (3.5, 7.0, "Never give up hope.")]
    srt = localize.build_srt(cues)
    assert "00:00:00,000 --> 00:00:03,200" in srt
    assert "00:00:03,500 --> 00:00:07,000" in srt

    # Good Hindi passes
    ok, _ = localize.check_translation_line(cues[0][2], "वह अपनी बेटी के लिए हर रात काम करती थी।", "hi")
    assert ok is True
    # English text left untranslated for Hindi fails
    ok, why = localize.check_translation_line(cues[0][2], cues[0][2], "hi")
    assert ok is False and "untranslated" in why
    # NLLB tag leak fails
    ok, why = localize.check_translation_line(cues[0][2], "hin_Deva वह काम करती थी", "hi")
    assert ok is False and "garbled" in why
    # Repeated-word loop fails
    ok, why = localize.check_translation_line(cues[0][2], "काम काम काम काम काम काम", "hi")
    assert ok is False and "repeated" in why


def test_generate_for_project_preserves_attribution_and_drops_bad_lang(tmp_path):
    proj = tmp_path / "proj"
    (proj / "out").mkdir(parents=True)
    (proj / "out" / "overlays.json").write_text(json.dumps({
        "captions": [[0.0, 3.0, "A mother worked every night."], [3.2, 6.5, "Her daughter graduated."]]
    }))
    en_title = "She worked every night for her daughter"
    en_desc = (
        "She worked every night for her daughter.\n\n"
        "Original video: \"Real Story\" by Creator\n"
        "https://www.youtube.com/watch?v=abc123\n"
        "Licence: Creative Commons BY (https://creativecommons.org/licenses/by/3.0/). "
        "Changes: cut, English AI voice dub, captions.\n\n"
        "The English voice is AI-generated from a translation of the original speaker.\n\n"
        "#Shorts #TrueStory"
    )

    def fake_tr(texts, lang):
        if lang == "hi":
            return ["यह एक सच्ची कहानी और अनुवाद है।" for _ in texts]
        if lang == "ta":
            return ["broken english text not tamil" for _ in texts]  # should be dropped!
        if lang == "es":
            return ["Esta es una historia real traducida." for _ in texts]
        return texts

    res = localize.generate_for_project(
        proj, en_title, en_desc, tmp_path / "caps",
        languages=["en", "hi", "ta", "es"], translate_fn=fake_tr,
    )
    assert "en" in res["captions"]
    assert "hi" in res["captions"]
    assert "es" in res["captions"]
    assert "ta" not in res["captions"]  # dropped because wrong script
    assert "ta" in res["dropped"]
    assert (tmp_path / "caps" / "hi.srt").exists()
    # Localized descriptions MUST keep original URL and CC BY licence URL
    for lang in ("hi", "es"):
        assert lang in res["localizations"]
        d = res["localizations"][lang]["description"]
        assert "https://www.youtube.com/watch?v=abc123" in d
        assert "https://creativecommons.org/licenses/by/3.0/" in d
    assert res["multi_audio_supported_by_api"] is False


def test_upload_multilingual_non_fatal_on_missing_caption_scope(tmp_path):
    srt = tmp_path / "hi.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nनमस्ते\n", encoding="utf-8")
    meta = {
        "title": "Test Story",
        "description": "Desc",
        "tags": ["story"],
        "captions": {"hi": {"file": str(srt), "name": "Hindi"}, "es": {"file": str(srt), "name": "Spanish"}},
        "localizations": {"hi": {"title": "परीक्षण कहानी", "description": "विवरण"}},
    }
    calls = []

    class FakeResp:
        def __init__(self, body): self._b = body
        def read(self): return self._b
        def __enter__(self): return self
        def __exit__(self, *a): pass

    def fake_opener(req, timeout=60):
        calls.append(req.full_url)
        if "/videos?" in req.full_url:
            return FakeResp(b'{"id":"vid1"}')
        # Simulate 403 insufficientPermissions on captions.insert
        raise urllib.error.HTTPError(
            req.full_url, 403, "Forbidden", {},
            io.BytesIO(b'{"error":{"message":"Request had insufficient authentication scopes."}}'),
        )

    summary = localize.upload_multilingual("vid1", meta, "fake_token", opener=fake_opener)
    assert summary["localizations"]["ok"] is True
    assert summary["localizations"]["count"] == 1
    assert summary["captions_uploaded"] == []
    assert len(summary["captions_failed"]) == 1  # stopped immediately after 403 insufficient scope
    assert "youtube.force-ssl" in summary.get("scope_note", "")

def test_description_variant_uses_real_newlines():
    from es import metadata
    item = {"title": "Real Story", "channel": "Creator", "url": "https://www.youtube.com/watch?v=abc123",
            "tier_reason": "Creative Commons BY"}
    for prev in (None, 0, 1, 2, 3):
        desc, _ = metadata.description_variant(item, "A mother worked every night", ["#Shorts"], {"closing": "Never give up."},
                                               "k", prev, True)
        assert chr(92) + "n" not in desc
        assert desc.count("\n") >= 5
        assert "creativecommons.org/licenses/by/3.0/" in desc


def test_sentence_grouping_and_localized_credit_block():
    chunks = [(0.2, 1.0, "This is a story about"), (1.0, 2.0, "quiet courage:"), (2.0, 4.8, "Rules of Life and Death."),
              (5.0, 5.7, "This is our"), (5.7, 6.1, "wish,")]
    g = localize.group_sentence_cues(chunks)
    assert g[0] == (0.2, 4.8, "This is a story about quiet courage: Rules of Life and Death.")
    assert g[1][2] == "This is our wish,"
    lit = "Hook\\n\\nOriginal video: \"Real Story\" by Creator\\nhttps://www.youtube.com/watch?v=abc123\\n" \
          "Licence: Creative Commons BY (https://creativecommons.org/licenses/by/3.0/). Changes: cut.\\n\\n" \
          "The English voice is AI-generated from a translation of the original speaker."
    out = localize.translate_description(lit, "hi", lambda texts, lang: ["अनुवादित पंक्ति" for _ in texts])
    assert chr(92) + "n" not in out
    assert 'Original video: "Real Story" by Creator' in out
    assert "https://creativecommons.org/licenses/by/3.0/" in out
    assert localize.split_shorts_tag("Rules of Life and Death | A Felt Story #Shorts") == ("Rules of Life and Death | A Felt Story", True)
    assert localize.clean_title("Règles \u266a Une histoire\u202c") == "Règles Une histoire"
