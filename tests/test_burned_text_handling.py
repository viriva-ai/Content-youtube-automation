"""Tests for burned-in text detection, crop-out / theme cover-band handling, and strict limits (31 Dec 2026)."""
import numpy as np
import pytest

try:
    import cv2
except ImportError:
    cv2 = None

from es import frames, render


def _make_frame_with_subtitles(H=720, W=1280, bands=((620, 665),)):
    """Synthetic frame with dark background and realistic cv2.putText burned-in subtitles in each band."""
    img = np.full((H, W, 3), 45, dtype=np.uint8)
    for (y0, y1) in bands:
        cv2.putText(
            img, "He worked hard every day for his family",
            (int(W * 0.14), y1 - 7), cv2.FONT_HERSHEY_DUPLEX, 1.1,
            (245, 245, 245), 2, cv2.LINE_AA,
        )
    return img


@pytest.mark.skipif(cv2 is None, reason="opencv not installed in minimal CI")
def test_text_band_boxes_detects_lower_subtitle():
    img = _make_frame_with_subtitles(720, 1280, bands=((620, 665),))
    boxes = frames.text_band_boxes(img, (0.55, 1.0))
    assert len(boxes) >= 1
    assert frames.text_bands(img, (0.55, 1.0)) == len(boxes)


def test_detect_text_band_safe_cover_passes(monkeypatch):
    """Lower-third burned-in text (<= 22% height, well below face) passes detect_text_band."""
    if cv2 is not None:
        img = _make_frame_with_subtitles(720, 1280, bands=((630, 675),))
    else:
        img = np.full((720, 1280, 3), 45, dtype=np.uint8)
        monkeypatch.setattr(
            frames, "text_band_boxes",
            lambda im, region=(0.6, 1.0): [] if int(im[630:675].max()) == 0 else [(180, 635, 640, 35)],
        )
    per_frame_faces = [[(540, 120, 180, 180)] for _ in range(4)]
    fr = [(float(i), img) for i in range(4)]

    tb = frames.detect_text_band(fr, per_frame_faces, crop=None)
    assert tb["ok"] is True, f"Expected safe cover band, got: {tb}"
    assert tb["cover_share"] <= frames.MAX_TEXT_COVER_SHARE
    assert tb["residual_subtitle_share"] == 0.0


def test_detect_text_band_rejects_over_22_percent(monkeypatch):
    """If covering the text bands requires > 22% of frame height, reject."""
    if cv2 is not None:
        img = _make_frame_with_subtitles(720, 1280, bands=((460, 505), (645, 690)))
    else:
        img = np.full((720, 1280, 3), 45, dtype=np.uint8)
        monkeypatch.setattr(
            frames, "text_band_boxes",
            lambda im, region=(0.6, 1.0): [(180, 465, 640, 35), (180, 650, 640, 35)],
        )
    per_frame_faces = [[(540, 80, 160, 160)] for _ in range(4)]
    fr = [(float(i), img) for i in range(4)]

    tb = frames.detect_text_band(fr, per_frame_faces, crop=None)
    assert tb["ok"] is False
    assert "22%" in tb["reason"]


def test_detect_text_band_rejects_face_overlap(monkeypatch):
    """Cover band must NEVER cover any part of a speaker's face (including chin margin)."""
    if cv2 is not None:
        img = _make_frame_with_subtitles(720, 1280, bands=((540, 585),))
    else:
        img = np.full((720, 1280, 3), 45, dtype=np.uint8)
        monkeypatch.setattr(
            frames, "text_band_boxes",
            lambda im, region=(0.6, 1.0): [(180, 545, 640, 35)],
        )
    # Face extends down to y=420+160=580 -> overlaps [540, 585]!
    per_frame_faces = [[(540, 420, 160, 160)] for _ in range(4)]
    fr = [(float(i), img) for i in range(4)]

    tb = frames.detect_text_band(fr, per_frame_faces, crop=None)
    assert tb["ok"] is False
    assert "face" in tb["reason"].lower()


