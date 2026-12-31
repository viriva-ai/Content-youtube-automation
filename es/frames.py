"""Frame-level checks on a downloaded source (OpenCV, CPU only).

- tiny faces: median height of the largest detected face, as a fraction of frame height
- burned-in subtitles: share of sampled frames with wide text-like bands in the lower 40%
- auto_crop: a v1-style speaker crop (1170x915 on a 1920x1080 source) centred on the face
These are heuristics (YuNet face detector + morphology). They reject obvious failures; the human gate still
looks at the review sheet."""
import statistics, subprocess


def _cv():
    import cv2
    return cv2


def probe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                          "stream=width,height:format=duration", "-of", "csv=p=0:s=x", str(path)],
                         capture_output=True, text=True).stdout.split()
    w, h = (int(x) for x in out[0].split("x")[:2])
    return w, h, float(out[-1])


def sample(path, start=None, end=None, n=12):
    cv2 = _cv()
    w, h, dur = probe(path)
    a, b = (start or 0.0), (end or dur)
    cap = cv2.VideoCapture(str(path))
    frames = []
    for k in range(n):
        t = a + (b - a) * (k + 0.5) / n
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, fr = cap.read()
        if ok:
            frames.append((t, fr))
    cap.release()
    return frames


YUNET_URL = "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/face_detection_yunet_2023mar.onnx"
_DET = {}


def _model():
    import os, pathlib, urllib.request
    p = pathlib.Path(os.environ.get("FACE_MODEL", pathlib.Path(__file__).resolve().parent.parent / "models" / "face_detection_yunet_2023mar.onnx"))
    if not p.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(YUNET_URL, p)
    return str(p)


def faces(img, min_score=0.75):
    """YuNet face boxes (x, y, w, h). The box covers brow-to-chin, not hair."""
    cv2 = _cv()
    h, w = img.shape[:2]
    if "d" not in _DET:
        _DET["d"] = cv2.FaceDetectorYN.create(_model(), "", (w, h), min_score, 0.3, 5000)
    det = _DET["d"]
    det.setInputSize((w, h))
    _, res = det.detect(img)
    m = max(16, int(min(h, w) * 0.03))
    out = []
    for f in (res if res is not None else []):
        x, y, fw, fh = (int(round(v)) for v in f[:4])
        if fh >= m:
            out.append((x, y, fw, fh))
    return out


