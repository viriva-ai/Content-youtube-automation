import subprocess
import sys
from pathlib import Path

import pytest

from es import minors
from es.cliargs import safe_args


def hit(t, score=0.9, size=(100, 120), votes=("8-12", "25-32"), child=0.2):
    return {"t": t, "score": score, "box": [10, 10, *size], "votes": list(votes),
            "bucket": votes[0], "young_mass": child, "child_mass_max": child, "minor": True}


def test_low_confidence_and_small_faces_are_ignored_in_source():
    road_sign = hit(28.09, score=0.397, votes=("25-32", "4-6"), child=0.648)
    small = hit(30.0, size=(28, 40), votes=("8-12", "8-12"), child=0.9)
    v = minors.source_verdict([road_sign, small])
    assert v["ok"]
    assert len(v["ignored"]) == 2


def test_source_face_score_boundary():
    assert minors.SOURCE_FACE_SCORE == 0.75
    # byZMqzUeSX8: trees and the car roof at 24.64 s.
    background = hit(24.64, score=0.693, votes=("4-6", "4-6"), child=0.963)
    assert minors.source_verdict([background])["ok"]
    below = hit(1, score=0.749, votes=("8-12", "8-12"), child=0.9)
    at = hit(1, score=0.75, votes=("8-12", "8-12"), child=0.9)
    assert minors.source_verdict([below])["ok"]
    assert not minors.source_verdict([at])["ok"]
    teen = ("15-20", "25-32")
    assert not minors.source_verdict([hit(2, score=0.75), hit(3, score=0.75)])["ok"]
    assert minors.source_verdict([hit(2, votes=teen), hit(3, votes=teen)])["tier"] == "review"


def test_source_rejects_repeated_agreeing_or_strong_minor_predictions():
    single = minors.source_verdict([hit(1.0)])
    assert single["ok"] and single["tier"] == "review"
    assert not minors.source_verdict([hit(1.0), hit(2.0)])["ok"]
    agree = minors.source_verdict([hit(1.0, votes=("15-20", "8-12"))])
    assert agree["ok"] and agree["tier"] == "review"
    # Q71CMFw8CiE: one frame with a high child-bucket probability.
    assert not minors.source_verdict([hit(55.75, score=0.946, child=0.957)])["ok"]


def test_two_faces_in_the_same_frame_count_as_one_frame():
    assert minors.source_verdict([hit(1.0), hit(1.0)])["ok"]


def test_insert_is_rejected_by_any_minor_flag(tmp_path, monkeypatch):
    import json
    (tmp_path / "images").mkdir()
    (tmp_path / "images" / "img1.jpg").write_bytes(b"x")
    (tmp_path / "config.json").write_text(json.dumps({"inserts": [["img1.jpg", 1, 2]]}))
    weak = hit(0, score=0.39, size=(30, 40))
    monkeypatch.setattr(minors, "check_image", lambda path: {"ok": False, "minors": [weak], "faces": [weak]})
    res = minors.check_inserts(tmp_path)
    assert not res["ok"] and res["bad"] == ["img1.jpg"]


@pytest.mark.parametrize("args,expected", [
    (["draft", "--id", "-vmH0x4_LO0"], ["draft", "--id=-vmH0x4_LO0"]),
    (["draft", "--id", "--abc"], ["draft", "--id=--abc"]),
    (["draft", "--id", "abc123"], ["draft", "--id", "abc123"]),
    (["package", "projects/x", "--item", "-abc"], ["package", "projects/x", "--item=-abc"]),
    (["gate", "-abc"], ["gate", "--", "-abc"]),
    (["handoff", "-abc", "--skip-download"], ["handoff", "--skip-download", "--", "-abc"]),
    (["render", "projects/-abc", "--auto-checked"], ["render", "projects/-abc", "--auto-checked"]),
])
def test_safe_args(args, expected):
    assert safe_args(args) == expected
    assert safe_args(expected) == expected


@pytest.mark.parametrize("args", [
    ["draft", "--id=-does-not-exist"],
    ["draft", "--id", "-does-not-exist"],
])
def test_cli_accepts_hyphen_leading_draft_id(args):
    root = Path(__file__).resolve().parents[1]
    r = subprocess.run([sys.executable, "-m", "es", *args], cwd=root, capture_output=True, text=True, timeout=60)
    text = r.stdout + r.stderr
    assert "error: argument" not in text
    assert "-does-not-exist: not in review/pending" in text


def test_ytdlp_separates_bare_hyphen_id():
    from es import ytdlp
    assert ytdlp.cmd("-J", "-vmH0x4_LO0")[-2:] == ["--", "-vmH0x4_LO0"]
    url = "https://www.youtube.com/watch?v=-vmH0x4_LO0"
    assert ytdlp.cmd("-J", url)[-1] == url


def test_local_known_sources_and_inserts():
    root = Path(__file__).resolve().parents[1]
    if not minors.model_available():
        pytest.skip("age model is local and gitignored")
    import json
    expected = {"Q71CMFw8CiE": False, "byZMqzUeSX8": True}
    for pid, ok in expected.items():
        p = root / "projects" / pid
        src = root / "sources" / f"{pid}.mp4"
        if not src.exists() or not (p / "config.json").exists():
            pytest.skip("review source not present")
        cfg = json.loads((p / "config.json").read_text())
        segs = cfg["segs"]
        res = minors.check_source(src, min(float(s[0]) for s in segs), max(float(s[1]) for s in segs))
        assert res["ok"] is ok, (pid, res.get("reason"))
    for n in (3, 4):
        img = root / "projects" / "FtvdmkQ-GsM" / "images" / f"img{n}.jpg"
        if img.exists():
            assert not minors.check_image(img)["ok"]