def test_burned_text_only_keeps_other_gates_strict():
    """Only pure burned-in-subtitle failures qualify; tiny faces, head cut, two-person splits stay rejected."""
    assert frames.burned_text_only({"ok": False, "reasons": ["possible burned-in subtitles (12/12 frames)"]}) is True
    assert frames.burned_text_only({"ok": True, "reasons": []}) is False
    assert frames.burned_text_only({
        "ok": False,
        "reasons": ["possible burned-in subtitles (12/12 frames)", "tiny faces (median face height 6.0% of frame)"],
    }) is False
    assert frames.burned_text_only({
        "ok": False,
        "reasons": ["possible burned-in subtitles (12/12 frames)", "speaker head cut off by the frame/crop in 4/12 face frames"],
    }) is False
    assert frames.burned_text_only({
        "ok": False,
        "reasons": ["two people of similar size in 6/12 frames: a vertical crop can cut out the speaker"],
    }) is False


def test_render_text_mask_filter_theme_and_cap():
    """_text_mask_filter uses active theme color and enforces the <= 22% height cap."""
    theme = {"band": [(30, 16, 48), (18, 10, 32)]}
    flt = render._text_mask_filter({"text_mask": {"y0_frac": 0.82, "y1_frac": 0.96}}, theme, 845)
    assert "drawbox=" in flt
    assert "0x1e1030" in flt
    # Refuses > 22.5% cover share
    assert render._text_mask_filter({"text_mask": {"y0_frac": 0.60, "y1_frac": 0.95}}, theme, 845) == ""


def test_resolve_text_band_prefers_crop_out_then_cover_band(monkeypatch):
    """Order of preference: (a) crop_out when shifting crop upward passes analyze; else (b) cover_band."""
    if cv2 is not None:
        img = _make_frame_with_subtitles(720, 1280, bands=((635, 680),))
    else:
        img = np.full((720, 1280, 3), 45, dtype=np.uint8)
        monkeypatch.setattr(
            frames, "text_band_boxes",
            lambda im, region=(0.6, 1.0): [] if int(im[-85:].max()) == 0 else [(100, im.shape[0] - 80, 500, 35)],
        )
    fr = [(float(i), img) for i in range(4)]
    monkeypatch.setattr(frames, "sample", lambda *a, **kw: fr)
    monkeypatch.setattr(frames, "faces", lambda im: [(540, 100, 160, 160)])

    # Case (a): shifting crop upward (cy < 60) removes the text band and passes
    def fake_analyze_crop_ok(path, start, end, n=12, rules=None, crop=None, layout="short"):
        if crop and crop[1] < 60:
            return {"ok": True, "reasons": [], "crop": crop, "_faces": [[(540, 100, 160, 160)]] * 4}
        return {"ok": False, "reasons": ["possible burned-in subtitles (4/4 frames)"],
                "crop": crop, "_faces": [[(540, 100, 160, 160)]] * 4}

    monkeypatch.setattr(frames, "analyze", fake_analyze_crop_ok)
    res_a = frames.resolve_text_band("dummy.mp4", 0, 10, crop=[200, 110, 780], layout="short")
    assert res_a["method"] == "crop_out"
    assert res_a["text_mask"] is None
    assert res_a["crop"][1] < 60

    # Case (b): shifting crop upward fails (e.g., head cut), so it falls back to cover_band
    def fake_analyze_cover(path, start, end, n=12, rules=None, crop=None, layout="short"):
        if crop and crop[1] < 110:
            return {"ok": False, "reasons": ["speaker head cut off by the frame/crop in 4/4 face frames"],
                    "crop": crop, "_faces": [[(540, 100, 160, 160)]] * 4}
        return {"ok": False, "reasons": ["possible burned-in subtitles (4/4 frames)"],
                "crop": crop, "_faces": [[(540, 100, 160, 160)]] * 4}

    monkeypatch.setattr(frames, "analyze", fake_analyze_cover)
    res_b = frames.resolve_text_band("dummy.mp4", 0, 10, crop=[200, 110, 780], layout="short")
    assert res_b["method"] == "cover_band"
    assert res_b["text_mask"] is not None
    assert res_b["text_mask"]["cover_share"] <= frames.MAX_TEXT_COVER_SHARE
    assert res_b["report"]["ok"] is True
