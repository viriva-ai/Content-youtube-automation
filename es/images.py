"""AI insert images: prompts, optional generation, automatic validation and a human review sheet.

Automatic checks (validate):
  size/aspect  >= 1024x768 and 4:3 (+-3%) because inserts are shown at 1080x810
  sharpness    variance of the Laplacian on the 1080x810 view
  exposure     mean brightness not crushed or blown
  head in frame  every detected face, plus a hair allowance of 0.3 x face height above it, must sit
               inside the area still visible at the END of the 8% slow zoom (the tightest crop)
  text         wide text-like bands anywhere (generators often add garbled letters)
Things a computer here cannot judge reliably - malformed hands/limbs, whether the picture matches the
spoken line, culturally wrong details - are explicit human fields in review.json. Nothing renders
into an upload until review.json has human_ok=true for every image (see gate.py).
"""
import base64, json, os, pathlib, urllib.request
from .common import read_json, write_json
from . import frames

STYLE = ("painted cinematic illustration, warm emotional light, authentic Indian setting, 4:3 landscape, "
         "every person's full head and hair inside the frame with clear space above, natural hands with five "
         "fingers, realistic proportions, no text, no letters, no signs, no logos, no watermark, no captions")
NEGATIVE = "cropped head, cut-off forehead, extra fingers, deformed hands, extra limbs, text, watermark, blurry, child, children, kid, minor"
ZOOM = 1.08


def prompts(cfg, timeline=None):
    """One prompt per insert: the reviewer's scene text if given, else the line spoken under it."""
    out = []
    for n, a, b in cfg["inserts"]:
        scene = (cfg.get("image_prompts") or {}).get(n)
        if not scene and timeline:
            said = [o["text"] for o in timeline if o["start"] < b and o["start"] + o["dur"] > a]
            scene = "A wordless painted scene showing: " + " ".join(said).replace('"', "").replace("'", "")
        out.append({"image": n, "window": [a, b], "prompt": f"{scene or 'TODO: describe the scene'}. {STYLE}",
                    "negative": NEGATIVE})
    return out


def generate(prompt, dest):
    """Optional: any OpenAI-compatible /images/generations endpoint. Off unless IMAGE_API_KEY is set."""
    key = os.environ.get("IMAGE_API_KEY")
    if not key:
        return None
    base = os.environ.get("IMAGE_API_BASE", "https://api.openai.com/v1").rstrip("/")
    body = {"model": os.environ.get("IMAGE_MODEL", "gpt-image-1"), "prompt": prompt,
            "size": os.environ.get("IMAGE_SIZE", "1536x1024"), "n": 1}
    req = urllib.request.Request(base + "/images/generations", data=json.dumps(body).encode(),
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=180) as r:
        d = json.loads(r.read())["data"][0]
    raw = base64.b64decode(d["b64_json"]) if d.get("b64_json") else urllib.request.urlopen(d["url"], timeout=120).read()
    pathlib.Path(dest).parent.mkdir(parents=True, exist_ok=True)
    pathlib.Path(dest).write_bytes(raw)
    return dest


def to_4x3(path):
    """Centre-crop to 4:3 in place (only used for generated images, never for source footage)."""
    from PIL import Image
    im = Image.open(path).convert("RGB")
    w, h = im.size
    if abs(w / h - 4 / 3) < 0.01:
        return
    if w / h > 4 / 3:
        nw = int(h * 4 / 3); im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    else:
        nh = int(w * 3 / 4); im = im.crop((0, 0, w, nh))  # keep the top: heads live there
    im.save(path, quality=95)


