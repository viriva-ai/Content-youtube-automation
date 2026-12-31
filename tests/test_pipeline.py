import json, types, datetime as dt
from es import policy, score, gate, metadata, discover, rights, inserts, keywords, upload, scheduler
from es.common import load_yaml, write_json, IST

NICHE = load_yaml("niche.yaml")
SOURCES = load_yaml("sources.yaml")


def test_blocked_owner_and_title():
    assert policy.classify({"channel": "T-Series", "title": "x"}, SOURCES)[0] == "X"
    assert policy.classify({"channel": "Someone", "title": "Official Trailer"}, SOURCES)[0] == "X"
    assert policy.classify({"channel": "TEDx Talks", "title": "talk", "license": "creative_commons"}, SOURCES)[0] == "X"


def test_cc_is_tier_b_and_unknown_is_blocked():
    assert policy.classify({"channel": "Small Creator", "title": "my story", "license": "creative_commons"}, SOURCES)[0] == "B"
    assert policy.classify({"channel": "Small Creator", "title": "my story"}, SOURCES)[0] == "X"


def test_peak_window_prefers_struggle_to_turn_arc():
    segs = [{"start": i * 5.0, "end": i * 5.0 + 5, "text": "we talked about weather"} for i in range(30)]
    segs[12]["text"] = "we had no money, poverty everywhere"
    segs[14]["text"] = "today I finally bought my mother a house, I am proud"
    w = score.best_windows(segs, NICHE["lexicon"], 30, 55, top=1)[0]
    assert w["start"] <= 60 and w["end"] >= 75 and "turn" in w["cats"]


def test_rights_rejects_minors_lowres_reuploads_but_not_childhood():
    base = {"id": "x", "title": "Farmer's daughter cracks UPSC", "channel": "Small Creator", "license": "creative_commons",
            "definition": "hd", "duration": 600, "description": "", "via": "api"}
    assert rights.check(base, SOURCES, NICHE)["ok"]
    assert rights.check({**base, "description": "my childhood was hard"}, SOURCES, NICHE)["ok"]
    assert not rights.check({**base, "title": "Brave kids of the village"}, SOURCES, NICHE)["ok"]
    assert not rights.check({**base, "definition": "sd"}, SOURCES, NICHE)["ok"]
    assert not rights.check({**base, "made_for_kids": True}, SOURCES, NICHE)["ok"]
    assert not rights.check({**base, "description": "Copyright Disclaimer under section 107"}, SOURCES, NICHE)["ok"]
    assert not rights.check({**base, "license": "youtube"}, SOURCES, NICHE)["ok"]


def test_insert_rules_match_v1_and_reject_v2():
    v1 = [["a", 7.03, 9.3], ["b", 12.73, 15.3], ["c", 22.63, 24.9], ["d", 31.93, 34.2], ["e", 42.93, 44.9], ["f", 45.13, 47.4]]
    assert inserts.check(v1, 52.0) == []
    v3 = [["a", 17.8, 20.2], ["b", 23.8, 26.2], ["c", 29.6, 32], ["d", 37.6, 40], ["e", 45.2, 47.6]]
    assert inserts.check(v3, 54.2) == []
    v2 = [["t", 3.83, 9.7], ["b", 17.24, 20.54], ["p", 20.54, 23.845], ["d", 25.195, 30.364], ["x", 30.364, 34.864], ["s", 47.174, 54.489]]
    assert inserts.check(v2, 54.5)


def test_insert_planner_output_passes_rules():
    tl = [{"start": s, "dur": 3.0} for s in range(0, 52, 4)]
    plan = inserts.plan(tl, 54.0, [f"i{k}.jpg" for k in range(5)])
    assert len(plan) == 5 and inserts.check(plan, 54.0) == []


def test_gate_blocks_until_every_flag(tmp_path):
    item = {"approved": True, "reviewer": "vivek", "license_verified": True, "facts_checked": True,
            "ai_disclosure_decided": True, "tier": "B", "script": {"hook": "h"}}
    write_json(tmp_path / "review/approved/a1.json", {**item, "facts_checked": False})
    assert gate.check("a1", tmp_path)[0] is False
    write_json(tmp_path / "review/approved/a2.json", {**item, "tier": "X"})
    assert gate.check("a2", tmp_path)[0] is False
    write_json(tmp_path / "review/approved/a3.json", item)
    assert gate.check("a3", tmp_path) == (True, "ok")
    assert gate.check("missing", tmp_path)[0] is False
    write_json(tmp_path / "review/approved/a4.json", {**item, "project": "projects/a4", "no_minors_confirmed": True,
                                                      "frames_checked": True, "watched_final_render": True})
    assert gate.check("a4", tmp_path)[0] is False  # no human-approved images yet


