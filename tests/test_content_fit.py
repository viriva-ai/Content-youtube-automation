"""Content-fit and faithful-commentary regression tests (30 Dec 2026, after the Sadhguru lecture was staged)."""
from es import fit, commentary

SADHGURU_ITEM = {"title": "जीवन और मृत्यु के नियम  (Rules of Life and Death) | Sadhguru Hindi", "channel": "Sadhguru Hindi"}
SADHGURU_LINES = [[i, i + 1, "s1", t] for i, t in enumerate([
    "This is our wish, but what is the full circle of life?",
    "Today the doctor is saying that if your life is 50 years, then we will make it 500 years.",
    "Definitely you will not remember what happened 400 years ago, but it does not matter.",
    "We will give you 500 years of life.",
    "Wherever you go, you will have tubes, pins and needles.",
    "But you will live 500 years.",
    "Do you know what they are saying?",
    "Some doctors are saying that now they can make an extra liver, kidney or heart using stem cells.",
    "And they can keep them ready for you if you have money.",
    "This can be done even today.",
    "It's just that one or two days ago I was talking to a doctor who was deeply connected to this.",
    "He said, look, we can prepare an extra liver for you right now.",
    "But it's just that we can't control it completely.",
])]
STORY_ITEM = {"title": "शामली की बेटी ने UPSC में मारी बाज़ी", "channel": "CCA - ChalChitra Abhiyaan"}
STORY_LINES = [[i, i + 1, "s1", t] for i, t in enumerate([
    "Many, many congratulations. Your daughter has cleared the UPSC.",
    "I'm so happy that my daughter cleared the UPSC. I'm very, very happy.",
    "I'm a farmer. I work in the fields.",
    "She did all the housework, and studied right here at home.",
    "Mostly she studied at night. She set herself a night shift, from eight in the evening to six in the morning.",
    "She just worked hard. It was her fourth attempt, and in the fourth attempt she got rank 403.",
])]


def test_lecture_is_rejected_by_content_fit():
    ok, why, d = fit.check(SADHGURU_ITEM, SADHGURU_LINES)
    assert ok is False
    assert "content fit" in why
    assert d["source_kind"] == "talk"


def test_real_life_story_passes_content_fit():
    ok, why, _ = fit.check(STORY_ITEM, STORY_LINES)
    assert ok is True, why


def test_talk_source_passes_only_if_window_narrates_real_event():
    item = {"title": "Motivational speech: my mother's struggle", "channel": "Talks"}
    assert fit.source_kind(item)[0] == "talk"
    assert fit.check(item, STORY_LINES)[0] is True
    assert fit.check(item, SADHGURU_LINES)[0] is False


def test_story_tags_removed_when_not_confirmed():
    tags = ["rules", "success story", "proud moment", "dream come true", "shorts", "true story", "real life story"]
    assert fit.filter_tags(tags, False) == ["rules", "shorts"]
    assert fit.filter_tags(tags, True) == tags


def test_commentary_skipped_for_lecture_and_faithful_for_story():
    assert commentary.generate("Rules of Life and Death", SADHGURU_LINES, project_key="s", previous={},
                               item=SADHGURU_ITEM) is None
    com = commentary.generate("A farmer's daughter cracked UPSC at home", STORY_LINES, project_key="p", previous={},
                              item=STORY_ITEM)
    assert com is not None
    window = " ".join(l[3] for l in STORY_LINES)
    assert com["faithful_excerpt"] in window
    assert "quiet courage" not in com["intro"]
    assert "someone they love" not in com["closing"]
    assert "courage" not in com["closing"]