def validate(path, expects_person=True, rules=None):
    import cv2, numpy as np
    r = {"min_w": 1024, "min_h": 768, "min_sharp": 60.0, "head_allow": 0.3, **(rules or {})}
    img = cv2.imread(str(path))
    if img is None:
        return {"auto": "fail", "problems": ["unreadable image"]}
    h0, w0 = img.shape[:2]
    probs, notes = [], []
    if w0 < r["min_w"] or h0 < r["min_h"]:
        probs.append(f"too small {w0}x{h0}")
    if abs((w0 / h0) - 4 / 3) > 0.04:
        probs.append(f"aspect {w0 / h0:.2f} is not 4:3 (would be stretched)")
    view = cv2.resize(img, (1080, 810), interpolation=cv2.INTER_AREA)
    gray = cv2.cvtColor(view, cv2.COLOR_BGR2GRAY)
    sharp = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    bright = float(gray.mean())
    if sharp < r["min_sharp"]:
        probs.append(f"soft/blurry (sharpness {sharp:.0f} < {r['min_sharp']:.0f})")
    if not 30 <= bright <= 225:
        probs.append(f"bad exposure (mean {bright:.0f})")
    # visible window at the end of the slow zoom (centre crop of 1/ZOOM)
    vw, vh = 1080 / ZOOM, 810 / ZOOM
    x0, y0 = (1080 - vw) / 2, (810 - vh) / 2
    fs = frames.faces(view)
    for (x, y, w, h) in fs:
        top = y - r["head_allow"] * h
        if top < y0 or x < x0 or x + w > x0 + vw or y + h > y0 + vh:
            probs.append(f"head cut off / too close to edge (face at x={x},y={y},h={h} in 1080x810 view)")
    if expects_person and not fs:
        notes.append("no face found: fine for back views or hands, otherwise check by eye")
    tb = frames.text_bands(view, (0.0, 1.0))
    if tb:
        notes.append(f"{tb} text-like band(s): check for garbled lettering")
    # OCR (tesseract): generators add garbled fake lettering and watermarks. Any confident word -> reject.
    from .quality import image_text
    import tempfile
    words = image_text(path)
    with tempfile.NamedTemporaryFile(suffix=".png") as tf:
        corner = cv2.resize(img[int(h0 * 0.85):, int(w0 * 0.55):], None, fx=2, fy=2)
        cv2.imwrite(tf.name, corner)
        cwords = image_text(tf.name, min_conf=55)
    if words is None:
        probs.append("OCR unavailable (tesseract): cannot rule out garbled text")
    elif words:
        probs.append(f"readable/garbled lettering in the image: {words[:5]}")
    if cwords:
        probs.append(f"watermark-like text in the bottom-right corner: {cwords[:3]}")
    return {"auto": "fail" if probs else "pass", "problems": probs, "notes": notes,
            "size": [w0, h0], "sharpness": round(sharp, 1), "brightness": round(bright, 1), "faces": len(fs)}


def file_sha(path):
    import hashlib
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def review(project, timeline=None, sheet=True):
    """Write project/images/review.json (+ review_sheet.jpg). Keeps any human fields already filled in."""
    project = pathlib.Path(project)
    cfg = read_json(project / "config.json")
    timeline = timeline or read_json(project / "tts" / "timeline.json")
    old = {r["image"]: r for r in (read_json(project / "images" / "review.json", {}) or {}).get("images", [])}
    rows = []
    for p in prompts(cfg, timeline):
        f = project / "images" / p["image"]
        v = validate(f) if f.exists() else {"auto": "missing", "problems": ["image not generated yet"]}
        prev = old.get(p["image"], {})
        if f.exists():
            v["sha256"] = file_sha(f)
            if prev.get("sha256") and prev["sha256"] != v["sha256"]:
                prev = {**prev, "human_ok": False, "reviewer_note": "image file changed since approval: look again"}
        said = [o["text"] for o in (timeline or []) if o["start"] < p["window"][1] and o["start"] + o["dur"] > p["window"][0]]
        rows.append({**p, "spoken_line": " / ".join(said), **v,
                     "human_ok": prev.get("human_ok", False), "human_checks": prev.get("human_checks", {
                         "full_head_in_frame": None, "hands_limbs_normal": None, "no_garbled_text": None,
                         "matches_spoken_line": None, "culturally_right": None}),
                     "reviewer_note": prev.get("reviewer_note", "")})
    out = {"project": project.name, "images": rows,
           "all_auto_pass": all(r["auto"] == "pass" for r in rows),
           "all_human_ok": bool(rows) and all(r["human_ok"] for r in rows)}
    write_json(project / "images" / "review.json", out)
    if sheet:
        _sheet(project, rows)
    return out


def _sheet(project, rows):
    from PIL import Image, ImageDraw, ImageFont
    try:
        F = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 20)
    except OSError:
        F = ImageFont.load_default()
    H = 420
    sh = Image.new("RGB", (1400, max(1, len(rows)) * H), (20, 20, 20))
    d = ImageDraw.Draw(sh)
    for i, r in enumerate(rows):
        y = i * H
        f = project / "images" / r["image"]
        if f.exists():
            sh.paste(Image.open(f).convert("RGB").resize((480, 360)), (10, y + 40))
        col = (120, 255, 120) if r["auto"] == "pass" else (255, 110, 110)
        d.text((10, y + 8), f"{r['image']}  {r['window'][0]}-{r['window'][1]}s  AUTO {r['auto'].upper()}", font=F, fill=col)
        txt = ["LINE: " + r.get("spoken_line", "")[:150]] + ["X " + p for p in r.get("problems", [])] + ["? " + n for n in r.get("notes", [])]
        txt.append(f"sharpness {r.get('sharpness')}  brightness {r.get('brightness')}  faces {r.get('faces')}")
        txt.append("HUMAN: full head? hands/limbs? no garbled text? matches line? -> set human_ok in review.json")
        yy = y + 44
        for t in txt:
            for k in range(0, len(t), 70):
                d.text((510, yy), t[k:k + 70], font=F, fill="white"); yy += 26
    sh.save(project / "images" / "review_sheet.jpg", quality=85)