def text_bands(img, region=(0.6, 1.0)):
    """Count wide, short, high-contrast horizontal bands (how burned-in captions look)."""
    cv2 = _cv()
    H, W = img.shape[:2]
    y0, y1 = int(H * region[0]), int(H * region[1])
    g = cv2.cvtColor(img[y0:y1], cv2.COLOR_BGR2GRAY)
    grad = cv2.morphologyEx(g, cv2.MORPH_GRADIENT, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))
    _, bw = cv2.threshold(grad, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    bw = cv2.morphologyEx(bw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (max(9, W // 60), 3)))
    cnts, _ = cv2.findContours(bw, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    n = 0
    for c in cnts:
        x, y, w, h = cv2.boundingRect(c)
        if w > 0.22 * W and 0.025 * H < h < 0.11 * H and w / h > 6:
            roi = bw[y:y + h, x:x + w]
            if 0.25 < (roi > 0).mean() < 0.85:
                n += 1
    return n


def analyze(path, start=None, end=None, n=12, rules=None, crop=None, layout="short"):
    """crop=[cx, cy, cw] limits the subtitle check to the part we actually show (v1 panel).
    layout "short": vertical panel crop (head check inside the crop); "long": full 16:9 frame."""
    from .quality import head_check
    rules = rules or {}
    fr = sample(path, start, end, n)
    H = fr[0][1].shape[0] if fr else 1
    W = fr[0][1].shape[1] if fr else 1
    face_h, with_face, subs, per_frame = [], 0, 0, []
    for _, img in fr:
        fs = faces(img)
        per_frame.append(fs)
        if fs:
            with_face += 1
            face_h.append(max(f[3] for f in fs) / H)
        view = img
        if crop and crop[0] is not None:
            cx, cy, cw = crop[:3]
            view = img[cy:cy + round(cw * 610 / 780), cx:cx + cw]
        if text_bands(view, (0.55, 1.0)) > 0:
            subs += 1
    med = statistics.median(face_h) if face_h else 0.0
    res = {"crop": crop, "frames": len(fr), "face_frames": with_face, "median_face_h": round(med, 3),
           "subtitle_frames": subs, "subtitle_share": round(subs / max(1, len(fr)), 2)}
    reasons = []
    if with_face and med < rules.get("min_face_h", 0.09):
        reasons.append(f"tiny faces (median face height {med:.1%} of frame)")
    if with_face < len(fr) * rules.get("min_face_share", 0.4):
        reasons.append(f"speaker face visible in only {with_face}/{len(fr)} sampled frames")
    if res["subtitle_share"] >= rules.get("max_subtitle_share", 0.5):
        reasons.append(f"possible burned-in subtitles ({subs}/{len(fr)} frames)")
    hc_crop = None
    if layout == "short" and crop and crop[0] is not None:
        hc_crop = [crop[0], crop[1], crop[2], round(crop[2] * 610 / 780)]
    hok, hwhy, hst = head_check(per_frame, W, H, hc_crop, rules.get("head_check"))
    res["head_check"] = {**hst, "ok": hok}
    reasons += hwhy
    res["ok"], res["reasons"] = not reasons, reasons
    res["_faces"] = per_frame
    return res


def reframe(path, start, end, rules=None, n=12):
    """Try crops that keep the largest face's full head inside the vertical panel. Returns (crop, report)."""
    w, h, _ = probe(path)
    cw, ch = crop_size(w, h)
    base = auto_crop(path, start, end)
    rep = analyze(path, start, end, n, rules, base)
    if rep["ok"] or not rep.get("head_check", {}).get("face_frames"):
        return base, rep
    big = [max(fs, key=lambda f: f[3]) for fs in rep["_faces"] if fs]
    import statistics as st
    mx = st.median(f[0] + f[2] / 2 for f in big); top = st.median(f[1] - 0.6 * f[3] for f in big)
    tries = []
    for cyf in (top - 0.05 * ch, top - 0.15 * ch, 0):
        for cxf in (mx - cw / 2, mx - cw * 0.35, mx - cw * 0.65):
            tries.append([int(min(max(0, cxf), w - cw)), int(min(max(0, cyf), h - ch)), cw])
    for c in tries:
        if c == base:
            continue
        r2 = analyze(path, start, end, n, rules, c)
        if r2["ok"]:
            r2["reframed_from"] = base
            return c, r2
    return base, rep


def crop_size(w, h):
    """Panel crop size (aspect 780:610). Landscape: 0.609 x width (1170 of 1920). Portrait / square sources
    (23 Dec 2026): the old rule made a tiny crop that cut the head; use the full width instead."""
    if h >= w:
        cw = int(w // 2 * 2)
    else:
        cw = int(round(w * 1170 / 1920 / 2) * 2)
    ch = round(cw * 610 / 780)
    if ch > h:
        ch = int(h); cw = int(round(ch * 780 / 610 / 2) * 2)
    return cw, ch


def auto_crop(path, start, end, n=8):
    """v1 crop: width = 0.609 x source width (1170 of 1920), height = width*610/780, face centre at 38%."""
    w, h, _ = probe(path)
    cw, ch = crop_size(w, h)
    cx_, cy_ = [], []
    for _, img in sample(path, start, end, n):
        fs = faces(img)
        if fs:
            x, y, fw, fh = max(fs, key=lambda f: f[2] * f[3])
            cx_.append(x + fw / 2)
            cy_.append(y + fh / 2)
    if not cx_:
        return [(w - cw) // 2, (h - ch) // 2, cw]
    mx, my = statistics.median(cx_), statistics.median(cy_)
    cx = int(min(max(0, mx - cw / 2), w - cw))
    cy = int(min(max(0, my - 0.38 * ch), h - ch))
    return [cx, cy, cw]


WIDE_LAYOUT = "wide_full_frame"   # full source frame scaled to 1080 wide, centred in the 1080x845 middle panel
PANEL_W, PANEL_H, PANEL_Y = 1080, 845, 300


def wide_geometry(w, h):
    """Where the full source frame lands in the 1080x1920 Short: scaled to 1080 wide (shrunk only if it would not
    fit the 845 px panel, e.g. portrait sources), centred in the middle panel. Returns dict with pixel box."""
    sw = PANEL_W
    sh = int(round(h * sw / w))
    if sh > PANEL_H:
        sh = PANEL_H
        sw = int(round(w * sh / h))
    sw -= sw % 2; sh -= sh % 2
    x = (PANEL_W - sw) // 2
    y = PANEL_Y + (PANEL_H - sh) // 2
    return {"scaled_w": sw, "scaled_h": sh, "x": x, "y": y, "source_w": w, "source_h": h}


def wide_fallback_allowed(rep):
    """Only framing failures of the speaker crop qualify: head cut by the crop, or two similar-size people.
    Burned-in text, tiny faces and 'no face' failures are never rescued by the wide layout."""
    reasons = rep.get("reasons") or []
    if rep.get("ok") or not reasons:
        return False
    framing = [r for r in reasons if "head cut off" in r or "two people of similar size" in r]
    other = [r for r in reasons if r not in framing]
    return bool(framing) and not other


def analyze_wide(path, start=None, end=None, n=12, rules=None):
    """Frame check for the wide layout: the whole source frame is shown, so heads are checked against the source
    frame edges only (layout 'long' = full frame), and the two-person vertical-crop rule does not apply because
    nobody is cropped out. Tiny-face, face-share and burned-in-text limits are the unchanged ones. In addition the
    largest face must stay >= min_face_h of the SOURCE frame height after scaling is irrelevant (scale keeps the
    ratio), so the existing tiny-face limit applies directly."""
    rep = analyze(path, start, end, n, rules, crop=None, layout="long")
    rep["layout"] = WIDE_LAYOUT
    try:
        w, h, _ = probe(path)
        rep["wide_geometry"] = wide_geometry(w, h)
    except Exception:
        pass
    return rep


def check_rendered_short(base_path, layout="speaker_crop", start=None, end=None, n=12, rules=None, box=None):
    """Frame check on the ACTUAL rendered Short layout (out/base.mp4, graded footage before captions).

    Looks only at the middle panel (y 300..1145). For the wide layout the picture is the centred full-frame box,
    so the panel is cropped to that box first; blurred background never counts. Same limits as the source check:
    tiny faces (median face height vs the picture height), face share, burned-in text, head cut by the picture edge.
    The two-person rule applies only to the speaker-crop layout."""
    rules = rules or {}
    cv2 = _cv()
    from .quality import head_check
    cap = cv2.VideoCapture(str(base_path))
    fps = cap.get(cv2.CAP_PROP_FPS) or 30
    total = (cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0) / fps
    a = start if start is not None else 0.0
    b = end if end is not None else total
    frames_ = []
    for k in range(n):
        t = a + (b - a) * (k + 0.5) / n
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, fr = cap.read()
        if ok:
            frames_.append(fr)
    cap.release()
    per_frame, face_h, with_face, subs = [], [], 0, 0
    for img in frames_:
        panel = img[PANEL_Y:PANEL_Y + PANEL_H, 0:PANEL_W]
        pic = panel
        if layout == WIDE_LAYOUT and box:
            x, y, w_, h_ = box
            pic = img[y:y + h_, x:x + w_]
        fs = faces(pic)
        per_frame.append(fs)
        if fs:
            with_face += 1
            face_h.append(max(f[3] for f in fs) / pic.shape[0])
        if text_bands(pic, (0.55, 1.0)) > 0:
            subs += 1
    med = statistics.median(face_h) if face_h else 0.0
    reasons = []
    if with_face and med < rules.get("min_face_h", 0.09):
        reasons.append(f"tiny faces (median face height {med:.1%} of frame)")
    if with_face < len(frames_) * rules.get("min_face_share", 0.4):
        reasons.append(f"speaker face visible in only {with_face}/{len(frames_)} sampled frames")
    share = subs / max(1, len(frames_))
    if share >= rules.get("max_subtitle_share", 0.5):
        reasons.append(f"possible burned-in subtitles ({subs}/{len(frames_)} frames)")
    hok, hwhy, hst = head_check(per_frame, pic.shape[1] if frames_ else 1, pic.shape[0] if frames_ else 1, None,
                                rules.get("head_check"))
    reasons += hwhy
    return {"ok": not reasons, "reasons": reasons, "layout": layout, "frames": len(frames_), "face_frames": with_face,
            "median_face_h": round(med, 3), "subtitle_share": round(share, 2), "head_check": {**hst, "ok": hok},
            "checked_on": "rendered base.mp4 middle panel"}
