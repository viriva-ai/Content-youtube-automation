"""Original voice + English subtitles, and English sources allowed. No cv2 required."""
from es.dubtranslate import keep_faithful_subtitles
from es.discover import _screen, news_bulletin
from es.common import load_yaml
from es.render import original_timeline


def test_bad_subtitle_line_can_be_dropped_when_coverage_stays_high():
    lines = [
        [0.0, 8.0, "s1", "My mother worked in the fields."],
        [8.0, 16.0, "s1", "She paid for my school."],
        [16.0, 18.0, "s1", "Bad line."],
        [18.0, 26.0, "s1", "I became a teacher."],
        [26.0, 34.0, "s1", "I still remember her hands."],
    ]
    per = [{"index": i, "ok": i != 2} for i in range(5)]
    ok, kept, info = keep_faithful_subtitles(lines, per, (0.0, 34.0))
    assert ok
    assert info["dropped"] == 1
    assert all(l[3] != "Bad line." for l in kept)
    assert info["coverage"] >= 0.80


def test_too_many_bad_subtitle_lines_still_fail():
    lines = [
        [0.0, 4.0, "s1", "One good line here."],
        [4.0, 14.0, "s1", "Bad one."],
        [14.0, 24.0, "s1", "Bad two."],
        [24.0, 30.0, "s1", "Another good line."],
    ]
    per = [{"index": 0, "ok": True}, {"index": 1, "ok": False}, {"index": 2, "ok": False}, {"index": 3, "ok": True}]
    ok, kept, info = keep_faithful_subtitles(lines, per, (0.0, 30.0))
    assert not ok
    assert info["coverage"] < 0.80


def test_english_first_person_title_is_not_rejected_by_discovery_screen():
    niche = load_yaml("niche.yaml")
    sources = load_yaml("sources.yaml")
    c = {"id": "en1", "title": "My struggle story: how my mother raised me", "duration": 300, "channel": "Life Stories"}
    reason = _screen(c, niche, sources)
    assert reason != "english-language source"


def test_news_bulletin_is_still_detected():
    assert news_bulletin("शामली: महिला से मारपीट", "District News")


def test_original_timeline_uses_source_line_times():
    C = {"lines": [[4.0, 7.5, "s1", "My mother worked hard."], [8.0, 11.0, "s1", "She never gave up."]]}
    offs = [(4.0, 12.0, 0.0)]
    tl = original_timeline(C, offs)
    assert tl[0]["start"] == 0.0
    assert tl[0]["dur"] == 3.5
    assert tl[1]["text"] == "She never gave up."
