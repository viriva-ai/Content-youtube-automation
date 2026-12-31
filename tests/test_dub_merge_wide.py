"""31 Dec 2026: dub sentence merging, wide-frame fallback."""
import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from es import dubmerge, quality, frames


def _lines(rows):
    return [[a, b, "s1", t] for a, b, t in rows]


def test_bicycle_said_fragments_merge_into_complete_sentences():
    lines = _lines([
        (3.5, 7.0, "When I was very small, I was shocked to see a red bicycle next to a neighbor's child."),
        (8.0, 10.0, "When I tried to get the bicycle from my father, he said,"),
        (11.0, 13.0, "I am not a Tata Birla who is your father."),
        (16.0, 18.0, "I went to my mother and asked her what Tata Birla is."),
        (19.0, 20.0, "So my mother said,"),
        (21.0, 23.0, "These are people who have a lot of money."),
        (49.0, 53.0, "After quitting the business, Sandeep's father was also worried."),
        (53.0, 56.01, "Now Sandeep felt that he should do something,"),
    ])
    merged, info = dubmerge.merge_lines(lines)
    texts = [m[3] for m in merged]
    assert "When I tried to get the bicycle from my father, he said, I am not a Tata Birla who is your father." in texts
    assert "So my mother said, These are people who have a lot of money." in texts
    # merged timing is contiguous: first start .. last end
    m = next(m for m in merged if m[3].startswith("So my mother said"))
    assert (m[0], m[1]) == (19.0, 23.0)
    trimmed, dropped = dubmerge.trim_to_sentences(merged)
    assert dropped["trail"] == ["Now Sandeep felt that he should do something,"]
    checked = []
    for l in trimmed:
        t = l[3][0].upper() + l[3][1:]
        if t[-1] not in ".!?":
            t += "."
        checked.append([l[0], l[1], "s1", t])
    ok, bad = quality.english_ok(checked)
    assert ok, bad


def test_prayers_fragment_merges_through_continuation():
    lines = _lines([
        (35.28, 39.28, "She stood there like a strong pillar for those who were afraid."),
        (39.28, 43.28, "With her prayers, with her peace of mind,"),
        (43.28, 46.28, "she shared a new courage with everyone"),
        (46.28, 50.28, "and the Holy Spirit appeared in that closed room."),
        (50.28, 55.28, "Even today, when we lock ourselves in the rooms of fear,"),
        (55.28, 57.62, "when there is darkness in the future,"),
    ])
    merged, _ = dubmerge.merge_lines(lines)
    assert merged[1][3] == ("With her prayers, with her peace of mind, she shared a new courage with everyone "
                            "and the Holy Spirit appeared in that closed room.")
    assert (merged[1][0], merged[1][1]) == (39.28, 50.28)
    trimmed, dropped = dubmerge.trim_to_sentences(merged)
    assert len(dropped["trail"]) == 1
    assert trimmed[-1][3].startswith("With her prayers")


def test_check_stays_strict_on_unmerged_fragments():
    lines = _lines([
        (8.0, 10.0, "When I tried to get the bicycle from my father, he said,."),
        (19.0, 20.0, "So my mother said,."),
        (39.28, 43.28, "With her prayers, with her peace of mind,."),
        (1.0, 2.0, "A complete sentence is here."),
    ])
    ok, bad = quality.english_ok(lines)
    assert not ok and len(bad) == 3


def test_complete_sentences_are_not_merged():
    lines = _lines([(0, 2, "Her mother worked every night."), (2, 4, "And her daughter studied hard."),
                    (4, 6, "She passed the exam.")])
    merged, info = dubmerge.merge_lines(lines)
    assert len(merged) == 3 and not info["merged_groups"]


def test_window_end_finished_from_following_segment():
    lines = _lines([(0, 3, "She walked home."), (3, 5, "Then her father said,")])
    following = _lines([(5, 8, "we will manage somehow.")])
    merged, info = dubmerge.merge_lines(lines, following)
    assert merged[-1][3] == "Then her father said, we will manage somehow."
    assert merged[-1][1] == 8
    assert info["merged_groups"][0]["from_following"] == [2]


def test_leading_continuation_trimmed():
    lines = _lines([(0, 2, "and then she went to school."), (2, 5, "Her mother smiled.")])
    trimmed, dropped = dubmerge.trim_to_sentences(lines, preceding=[[0, 1, "s1", "She woke up early"]])
    assert dropped["lead"] == ["and then she went to school."]
    assert len(trimmed) == 1


def test_retranslation_only_replaces_broken_joined_text():
    groups = [{"parts": ["a b,", "c d."], "text": "a b, c d.", "start": 0, "end": 4},
              {"parts": ["x y,", "z."], "text": "x y, z ,.", "start": 4, "end": 8}]
    tr = {"language": "hi", "native": [{"start": 0, "end": 8, "text": "कुछ शब्द यहाँ पर हैं और आगे"}]}
    calls = []

    def fake(texts):
        calls.append(texts)
        return ["A clean sentence from the source." for _ in texts]
    res = dubmerge.retranslate_groups(groups, tr, 0, "hi", fake)
    assert 0 not in res and 1 in res


def test_wide_fallback_only_for_framing_failures():
    assert frames.wide_fallback_allowed({"ok": False, "reasons": ["speaker head cut off by the frame/crop in 8/11 face frames"]})
    assert frames.wide_fallback_allowed({"ok": False, "reasons": [
        "speaker head cut off by the frame/crop in 8/11 face frames",
        "two people of similar size in 9/11 frames: a vertical crop can cut out the speaker"]})
    assert not frames.wide_fallback_allowed({"ok": False, "reasons": [
        "possible burned-in subtitles (12/12 frames)", "speaker head cut off by the frame/crop in 3/12 face frames"]})
    assert not frames.wide_fallback_allowed({"ok": False, "reasons": ["tiny faces (median face height 6.2% of frame)"]})
    assert not frames.wide_fallback_allowed({"ok": False, "reasons": [
        "speaker face visible in only 2/12 sampled frames", "speaker head cut off by the frame/crop in 1/2 face frames"]})
    assert not frames.wide_fallback_allowed({"ok": True, "reasons": []})


def test_wide_geometry_fits_panel_and_keeps_full_frame():
    g = frames.wide_geometry(1920, 1080)
    assert g["scaled_w"] == 1080 and g["scaled_h"] == 608 and g["x"] == 0
    assert g["y"] >= 300 and g["y"] + g["scaled_h"] <= 1145
    p = frames.wide_geometry(608, 1080)   # portrait: fit inside the panel, nothing cropped
    assert p["scaled_h"] <= 845 and p["scaled_w"] < 1080 and p["y"] >= 300
