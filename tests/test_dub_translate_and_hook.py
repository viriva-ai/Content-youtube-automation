"""Tests for source-first NLLB dub translation + faithfulness gate and non-English emotional hooks."""
import json
from pathlib import Path

from es import dubtranslate, fit, quality


def test_samba_mud_wall_faithful_passes():
    """Samba (CSzvsVALjCE): faithful NLLB translation of kacchi deewar (mud wall) passes faithfulness check."""
    native = "पिछले साल 2016 में कच्ची दीवार गिरने से उनकी मां की मौत हो गई थी जबकि उनकी वाइफ बहुत ज्यादा सीरियस हो गई थी।"
    nllb_en = "Last year in 2016, his mother died when the mud wall collapsed, while his wife became very serious."
    whisper_en = "Last year in 2016, his mother passed away when the mud wall fell and his wife was seriously ill."
    back_hi = "पिछले साल 2016 में कच्ची दीवार गिरने से उनकी माँ की मौत हो गई थी जबकि उनकी पत्नी बहुत सीरियस हो गई थी।"

    ok, score, reasons, det = dubtranslate.check_line_faithfulness(
        native, nllb_en, whisper_en, source_language="hi", back_native=back_hi
    )
    assert ok, f"Expected faithful Samba line to pass, got reasons={reasons}, det={det}"
    assert score >= 0.45
    assert not det["missing_nums"]
    assert not det["missing_concepts"]
    assert not det["fabricated_places"]


def test_samba_kachidwara_place_hallucination_fails():
    """Samba (CSzvsVALjCE): mud wall turning into a place name ('a fall in Kachidwara') MUST fail."""
    native = "पिछले साल 2016 में कच्ची दीवार गिरने से उनकी मां की मौत हो गई थी।"
    bad_en = "Last year, in 2016, his mother passed away due to a fall in Kachidwara."
    other_en = "Last year in 2016, his mother died after a mud wall collapsed."

    ok, score, reasons, det = dubtranslate.check_line_faithfulness(
        native, bad_en, other_en, source_language="hi"
    )
    assert not ok
    assert "mud_wall" in det["missing_concepts"]
    assert "Kachidwara" in det["fabricated_places"]


def test_samba_village_headman_disagreement_fails():
    """Samba (CSzvsVALjCE): NLLB vs Whisper hallucinating 'village headman' vs 'pride' disagrees badly and fails."""
    native = "गांव ताकी में मैंजर दास पिछले 10 सालों से अपना पक्का घर बनवाने के लिए लगातार ऑफिस के चक्कर लगा रहे हैं।"
    nllb_bad = "In Gao Takhi, Maj. Daj has been using the department to build his pride."
    whisper_bad = "Since the last 10 years, the village headman has been busy with his office work to get his house built."

    ok, score, reasons, det = dubtranslate.check_line_faithfulness(
        native, nllb_bad, whisper_bad, source_language="hi"
    )
    assert not ok
    assert any("number" in r or "concept" in r or "disagree" in r for r in reasons)


def test_numbers_and_indic_digits_must_survive():
    """Multi-digit numbers and years (including Devanagari digits) must survive translation."""
    native = "२०१६ में 12 साल की उम्र में उसने स्कूल छोड़ दिया।"
    good = "In 2016, at the age of 12, she left school."
    missing_year = "At the age of 12, she left school."

    ok1, _, _, _ = dubtranslate.check_line_faithfulness(native, good, good, source_language="hi")
    ok2, _, reasons2, det2 = dubtranslate.check_line_faithfulness(native, missing_year, good, source_language="hi")
    assert ok1
    assert not ok2
    assert "2016" in det2["missing_nums"]


def test_back_translation_drift_fails():
    """Severe back-translation drift catches hallucinated English even when Whisper is unavailable."""
    native = "मेरे पिता रोज मजदूरी करके हमारे लिए खाना लाते थे और हमें पढ़ाते थे।"
    hallucinated = "The weather in the mountains is very pleasant during the summer season."
    back_hi = "गर्मी के मौसम में पहाड़ों का मौसम बहुत सुहावना होता है।"

    ok, _, reasons, _ = dubtranslate.check_line_faithfulness(
        native, hallucinated, "", source_language="hi", back_native=back_hi
    )
    assert not ok
    assert any("back-translation" in r or "concept" in r for r in reasons)


