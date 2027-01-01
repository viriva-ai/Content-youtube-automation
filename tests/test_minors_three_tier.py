import pytest

from es import minors


def h(frame, votes=("15-20", "15-20"), child=0.1, score=0.9, size=120, profile=False):
    return {"t": float(frame * 4 + 1), "frame": frame, "score": score, "box": [0, 0, size, size],
            "votes": list(votes), "bucket": votes[0], "child_mass_max": child, "young_mass": child,
            "profile": profile, "minor": True}


def test_no_signal_passes():
    v = minors.source_verdict([])
    assert v["ok"] and v["tier"] == "pass" and v["review_frames"] == []


def test_only_15_to_20_is_flagged_with_timestamps():
    v = minors.source_verdict([h(0), h(1), h(2, ("15-20", "25-32"))])
    assert v["ok"] and v["tier"] == "review"
    assert [f["t"] for f in v["review_frames"]] == [1.0, 5.0, 9.0]
    assert all(f["buckets"] == ["15-20"] for f in v["review_frames"])


def test_single_frame_8_to_12_is_flagged():
    v = minors.source_verdict([h(0, ("8-12", "8-12"), 0.59), h(1), h(2)])
    assert v["ok"] and v["tier"] == "review"
    assert [f["t"] for f in v["review_frames"]] == [1.0, 5.0, 9.0]


@pytest.mark.parametrize("a,b", [("0-2", "4-6"), ("4-6", "8-12"), ("8-12", "8-12")])
def test_child_buckets_in_two_frames_auto_reject(a, b):
    v = minors.source_verdict([h(0, ("25-32", a)), h(1, (b, "15-20"))])
    assert not v["ok"] and v["tier"] == "reject"


def test_two_children_in_one_frame_count_as_one_frame():
    v = minors.source_verdict([h(0, ("8-12", "8-12")), h(0, ("4-6", "8-12"))])
    assert v["tier"] == "review"
    assert len(v["review_frames"]) == 1


def test_child_probability_threshold():
    baby = minors.source_verdict([h(0, ("8-12", "25-32"), 0.957, score=0.946)])
    assert not baby["ok"] and baby["tier"] == "reject"
    assert not minors.source_verdict([h(0, ("25-32", "15-20"), 0.6)])["ok"]
    assert minors.source_verdict([h(0, ("8-12", "25-32"), 0.599)])["tier"] == "review"


@pytest.mark.parametrize("kw", [{"score": 0.749}, {"size": 47}])
def test_weak_or_small_faces_are_ignored(kw):
    v = minors.source_verdict([h(0, ("4-6", "4-6"), 0.99, **kw), h(1, ("4-6", "4-6"), 0.99, **kw)])
    assert v["ok"] and v["tier"] == "pass"


def test_profile_signal_goes_to_hand_review():
    v = minors.source_verdict([h(0, ("8-12", "4-6"), 0.9, profile=True),
                               h(1, ("8-12", "4-6"), 0.9, profile=True)])
    assert v["ok"] and v["tier"] == "review"
    assert len(v["review_frames"]) == 2


def test_check_source_returns_review_frames(monkeypatch):
    from es import frames
    monkeypatch.setattr(minors, "model_available", lambda: True)
    monkeypatch.setattr(frames, "sample", lambda *a, **k: [(1.234, "a"), (5.0, "b")])
    monkeypatch.setattr(minors, "faces_in_image", lambda im: [{k: v for k, v in h(0).items() if k not in ("t", "frame")}] if im == "a" else [])
    r = minors.check_source("source.mp4")
    assert r["ok"] and r["tier"] == "review"
    assert r["minor_review_frames"] == [{"t": 1.23, "frame": 0, "buckets": ["15-20"]}]


def test_manifest_stays_blocked_until_every_exact_frame_is_confirmed():
    merged = minors.merge_review_frames(
        [{"t": 1.0, "buckets": ["15-20"]}],
        [{"t": 1.0, "buckets": ["8-12"]}, {"t": 5.0, "buckets": ["15-20"]}],
        src_offset=10.0, source="sources/x.mp4")
    item = minors.manifest_review_fields(merged)
    assert item["minor_review_status"] == "pending"
    assert [f["source_t"] for f in item["minor_review_frames"]] == [11.0, 15.0]
    assert item["minor_review_frames"][0]["buckets"] == ["15-20", "8-12"]
    assert minors.minor_review_blocked(item)

    item["automated_pass"] = True
    item["approved"] = True
    item["hand_reviewed"] = "2027-01-01 pass"
    assert minors.minor_review_blocked(item)

    item["minor_review_status"] = "confirmed_adults_only"
    item["minor_review_confirmed_frames"] = [1.0]
    assert minors.minor_review_blocked(item)
    item["minor_review_confirmed_frames"] = [1.0, 4.99]
    assert minors.minor_review_blocked(item)
    item["minor_review_confirmed_frames"] = [1.0, 5.0]
    assert not minors.minor_review_blocked(item)


def test_unflagged_and_legacy_manifest_items_are_not_blocked():
    assert not minors.minor_review_blocked(minors.manifest_review_fields([]))
    assert not minors.minor_review_blocked({"file": "old.mp4"})


def test_insert_with_only_15_to_20_still_fails(tmp_path, monkeypatch):
    import json
    pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    import cv2

    (tmp_path / "images").mkdir()
    cv2.imwrite(str(tmp_path / "images" / "img1.jpg"), np.zeros((64, 64, 3), dtype=np.uint8))
    (tmp_path / "config.json").write_text(json.dumps({"inserts": [["img1.jpg", 0, 2]]}))
    monkeypatch.setattr(minors, "faces_in_image", lambda im: [h(0)])
    r = minors.check_inserts(tmp_path)
    assert not r["ok"] and r["bad"] == ["img1.jpg"]