def test_metadata_titles_short_and_disclosure(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    m = metadata.build({"channel": "Asha", "title": "t", "url": "u", "tier_reason": "CC BY",
                        "window": {"cats": ["loss", "turn"]}, "voice": {"type": "ai_stock"}})
    assert all(len(t) <= 55 for t in m["titles"]) and m["ai_disclosure"] is True
    assert "Original clip" in m["description"]


def test_keywords_tags_fit_youtube_limits():
    tg, hs = keywords.tags(["family", "struggle", "turn"], "She cleared the U P S C. UPSC rank 403 after four attempts studying at night", lw={})
    assert sum(len(t) + 1 for t in tg) <= 500 and "UPSC" in tg and hs[0] == "#Shorts" and len(hs) <= 4
    ts = keywords.titles(["struggle", "turn"], {"subject": "A farmer's daughter", "win": "cracked UPSC", "obstacle": "Fourth attempt"},
                         band=["A farmer's daughter", "cracked UPSC at home"], lw={})
    assert ts and all(len(t["title"]) <= 60 for t in ts)
    assert ts[0]["title"] == "A farmer's daughter cracked UPSC at home"  # reviewer's band wins
    assert all("{" not in t["title"] for t in keywords.titles(["turn"], {}, lw={}))  # no invented slots


def test_lexicon_word_start_matching():
    from es.score import _hits
    assert _hits("she studied at home", ["died"]) == 0 and _hits("he died young", ["died"]) == 1


def test_discover_parses_flat_search(monkeypatch, tmp_path):
    payload = {"entries": [{"id": "abc", "title": "Mother struggle story", "channel": "Small Creator",
                            "channel_id": "UC1", "duration": 600, "view_count": 10}]}
    fake = lambda *a, **k: types.SimpleNamespace(returncode=0, stdout=json.dumps(payload), stderr="")
    out = discover.search("q", 5, True, fake)
    assert out[0]["license"] == "creative_commons" and out[0]["url"].endswith("abc")


def test_upload_is_locked_by_default_and_private_only():
    ok, why = upload.status(env={})
    assert not ok and any("enabled" in w for w in why)
    assert load_yaml("schedule.yaml")["upload"]["enabled"] is False
    ok, _ = upload.status({"enabled": True, "privacy": "public"},
                          {"UPLOAD_ENABLED": "true", "YT_CLIENT_ID": "x", "YT_CLIENT_SECRET": "x", "YT_REFRESH_TOKEN": "x"})
    assert not ok
    assert upload.body_for({"title": "t", "description": "d"})["status"]["privacyStatus"] == "private"


def test_six_slots_staggered():
    cfg = load_yaml("schedule.yaml")["upload"]
    assert len(cfg["slots_ist"]) == 6 and cfg["max_per_day"] == 6
    now = dt.datetime(2026, 12, 18, 10, 40, tzinfo=IST)
    assert scheduler.current_slot(cfg["slots_ist"], now) == "10:30"
    assert scheduler.current_slot(cfg["slots_ist"], now.replace(hour=12)) is None



def test_title_terms_are_whole_words_and_hashtags():
    cc = {"channel": "Small Creator", "license": "creative_commons"}
    assert policy.classify({**cc, "title": "A strong mother's story"}, SOURCES)[0] == "B"   # 'song' must not hit 'strong'
    assert policy.classify({**cc, "title": "new song lyrical"}, SOURCES)[0] == "X"
    assert policy.classify({**cc, "title": "maa ki kahani #sudhanshujimaharaj"}, SOURCES)[0] == "X"
    assert policy.classify({"channel": "Daily Status Clips", "title": "story", "license": "creative_commons"}, SOURCES)[0] == "X"


def test_news_channels_rejected_and_off_niche_filtered():
    c = {"id": "n", "title": "Girl cracks exam, emotional story", "channel": "Mango News", "license": "creative_commons", "duration": 600}
    r = rights.check(c, SOURCES, NICHE)
    assert not r["ok"] and any("news channel" in x for x in r["reasons"])
    assert discover.off_niche({"title": "Bajaj auto rickshaw pickup problem", "pre_score": 5}, NICHE)
    assert discover.off_niche({"title": "8 Ways Emotional Abuse Hurts You", "pre_score": 5}, NICHE)
    assert discover.off_niche({"title": "Village to CMA: Nisha's real story", "pre_score": 0}, NICHE)
    assert discover.off_niche({"title": "Village to CMA: Nisha's real story", "pre_score": 6.5}, NICHE) is None


def test_gate_refuses_preview_render(tmp_path):
    proj = tmp_path / "projects" / "p"
    write_json(proj / "config.json", {"segs": [[0, 40, 0, 0, 100]], "inserts": [["a.jpg", 10, 12.4]]})
    write_json(proj / "tts" / "timeline.json", [{"i": 0, "start": 0, "dur": 2, "text": "x"}])
    write_json(proj / "images" / "review.json", {"all_human_ok": True, "images": [{"image": "a.jpg", "auto": "pass", "human_ok": True}]})
    rec = {k: True for k in gate.REQUIRED + gate.PROJECT_REQUIRED}
    rec.update(reviewer="me", tier="B", script={"hook": "h"}, project="projects/p", render={"preview": True})
    write_json(tmp_path / "review" / "approved" / "i.json", rec)
    ok, why = gate.check("i", tmp_path)
    assert not ok and "preview" in why
    rec["render"] = {"preview": False, "release": "render-i"}
    write_json(tmp_path / "review" / "approved" / "i.json", rec)
    assert gate.check("i", tmp_path)[0]


def test_handoff_refuses_failing_licence(tmp_path, monkeypatch):
    from es import handoff
    info = {"id": "v", "title": "My story", "channel": "Creator", "license": "Standard YouTube License",
            "height": 1080, "duration": 600, "webpage_url": "https://www.youtube.com/watch?v=v"}
    runner = lambda cmd, **kw: types.SimpleNamespace(returncode=0, stdout=json.dumps(info), stderr="")
    c, res = handoff.verify_license("https://www.youtube.com/watch?v=v", runner)
    assert not res["ok"]
    info["license"] = "Creative Commons Attribution license (reuse allowed)"
    c, res = handoff.verify_license("https://www.youtube.com/watch?v=v", runner)
    assert res["ok"], res


def test_discovery_queue_rotates_dedupes_and_ranks(monkeypatch, tmp_path):
    import json, shutil
    from es import discover, common
    root = tmp_path
    (root / "config").mkdir(); (root / "data" / "candidates").mkdir(parents=True)
    for f in ("niche.yaml", "sources.yaml", "pipeline.yaml"):
        shutil.copy(common.ROOT / "config" / f, root / "config" / f)
    monkeypatch.setattr(discover, "ROOT", root)
    monkeypatch.setattr(discover, "QUEUE", root / "data" / "candidates" / "discovery_queue.json")
    monkeypatch.setattr(discover, "STATE", root / "data" / "candidates" / "discovery_state.json")
    calls = []
    def fake(cmd, **k):
        calls.append(cmd[-1])
        n = len(calls)
        entries = [{"id": "same", "title": "मेरी कहानी संघर्ष इंटरव्यू", "duration": 600},
                   {"id": f"v{n}", "title": "मेरी संघर्ष कहानी इंटरव्यू", "duration": 600},
                   {"id": f"s{n}", "title": "Mother story", "duration": 30}]
        return types.SimpleNamespace(returncode=0, stdout=json.dumps({"entries": entries}), stderr="")
    monkeypatch.setenv("FELT_FLAT_BATCH", "3")
    a = discover.flat_run(today="2026-12-18", runner=fake)
    b = discover.flat_run(today="2026-12-18", runner=fake)
    q = json.loads(discover.QUEUE.read_text()); st = json.loads(discover.STATE.read_text())
    ids = [c["id"] for c in q["items"]]
    assert len(ids) == len(set(ids)) and ids.count("same") == 1
    assert not any(i.startswith("s") and i != "same" for i in ids)          # too short stays screened out
    assert st["cursor"] == 6 and st["runs"] == 2 and st["last_mode"] == "cc_upload_date"
    assert "sp=CAISAjAB" in calls[-1] and "sp=EgIwAQ%3D%3D" in calls[0]
    assert discover._rank(q["items"])[0]["indic_priority"] == 2
    assert len(a) == 4 and len(b) == 3