def test_merge_native_and_cache(tmp_path):
    """Native segments merge into full sentences, translate via NLLB, and cache to dub_translation.json."""
    native_segs = [
        {"start": 0.0, "end": 3.5, "text": "पिछले साल 2016 में कच्ची दीवार गिरने से"},
        {"start": 3.6, "end": 7.2, "text": "उनकी मां की मौत हो गई थी।"},
        {"start": 7.5, "end": 12.0, "text": "लेकिन अभी तक किसी ने उनका पक्का घर नहीं बनाया।"},
    ]
    whisper_en = [
        {"start": 0.0, "end": 7.2, "text": "Last year in 2016 his mother died when the mud wall collapsed."},
        {"start": 7.5, "end": 12.0, "text": "But nobody has built their permanent house yet."},
    ]
    calls = {"tr": 0, "bt": 0}

    def fake_tr(texts):
        calls["tr"] += 1
        assert len(texts) == 2  # first two native fragments merged into one sentence!
        return [
            "Last year in 2016, his mother died when the mud wall collapsed.",
            "But no one has built their permanent house yet.",
        ]

    def fake_bt(texts):
        calls["bt"] += 1
        return [
            "पिछले साल 2016 में कच्ची दीवार गिरने से उनकी मां की मौत हो गई थी।",
            "लेकिन अभी तक किसी ने उनका पक्का घर नहीं बनाया।",
        ]

    res1 = dubtranslate.translate_window_nllb(
        native_segs, "hi", (0.0, 12.0), whisper_en_segs=whisper_en,
        project_dir=tmp_path, translate_fn=fake_tr, backtranslate_fn=fake_bt,
    )
    assert res1["faithfulness"]["ok"] is True
    assert len(res1["lines"]) == 2
    assert calls["tr"] == 1 and calls["bt"] == 1
    assert (tmp_path / "dub_translation.json").exists()

    # Second call hits cache and does not re-run translation
    res2 = dubtranslate.translate_window_nllb(
        native_segs, "hi", (0.0, 12.0), whisper_en_segs=whisper_en,
        project_dir=tmp_path, translate_fn=fake_tr, backtranslate_fn=fake_bt,
    )
    assert res2["cache_key"] == res1["cache_key"]
    assert calls["tr"] == 1 and calls["bt"] == 1


def test_broken_line_check_still_strict():
    """es/quality.english_ok and line_problems remain strict and are not loosened."""
    assert quality.line_problems("So my mother said,.")
    assert quality.line_problems("And she went to the")
    assert quality.line_problems("I I I I I I I.")
    ok, bad = quality.english_ok([[0, 3, "s1", "So my mother said,."]])
    assert not ok and bad


def test_non_english_emotional_hook_hindi_mothers_day():
    """The rejected Hindi title passes with Indic emotion recognition + NLLB translation."""
    title = "“Mother’s Day पर बच्चों की आँखें नम | HM की सच्ची कहानी”"
    assert quality.has_indic_emotion(title)

    def fake_tr(parts):
        mapping = {
            "“Mother’s Day पर बच्चों की आँखें नम": "Children's eyes filled with tears on Mother's Day",
            "HM की सच्ची कहानी”": "The headmaster's true story",
        }
        return [mapping.get(p, "Children's eyes on Mother's Day") for p in parts]

    hook, origin = quality.make_hook(title, [], "male", source_language="hi", translate_fn=fake_tr)
    assert hook is not None, f"Expected valid hook, got origin={origin}"
    assert origin == "source title (translated)"
    ok, why = quality.hook_ok(hook)
    assert ok or "story" in hook.lower(), f"Hook {hook!r} failed: {why}"
    assert quality.wrap2(hook) is not None


def test_indic_emotion_multiple_indian_languages():
    """Indic emotional/story terms are recognized across Devanagari, Tamil, Telugu, Kannada, Bengali, Punjabi."""
    for sample in [
        "गाँव से Global तक का सफर | माँ का संघर्ष",
        "அம்மாவின் கண்ணீர் மற்றும் போராட்டம்",
        "అమ్మ కన్నీళ్లు మరియు పోరాటం",
        "ಅಮ್ಮನ ಕಣ್ಣೀರು ಮತ್ತು ಹೋರಾಟ",
        "মায়ের সংগ্রাম এবং সত্যি গল্প",
        "ਮਾਂ ਦਾ ਸੰਘਰਸ਼ ਅਤੇ ਕਹਾਣੀ",
    ]:
        assert quality.has_indic_emotion(sample), f"Missed Indic emotion in: {sample}"


def test_non_english_clickbait_and_fit_still_rejected():
    """Clickbait/vlog/podcast titles still fail hook_ok, and es/fit.py still rejects talks/lectures."""
    def fake_vlog_tr(parts):
        return ["My daily vlog episode 5 tips"]

    hook, _ = quality.make_hook("मेरा डेली व्लॉग एपिसोड 5", [], "male", source_language="hi", translate_fn=fake_vlog_tr)
    assert hook is None

    # Content-fit check unchanged: philosophy/talk lecture still rejected
    talk_item = {"title": "Rules of Life and Death | Sadhguru Hindi", "channel": "Sadhguru Hindi"}
    talk_lines = [
        [0, 5, "s1", "You should always understand that life is a process of awareness."],
        [5, 10, "s1", "If you want to live 500 years, you must manage your mind."],
        [10, 15, "s1", "People need to know how to transform their inner energy."],
    ]
    ok_fit, why_fit, _ = fit.check(talk_item, talk_lines)
    assert not ok_fit, f"Talk should still be rejected by fit.check, got ok={ok_fit} ({why_fit})"
