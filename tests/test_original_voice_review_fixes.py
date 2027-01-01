import json
from pathlib import Path

from es.render import build_subtitle_cues, cue_problems, merge_subtitle_sentences, original_timeline
from es.fit import original_voice_reject, filter_positive_tags
from es import commentary


def test_cues_do_not_overlap_and_keep_words():
    tl = [
        {"start": 0.5, "dur": 4.0, "text": "I changed my diet and my body started to heal.", "src": [10, 14]},
        {"start": 3.5, "dur": 3.0, "text": "Then I ate more vegetables every day.", "src": [13, 16]},
    ]
    cues = build_subtitle_cues(tl)
    assert cues
    for a, b in zip(cues, cues[1:]):
        assert a[1] <= b[0] + 0.001
    for c in cues:
        assert c[2].count(chr(10)) <= 1
        assert "  " not in c[2]
    assert cue_problems(cues) == []


def test_old_broken_rendered_cues_fail():
    bad = [
        [5.9, 7.0, "China,"],
        [6.5, 8.0, "TeHe wasn't just s"],
        [8.0, 9.0, "and Day if you per"],
    ]
    probs = cue_problems(bad)
    assert any("overlap" in p for p in probs)
    assert any("fragment" in p or "partial" in p for p in probs)


def test_rolling_fragments_merge_on_overlap():
    tl = [
        {"start": 0.0, "dur": 3.0, "text": "Servings of fruits and vegetables per.", "src": [1.0, 4.0]},
        {"start": 2.0, "dur": 3.0, "text": "Day if you count the tomato on your.", "src": [3.0, 6.0]},
    ]
    merged = merge_subtitle_sentences(tl)
    assert len(merged) == 1
    assert "vegetables per" in merged[0]["text"]
    assert "Day if you" in merged[0]["text"]


def test_interview_and_biography_rejected():
    lines = [[0, 1, "s1", "I was diagnosed and I changed my diet."]]
    assert original_voice_reject({"title": "Colon Cancer Survivor Story | Hallmark Home and Family Interview with Chris Wark", "channel": "chrisbeatcancer"}, lines)
    bio = [[0, 1, "s1", "He became famous and he won awards."], [1, 2, "s1", "He flew private."], [2, 3, "s1", "His brand grew."]]
    assert original_voice_reject({"title": "He Lost His Voice, And Came Back Stronger | The Sad Story of Tekno", "channel": "Prince Theophilus"}, bio)


def test_success_tags_removed_on_loss():
    tags = ["success story", "#SuccessStory", "dream come true", "real life story"]
    kept = filter_positive_tags(tags, {"title": "He Lost His Voice"}, [[0, 1, "s1", "He lost his voice."]])
    assert kept == ["real life story"]
    kept2 = filter_positive_tags(tags, {"title": "A happy reunion"}, [[0, 1, "s1", "We found each other again."]])
    assert "success story" in kept2


def test_fragment_excerpt_not_used_as_intro():
    lines = [[0, 2, "s1", "There. He wasn't just famous, he became."]]
    assert commentary._complete_sentence("There. He wasn't just famous, he became", lines) is False


def test_draft_credit_is_original_voice():
    text = Path("es/draft.py").read_text()
    assert "original voice, English subtitles" in text
    assert "English AI dub" not in text
