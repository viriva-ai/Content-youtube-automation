"""Short-queue filter and discovery language/news ranking. No cv2/numpy required."""
from es.cadence import short_queue_blocked
from es.discover import looks_english_source, news_bulletin, story_rank_bonus, _rank


def test_long_frame_failure_does_not_block_untried_short():
    st = {"long_status": "failed", "long_stage": "frames"}
    assert short_queue_blocked(st) is False
    assert short_queue_blocked({"status": "retry", "long_status": "failed", "long_stage": "frames"}) is False
    assert short_queue_blocked({"long_status": "failed", "long_stage": "rights"}) is False


def test_failed_or_staged_short_stays_blocked():
    assert short_queue_blocked({"status": "failed", "long_status": "failed", "long_stage": "frames"}) is True
    assert short_queue_blocked({"status": "staged"}) is True
    assert short_queue_blocked({"long_status": "staged"}) is True
    assert short_queue_blocked({}) is False


def test_english_titles_are_prefiltered_but_indic_and_trusted_are_kept():
    assert looks_english_source("The inspiring story of a mother and her struggle") is True
    assert looks_english_source("मेरी कहानी संघर्ष") is False
    assert looks_english_source("meri kahani sangharsh") is False
    assert looks_english_source("The story of a village woman", "VideoVolunteers") is False
    assert looks_english_source("Life story interview", trusted=True) is False


def test_news_bulletins_are_downranked_and_first_person_stories_upranked():
    assert news_bulletin("शामली: महिला से मारपीट का वीडियो", "Local TV") is True
    assert news_bulletin("गाँव की खबर || Aaj Tak News", "Some Channel") is True
    assert news_bulletin("मेरी कहानी", "Village Stories") is False
    assert story_rank_bonus("मेरी कहानी", "Village Stories") > story_rank_bonus("शामली: खबर", "District News")
    ranked = _rank([
        {"id": "news", "title": "मुजफ्फरनगर: हादसा", "channel": "City News", "indic_priority": 2, "pre_score": 5, "first_seen": "2026-12-31"},
        {"id": "story", "title": "मेरी कहानी आपबीती", "channel": "VideoVolunteers", "indic_priority": 2, "pre_score": 1, "first_seen": "2026-12-31"},
    ])
    assert [c["id"] for c in ranked] == ["story", "news"]
