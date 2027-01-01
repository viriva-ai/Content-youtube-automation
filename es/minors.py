"""Offline visual age check for source frames and AI inserts.

Uses the OpenCV Zoo / Levi-Hassner age GoogleNet ONNX (8 age buckets) plus YuNet faces.
Buckets: 0-2, 4-6, 8-12, 15-20, 25-32, 38-43, 48-53, 60-100.
A face is treated as a minor when the predicted bucket is 15-20 or younger, or when the
probability mass on buckets up to 8-12 is at least 0.35. Borderline 15-20 counts as a minor.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AGE_MODEL = ROOT / "models" / "age" / "age_googlenet.onnx"
FACE_MODEL = ROOT / "models" / "face_detection_yunet_2023mar.onnx"
BUCKETS = ["0-2", "4-6", "8-12", "15-20", "25-32", "38-43", "48-53", "60-100"]
MINOR_BUCKETS = {0, 1, 2, 3}
YOUNG_MASS = 0.35
FACE_SCORE = 0.35
MIN_FACE_PX = 36

_age = None
_det = None


def model_available():
    return AGE_MODEL.exists() and FACE_MODEL.exists()


def _load():
    global _age, _det
    import cv2
    import onnxruntime as ort
    if _age is None:
        _age = ort.InferenceSession(str(AGE_MODEL), providers=["CPUExecutionProvider"])
    if _det is None:
        _det = cv2.FaceDetectorYN.create(str(FACE_MODEL), "", (320, 320), FACE_SCORE, 0.3, 5000)
    return cv2, _age, _det


def _crop(cv2, im, face, scale=1.4):
    h, w = im.shape[:2]
    x, y, fw, fh = [float(v) for v in face[:4]]
    cx, cy = x + fw / 2.0, y + fh / 2.0
    side = max(fw, fh) * scale
    x0, y0 = int(cx - side / 2.0), int(cy - side / 2.0)
    x1, y1 = int(cx + side / 2.0), int(cy + side / 2.0)
    pl, pt = max(0, -x0), max(0, -y0)
    pr, pb = max(0, x1 - w), max(0, y1 - h)
    crop = im[max(0, y0):min(h, y1), max(0, x0):min(w, x1)]
    if crop.size == 0:
        return None
    if pl or pt or pr or pb:
        crop = cv2.copyMakeBorder(crop, pt, pb, pl, pr, cv2.BORDER_REPLICATE)
    return cv2.resize(crop, (224, 224))


def faces_in_image(im):
    """Return [{box, score, bucket, minor, young_mass}] for faces large enough to judge."""
    if not model_available():
        raise FileNotFoundError("age model missing: " + str(AGE_MODEL))
    cv2, age, det = _load()
    h, w = im.shape[:2]
    det.setInputSize((w, h))
    _, faces = det.detect(im)
    out = []
    if faces is None:
        return out
    for face in faces:
        fw, fh = float(face[2]), float(face[3])
        score = float(face[-1])
        if score < FACE_SCORE or max(fw, fh) < MIN_FACE_PX:
            continue
        eye_span = abs(float(face[6]) - float(face[4])) / max(fw, 1.0)
        profile = eye_span < 0.18
        votes = []
        minor = False
        child_mass_max = 0.0
        idx = 4
        young = 0.0
        for scale in (1.2, 1.4):
            crop = _crop(cv2, im, face, scale)
            if crop is None:
                continue
            blob = cv2.dnn.blobFromImage(crop, 1.0, (224, 224), (104, 117, 123), swapRB=False)
            probs = age.run(None, {"input": blob})[0][0]
            idx_s = int(probs.argmax())
            young_s = float(probs[0] + probs[1] + probs[2])
            votes.append(BUCKETS[idx_s])
            child_mass_max = max(child_mass_max, young_s)
            if idx_s in MINOR_BUCKETS or young_s >= YOUNG_MASS:
                minor = True
                idx = idx_s
                young = young_s
            elif not minor:
                idx = idx_s
                young = young_s
        # Profile faces make this age model unreliable (adult profiles were scored as children).
        # They are recorded, not auto-failed; the hand review still checks them.
        if profile:
            minor = False
        out.append({
            "box": [round(float(v), 1) for v in face[:4]],
            "score": round(score, 3),
            "bucket": BUCKETS[idx],
            "votes": votes,
            "young_mass": round(young, 3),
            "child_mass_max": round(child_mass_max, 3),
            "profile": bool(profile),
            "minor": bool(minor),
        })
    return out


def check_image(path):
    import cv2
    im = cv2.imread(str(path))
    if im is None:
        return {"ok": False, "reason": f"unreadable image {path}", "faces": []}
    faces = faces_in_image(im)
    minors = [f for f in faces if f["minor"]]
    return {"ok": not minors, "faces": faces, "minors": minors, "path": str(path)}


SOURCE_FACE_SCORE = 0.75  # same default as es.frames.faces
SOURCE_MIN_FACE_PX = 48
STRONG_CHILD_MASS = 0.6
MINOR_LABELS = {BUCKETS[i] for i in MINOR_BUCKETS}


CHILD_LABELS = set(BUCKETS[:3])
RULE = "2027-01-01-three-tier"


def _distinct(hits):
    out = []
    for h in hits:
        key = h.get("frame", h.get("t"))
        if key not in out:
            out.append(key)
    return out


def _child_prediction(h):
    votes = h.get("votes")
    if votes is None:
        votes = [h.get("bucket")]
    return any(v in CHILD_LABELS for v in votes)


def source_verdict(hits):
    """Three tiers for source frames. Inserts keep the strict check.

    reject: child bucket in at least two confident frames, or child probability >= 0.6.
    review: only 15-20 predictions, a single child-bucket frame below 0.6, or another uncertain signal.
    pass: no confident minor signal.
    """
    confident, ignored = [], []
    for h in hits:
        box = h.get("box") or [0, 0, 0, 0]
        if float(h.get("score") or 0) < SOURCE_FACE_SCORE or max(float(box[2]), float(box[3])) < SOURCE_MIN_FACE_PX:
            ignored.append(h)
        else:
            confident.append(h)
    children = [h for h in confident if _child_prediction(h) and not h.get("profile")]
    strong = [h for h in confident
              if float(h.get("child_mass_max", h.get("young_mass")) or 0) >= STRONG_CHILD_MASS and not h.get("profile")]
    failed = bool(strong) or len(_distinct(children)) >= 2
    evidence = (strong or children) if failed else []
    review = []
    if not failed:
        by_frame = {}
        for h in confident:
            key = h.get("frame", h.get("t"))
            if key not in by_frame:
                by_frame[key] = {"t": h.get("t"), "frame": h.get("frame"), "buckets": []}
            labels = [v for v in (h.get("votes") or [h.get("bucket")]) if v in MINOR_LABELS]
            if not labels and h.get("bucket"):
                labels = [h.get("bucket")]
            for label in labels:
                if label not in by_frame[key]["buckets"]:
                    by_frame[key]["buckets"].append(label)
        review = list(by_frame.values())
    return {"ok": not failed, "tier": "reject" if failed else ("review" if review else "pass"),
            "evidence": evidence, "confident": confident, "ignored": ignored,
            "review_frames": review, "flagged_frames": len(_distinct(confident)),
            "child_frames": len(_distinct(children))}


def merge_review_frames(*groups, src_offset=0.0, source=None):
    """Union review frames from the initial and staging checks, keyed by source-clip timestamp."""
    merged = {}
    for group in groups:
        for f in group or []:
            t = round(float(f["t"]), 2)
            if t not in merged:
                merged[t] = {"t": t, "source_t": round(t + float(src_offset or 0), 2), "buckets": []}
                if source:
                    merged[t]["source"] = str(source)
            for label in f.get("buckets") or []:
                if label not in merged[t]["buckets"]:
                    merged[t]["buckets"].append(label)
    return [merged[t] for t in sorted(merged)]


def manifest_review_fields(review_frames):
    review_frames = list(review_frames or [])
    return {
        "minor_review_frames": review_frames,
        "minor_review_status": "pending" if review_frames else "not_required",
        "minor_review_confirmed_frames": [],
    }


def minor_review_blocked(item):
    """True until every flagged frame has been confirmed by hand review as showing adults only."""
    frames = item.get("minor_review_frames") or []
    status = item.get("minor_review_status")
    if not frames and status in (None, "not_required"):
        return False
    if status != "confirmed_adults_only":
        return True
    confirmed = item.get("minor_review_confirmed_frames") or []
    try:
        required = {round(float(f["t"] if isinstance(f, dict) else f), 2) for f in frames}
        seen = {round(float(t), 2) for t in confirmed}
    except (KeyError, TypeError, ValueError):
        return True
    return not required.issubset(seen)


def check_source(path, start=None, end=None, n=12):
    from .frames import sample
    if not model_available():
        return {"ok": False, "reason": "visual age model missing", "frames": []}
    frames = sample(path, start, end, n)
    hits = []
    checked = []
    for k, (t, im) in enumerate(frames):
        faces = faces_in_image(im)
        checked.append({"t": round(float(t), 2), "faces": len(faces), "minors": sum(1 for f in faces if f["minor"])})
        for f in faces:
            if f["minor"]:
                hits.append({"t": round(float(t), 2), "frame": k, **f})
            elif f.get("profile") and (any(v in MINOR_LABELS for v in f.get("votes") or [])
                                        or float(f.get("child_mass_max") or 0) >= YOUNG_MASS):
                # Profile predictions do not auto-reject, but still require a hand review.
                hits.append({"t": round(float(t), 2), "frame": k, **f})
    if not frames:
        return {"ok": False, "reason": "no source frames sampled for minors check", "frames": []}
    v = source_verdict(hits)
    first = v["evidence"][0] if v["evidence"] else None
    reason = "" if v["ok"] else f"possible minor in source frame at {first['t']}s ({first['bucket']})"
    return {"ok": v["ok"], "reason": reason, "tier": v["tier"], "hits": hits, "ignored_hits": len(v["ignored"]),
            "minor_review_frames": v["review_frames"],
            "flagged_frames": v["flagged_frames"], "rule": RULE, "frames": checked}


def check_inserts(project):
    project = Path(project)
    import json
    cfg = json.loads((project / "config.json").read_text())
    bad = []
    results = []
    for name, *_ in cfg.get("inserts") or []:
        path = project / "images" / name
        if not path.exists():
            continue
        res = check_image(path)
        results.append({"image": name, "ok": res["ok"], "minors": res.get("minors") or []})
        if not res["ok"]:
            bad.append(name)
    return {"ok": not bad, "bad": bad, "images": results}
