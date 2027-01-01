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


class FaceBox(tuple):
    """Four-value face box that also carries YuNet landmarks: eyes, nose and mouth corners."""
    def __new__(cls, box, landmarks=()):
        obj = super().__new__(cls, box)
        obj.landmarks = tuple(landmarks)
        return obj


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
            landmarks = [(float(f[i]), float(f[i + 1])) for i in range(4, 14, 2)] if len(f) >= 14 else []
            out.append(FaceBox((x, y, fw, fh), landmarks))
    return out


MAX_TEXT_COVER_SHARE = 0.22   # never cover more than ~22% of the frame height


def text_band_boxes(img, region=(0.6, 1.0)):
    """Return bounding boxes [(x, y, w, h), ...] in full-image pixel coordinates of wide, short,
    high-contrast horizontal text bands (burned-in subtitles, captions, lower-thirds, name labels)."""
    cv2 = _cv()
    H, W = img.shape[:2]
    y0, y1 = int(H * region[0]), int(H * region[1])
    if y1 <= y0 or W <= 0:
        return []
    g = cv2.cvtColor(img[y0:y1], cv2.COLOR_BGR2GRAY)
    grad = cv2.morphologyEx(g, cv2.MORPH_GRADIENT, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))
    _, bw = cv2.threshold(grad, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)
    bw = cv2.morphologyEx(bw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (max(9, W // 60), 3)))
    cnts, _ = cv2.findContours(bw, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    boxes = []
    for c in cnts:
        x, y, w, h = cv2.boundingRect(c)
        if w > 0.22 * W and 0.025 * H < h < 0.11 * H and w / h > 6:
            roi = bw[y:y + h, x:x + w]
            if 0.25 < (roi > 0).mean() < 0.85:
                boxes.append((int(x), int(y + y0), int(w), int(h)))
    return boxes


def text_bands(img, region=(0.6, 1.0)):
    """Count wide, short, high-contrast horizontal bands (how burned-in captions look)."""
    return len(text_band_boxes(img, region))


def burned_text_only(rep):
    """True iff the frame report failed ONLY on burned-in subtitles (no tiny faces, head cut,
    two-person split, or low face share)."""
    reasons = rep.get("reasons") or []
    if rep.get("ok") or not reasons:
        return False
    return all("burned-in subtitles" in str(r).lower() for r in reasons)


def _crop_view(img, crop):
    if crop and crop[0] is not None:
        cx, cy, cw = crop[:3]
        ch = round(cw * 610 / 780)
        return img[cy:cy + ch, cx:cx + cw], (cx, cy, cw, ch)
    H, W = img.shape[:2]
    return img, (0, 0, W, H)


def detect_text_band(frames_list, per_frame_faces, crop=None, max_cover_share=MAX_TEXT_COVER_SHARE,
                     region=(0.55, 1.0), pad_px=6):
    """Detect the vertical band covering burned-in text in the active view, verify it is <= max_cover_share
    of the view height, verify it never overlaps any detected face (with chin allowance), and verify that
    masking the band removes burned-in text bands on the sampled frames.

    frames_list: [(t, img), ...] (or [img, ...]).
    per_frame_faces: [[(x, y, w, h), ...], ...] in SOURCE image coordinates.
    Returns dict with keys: ok, reason, y0, y1, y0_frac, y1_frac, cover_share, residual_subtitle_share.
    """
    imgs = [f[1] if isinstance(f, tuple) else f for f in (frames_list or [])]
    if not imgs:
        return {"ok": False, "reason": "no frames sampled"}
    views = [_crop_view(img, crop) for img in imgs]
    view_h = views[0][0].shape[0]
    if view_h <= 0:
        return {"ok": False, "reason": "empty view"}

    ys0, ys1 = [], []
    for view, _ in views:
        for (_, by, _, bh) in text_band_boxes(view, region):
            ys0.append(by)
            ys1.append(by + bh)
    if not ys0:
        return {"ok": False, "reason": "no text band boxes detected"}

    y0 = max(0, min(ys0) - pad_px)
    y1 = min(view_h, max(ys1) + pad_px)
    cover_share = (y1 - y0) / view_h
    if cover_share > max_cover_share:
        return {
            "ok": False,
            "reason": f"burned-in text band covers {cover_share:.1%} of frame height (> {max_cover_share:.0%} limit)",
            "y0": y0, "y1": y1, "y0_frac": round(y0 / view_h, 4), "y1_frac": round(y1 / view_h, 4),
            "cover_share": round(cover_share, 4),
        }

    # Verify the band never covers any part of a detected face (with chin margin)
    for (_, (cx, cy, cw, ch)), fs in zip(views, per_frame_faces or []):
        for (fx, fy, fw, fh) in (fs or []):
            # Convert face box to view coordinates
            vfy0 = fy - cy - 0.15 * fh
            vfy1 = fy - cy + 1.15 * fh
            vfx0 = fx - cx
            vfx1 = fx - cx + fw
            if vfx1 <= 0 or vfx0 >= cw:
                continue
            if y0 < vfy1 and y1 > vfy0:
                return {
                    "ok": False,
                    "reason": "burned-in text band overlaps a speaker's face",
                    "y0": y0, "y1": y1, "y0_frac": round(y0 / view_h, 4), "y1_frac": round(y1 / view_h, 4),
                    "cover_share": round(cover_share, 4),
                }

    # Re-run text_bands on every sampled frame with [y0:y1] masked to verify no residual text remains
    residual = 0
    for view, _ in views:
        masked = view.copy()
        masked[y0:y1, :] = 0
        if text_bands(masked, region) > 0:
            residual += 1
    res_share = round(residual / max(1, len(views)), 2)
    if res_share >= 0.5:
        return {
            "ok": False,
            "reason": f"leftover burned-in text/watermark outside covered band ({residual}/{len(views)} frames)",
            "y0": y0, "y1": y1, "y0_frac": round(y0 / view_h, 4), "y1_frac": round(y1 / view_h, 4),
            "cover_share": round(cover_share, 4), "residual_subtitle_share": res_share,
        }

    return {
        "ok": True,
        "reason": "",
        "y0": y0, "y1": y1,
        "y0_frac": round(y0 / view_h, 4),
        "y1_frac": round(y1 / view_h, 4),
        "cover_share": round(cover_share, 4),
        "residual_subtitle_share": res_share,
        "mode": "theme_blur",
    }


def resolve_text_band(path, start, end, crop=None, rules=None, n=12, layout="short",
                      max_cover_share=MAX_TEXT_COVER_SHARE):
    """Resolve burned-in text in order of preference:
      (a) Crop it out (shift crop upward above the text band) if full head/face stay inside with margin.
      (b) Cover it with a theme-matched blurred/solid band (<= 22% height, zero face overlap, clean re-check).
    Never rescues tiny faces, head cut, two-person splits, or watermarks outside the coverable band.
    Returns dict: {method: 'crop_out'|'cover_band'|'reject', crop, text_mask, report, reason}.
    """
    rules = rules or {}
    base_rep = analyze(path, start, end, n=n, rules=rules, crop=crop, layout=layout)
    if base_rep.get("ok"):
        return {"method": "none", "crop": crop, "text_mask": None, "report": base_rep, "reason": ""}
    if not burned_text_only(base_rep):
        return {"method": "reject", "crop": crop, "text_mask": None, "report": base_rep,
                "reason": "; ".join(base_rep.get("reasons") or [])}

    fr = sample(path, start, end, n)
    if not fr:
        return {"method": "reject", "crop": crop, "text_mask": None, "report": base_rep, "reason": "no frames"}
    H, W = fr[0][1].shape[:2]

    # (a) Try cropping the burned-in text band out by shifting the crop upward
    if layout == "short" and crop and crop[0] is not None:
        cx, cy, cw = crop[:3]
        ch = round(cw * 610 / 780)
        # Find highest text-band y in source coordinates inside this crop
        src_ty = []
        for _, img in fr:
            view, _ = _crop_view(img, crop)
            for (_, by, _, _) in text_band_boxes(view, (0.55, 1.0)):
                src_ty.append(cy + by)
        if src_ty:
            min_ty = min(src_ty)
            cand_cys = sorted({max(0, min_ty - ch - 4), max(0, min_ty - ch - 20), 0})
            for cy2 in cand_cys:
                if cy2 >= cy or cy2 + ch > H:
                    continue
                c2 = [cx, int(cy2), cw]
                r2 = analyze(path, start, end, n=n, rules=rules, crop=c2, layout=layout)
                if r2.get("ok"):
                    r2["text_band_resolved"] = "crop_out"
                    return {"method": "crop_out", "crop": c2, "text_mask": None, "report": r2, "reason": ""}

    # (b) Otherwise compute a safe theme-matched cover band (<= 22% height, zero face overlap)
    per_frame = base_rep.get("_faces") or [faces(img) for _, img in fr]
    tb = detect_text_band(fr, per_frame, crop=crop if layout == "short" else None, max_cover_share=max_cover_share)
    if tb.get("ok"):
        masked_rep = dict(base_rep)
        masked_rep["ok"] = True
        masked_rep["reasons"] = []
        masked_rep["text_band_resolved"] = "cover_band"
        masked_rep["text_mask"] = {
            "y0_frac": tb["y0_frac"],
            "y1_frac": tb["y1_frac"],
            "cover_share": tb["cover_share"],
            "mode": "theme_blur",
        }
        masked_rep["residual_subtitle_share"] = tb["residual_subtitle_share"]
        return {"method": "cover_band", "crop": crop, "text_mask": masked_rep["text_mask"],
                "report": masked_rep, "reason": ""}

    fail_rep = dict(base_rep)
    fail_rep["reasons"] = list(base_rep.get("reasons") or []) + [tb.get("reason", "text band not coverable")]
    return {"method": "reject", "crop": crop, "text_mask": None, "report": fail_rep,
            "reason": tb.get("reason", "text band not coverable")}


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
    pw, ph = (pic.shape[1], pic.shape[0]) if frames_ else (1, 1)
    # Speaker-crop renders must also reject two similar-size people; wide full-frame renders may show them.
    rendered_crop = [0, 0, pw, ph] if layout != WIDE_LAYOUT else None
    hok, hwhy, hst = head_check(per_frame, pw, ph, rendered_crop, rules.get("head_check"))
    reasons += hwhy
    return {"ok": not reasons, "reasons": reasons, "layout": layout, "frames": len(frames_), "face_frames": with_face,
            "median_face_h": round(med, 3), "subtitle_share": round(share, 2), "head_check": {**hst, "ok": hok},
            "checked_on": "rendered base.mp4 middle panel"}
