import pytest

from es import frames, quality


def face(x=200, y=-10, w=200, h=240, landmarks=True):
    # Right eye, left eye, nose, right mouth corner, left mouth corner.
    pts = [(x + 0.30 * w, y + 0.42 * h), (x + 0.70 * w, y + 0.42 * h),
           (x + 0.50 * w, y + 0.60 * h), (x + 0.35 * w, y + 0.78 * h),
           (x + 0.65 * w, y + 0.78 * h)]
    if landmarks is not True and landmarks is not False:
        pts = landmarks
    if landmarks is False:
        return (x, y, w, h)
    return frames.FaceBox((x, y, w, h), pts)


def check(fs, crop=None, rules=None):
    return quality.head_check([fs], 1000, 800, crop, {"max_cut_share": 0.0, **(rules or {})})


@pytest.mark.parametrize("y", [-10, 0, 30, 70])
def test_top_of_hair_cut_by_source_is_acceptable_closeup(y):
    ok, why, stats = check([face(y=y)])
    assert ok, why
    assert stats["acceptable_closeup_frames"] == 1


def test_top_of_hair_cut_by_crop_is_acceptable():
    ok, why, stats = check([face(y=180)], crop=[100, 190, 600, 500])
    assert ok, why
    assert stats["acceptable_closeup_frames"] == 1


@pytest.mark.parametrize("f", [
    face(y=-85),                 # eyes near the top: brows cut
    face(y=-120),                # eyes cut
    face(x=-20, y=-10),          # left side cut
    face(x=820, y=-10),          # right side cut
    face(y=600),                 # chin cut at bottom
    face(y=700),                 # mouth cut at bottom
])
def test_other_source_cuts_still_rejected(f):
    ok, why, _ = check([f])
    assert not ok
    assert any("head cut off" in r for r in why)


@pytest.mark.parametrize("crop", [
    [250, 150, 500, 500],        # crop splits the left side of the face
    [0, 150, 300, 500],          # crop splits the right side of the face
    [100, 300, 600, 400],        # crop cuts eyes/brows
    [100, 190, 600, 270],        # crop cuts mouth or chin
])
def test_crop_cuts_still_rejected(crop):
    ok, why, _ = check([face(y=200)], crop=crop)
    assert not ok
    assert any("head cut off" in r for r in why)


def test_brows_need_margin_even_when_eyes_are_visible():
    f = face(y=0)
    x, y, w, h = f
    pts = list(f.landmarks)
    pts[0] = (pts[0][0], 40)
    pts[1] = (pts[1][0], 40)
    g = frames.FaceBox(tuple(f), pts)
    assert not check([g])[0]


@pytest.mark.parametrize("landmarks", [False, [], [(0, 0)] * 5, [(float("nan"), 1)] * 5])
def test_missing_or_invalid_landmarks_keep_strict_rule(landmarks):
    assert not check([face(y=-10, landmarks=landmarks)])[0]


def test_two_person_split_still_rejected():
    a = face(x=100, y=-10, w=200, h=240)
    b = face(x=500, y=-10, w=200, h=240)
    ok, why, _ = check([a, b], crop=[0, 0, 1000, 800])
    assert not ok
    assert any("two people of similar size" in r for r in why)


def test_fully_visible_head_unchanged():
    ok, _, stats = check([face(y=200)])
    assert ok
    assert "acceptable_closeup_frames" not in stats


def _install_fake_detector(monkeypatch, detected):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")

    class Detector:
        def setInputSize(self, size):
            pass

        def detect(self, img):
            return None, np.array(detected, dtype=float) if detected else None

    monkeypatch.setattr(frames, "_DET", {"d": Detector()})
    return cv2, np


def yunet(x, y, w=200, h=240):
    f = face(x, y, w, h)
    return [float(x), float(y), float(w), float(h)] + [float(v) for p in f.landmarks for v in p] + [0.95]


def test_yunet_detector_keeps_landmarks():
    # Uses a separate monkeypatch context to avoid changing global state outside the test.
    with pytest.MonkeyPatch.context() as mp:
        _, np = _install_fake_detector(mp, [yunet(200, -10)])
        fs = frames.faces(np.zeros((800, 1000, 3), dtype=np.uint8))
    assert fs == [(200, -10, 200, 240)]
    assert len(fs[0].landmarks) == 5
    x, y, w, h = fs[0]
    assert (x, y, w, h) == (200, -10, 200, 240)


@pytest.mark.parametrize("layout", ["speaker_crop", "wide_full_frame"])
@pytest.mark.parametrize("kind", ["closeup", "eyes_cut", "side_cut", "chin_cut"])
def test_rendered_layout_uses_landmark_rule(monkeypatch, layout, kind):
    box = [0, 419, 1080, 608] if layout == "wide_full_frame" else None
    height = 608 if box else frames.PANEL_H
    if kind == "closeup":
        det = [yunet(400, -10)]
    elif kind == "eyes_cut":
        det = [yunet(400, -120)]
    elif kind == "side_cut":
        det = [yunet(-30, -10)]
    else:
        det = [yunet(400, height - 200)]
    cv2, np = _install_fake_detector(monkeypatch, det)
    img = np.zeros((1920, 1080, 3), dtype=np.uint8)

    class Capture:
        def __init__(self, path):
            pass
        def get(self, prop):
            return 30 if prop == cv2.CAP_PROP_FPS else 300
        def set(self, prop, value):
            return True
        def read(self):
            return True, img.copy()
        def release(self):
            pass

    monkeypatch.setattr(cv2, "VideoCapture", Capture)
    monkeypatch.setattr(frames, "text_bands", lambda *a, **k: 0)
    rep = frames.check_rendered_short("unused.mp4", layout=layout, n=4, box=box)
    assert rep["ok"] is (kind == "closeup"), rep
    if kind == "closeup":
        assert rep["head_check"]["acceptable_closeup_frames"] == 4


def test_rendered_speaker_crop_rejects_two_people(monkeypatch):
    cv2, np = _install_fake_detector(monkeypatch, [yunet(150, -10), yunet(650, -10)])
    img = np.zeros((1920, 1080, 3), dtype=np.uint8)

    class Capture:
        def __init__(self, path):
            pass
        def get(self, prop):
            return 30 if prop == cv2.CAP_PROP_FPS else 300
        def set(self, prop, value):
            return True
        def read(self):
            return True, img.copy()
        def release(self):
            pass

    monkeypatch.setattr(cv2, "VideoCapture", Capture)
    monkeypatch.setattr(frames, "text_bands", lambda *a, **k: 0)
    rep = frames.check_rendered_short("unused.mp4", layout="speaker_crop", n=4)
    assert not rep["ok"]
    assert any("two people of similar size" in r for r in rep["reasons"])
