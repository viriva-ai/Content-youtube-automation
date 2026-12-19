"""Long-form (16:9) renderer for Felt Stories: one emotional story window (2.5-7 min) from a CC source.

Layout 1920x1080: real footage full frame (scaled, letterboxed if the source is not 16:9); hook title card on a dark
gradient for the first TITLE_S seconds (upper area, never over the captions); English captions in the bottom band
(y ~ 905-1015); source credit bottom-right (y ~ 1040); short painted inserts (2.0-2.6 s, <= 27 % of the video) shown
at 1440x1080 centred on black with an 8 % slow zoom and 0.2 s fades, captions stay on top (bold, centred, high contrast); footage gets a saturated cinematic grade; 2.5 s darkened ending
with a closing caption. Audio: Kokoro English dub + real CC0 emotional piano from assets/music with ducking, loudnorm -14 (same as Shorts).
Images must pass the automatic checks (es/images.validate: size, sharpness, head-in-frame, OCR lettering/watermark).
"""
import json, subprocess
from . import inserts as insert_rules
from .render import _load, _music, _font, warm_voice, mix_audio, GRADE, END, FPS, SR

W, H = 1920, 1080
TITLE_S = 4.5


def render_long(project):
    import numpy as np, soundfile as sf
    from PIL import Image, ImageDraw
    from .images import file_sha
    P, C, offs, CLIP = _load(project)
    TOTAL = CLIP + END
    errs = insert_rules.check(C["inserts"], CLIP, {"max_count": 99})
    if errs:
        raise SystemExit("insert rules failed: " + "; ".join(errs))
    rv = json.loads((P / "images" / "review.json").read_text()) if (P / "images" / "review.json").exists() else {}
    rows = {r["image"]: r for r in rv.get("images", [])}
    for n, _, _ in C["inserts"]:
        row = rows.get(n) or {}
        if row.get("auto") != "pass" or file_sha(P / "images" / n) != row.get("sha256"):
            raise SystemExit(f"{n} did not pass the automatic image checks (or changed after them)")
    OUT = P / "out"; OUT.mkdir(exist_ok=True)
    tl = json.loads((P / "tts" / "timeline.json").read_text())
    N = int(TOTAL * SR); voice = np.zeros(N, np.float32)
    for o in tl:
        a, sr = sf.read(str(P / "tts" / f"l{o['i']:02d}.wav"), dtype="float32")
        if sr != SR:
            x = np.linspace(0, len(a) - 1, int(len(a) * SR / sr)); a = np.interp(x, np.arange(len(a)), a).astype(np.float32)
        s = int(o["start"] * SR); voice[s:s + len(a)] += a[:N - s]
    voice = warm_voice(voice)
    voice /= (np.abs(voice).max() + 1e-9); voice *= 0.9
    music = _music(N, TOTAL, C, P)
    mix = mix_audio(voice, music, CLIP, short=False)
    sf.write(str(OUT / "mix_raw.wav"), mix, SR)
    SRC = C["_src"]
    ins = " ".join(f"-ss {sg[0]} -t {sg[1] - sg[0]:.3f} -i '{SRC}'" for sg in C["segs"])
    fc = "".join(f"[{i}:v]fps={FPS},setpts=PTS-STARTPTS,scale={W}:{H}:force_original_aspect_ratio=decrease,"
                 f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2," + GRADE + f",setsar=1[v{i}];" for i in range(len(C["segs"])))
    fc += "".join(f"[v{i}]" for i in range(len(C["segs"]))) + f"concat=n={len(C['segs'])}:v=1:a=0,trim=0:{CLIP},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={END}[out]"
    print("audio mix done; building base video", flush=True)
    subprocess.run(f'ffmpeg -nostdin -y -v error {ins} -filter_complex "{fc}" -map "[out]" -an -c:v libx264 -preset veryfast -crf 17 "{OUT}/base.mp4"', shell=True, check=True)
    # title card (hook): placed where it covers no face (faces measured on the footage during the card)
    from . import frames as esf
    hook = C.get("hook") or " ".join(C.get("title", []))
    cap0 = __import__("cv2").VideoCapture(str(OUT / "base.mp4"))
    fboxes = []
    for t in (0.3, 1.2, 2.1, 3.0, 3.9, 4.4):
        cap0.set(0, t * 1000); ok, img = cap0.read()
        if ok:
            for (x, y, w_, h_) in esf.faces(img):
                fboxes.append((x - 0.15 * w_, y - 0.45 * h_, x + 1.15 * w_, y + 1.25 * h_))
    cap0.release()
    boxes = [("top", (160, 40, 1760, 380)), ("low", (160, 500, 1760, 860)), ("left", (40, 80, 900, 860)), ("right", (1020, 80, 1880, 860))]
    hit = lambda b: sum(1 for f in fboxes if not (f[2] < b[0] or f[0] > b[2] or f[3] < b[1] or f[1] > b[3]))
    name, box = min(boxes, key=lambda nb: (hit(nb[1]), [n for n, _ in boxes].index(nb[0])))
    overlap = hit(box)
    bw, bh = box[2] - box[0], box[3] - box[1]
    card = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    dc = ImageDraw.Draw(card)
    for fsize in (78, 70, 62, 56):
        ft = _font(fsize); words, lines, cur = hook.split(), [], ""
        for w_ in words:
            if dc.textlength((cur + " " + w_).strip(), font=ft) <= bw - 60:
                cur = (cur + " " + w_).strip()
            else:
                lines.append(cur); cur = w_
        lines.append(cur)
        th = len(lines) * int(fsize * 1.22) + 70
        if th <= bh:
            break
    y0 = box[1] + (bh - th) // 2
    dc.rounded_rectangle((box[0], y0 - 20, box[2], y0 + th + 10), 28, fill=(10, 0, 25, 150))
    for k, l in enumerate(lines):
        dc.text((box[0] + (bw - dc.textlength(l, font=ft)) / 2, y0 + k * int(fsize * 1.22)), l, font=ft, fill="white", stroke_width=4, stroke_fill=(60, 0, 90))
    fs_ = _font(38, False); sub = "A true story, told in English"
    dc.text((box[0] + (bw - dc.textlength(sub, font=fs_)) / 2, y0 + len(lines) * int(fsize * 1.22) + 12), sub, font=fs_, fill=(255, 210, 230))
    fcred = _font(26, False)
    credit = Image.new("RGBA", (W, 50), (0, 0, 0, 0)); dcr = ImageDraw.Draw(credit)
    ct = C["credit"]; dcr.text((W - 30 - dcr.textlength(ct, font=fcred), 10), ct, font=fcred, fill=(255, 255, 255, 200))
    fcap = _font(58)
    band = np.zeros((190, W, 4), np.uint8); band[..., 3] = (np.linspace(0, 150, 190)[:, None]).astype(np.uint8)
    capband = Image.fromarray(band, "RGBA")

    def cap_img(text):
        im = Image.new("RGBA", (W, 150), (0, 0, 0, 0)); dd = ImageDraw.Draw(im)
        ls = [text]
        if dd.textlength(text, font=fcap) > 1700:
            ws = text.split(); h = len(ws) // 2; ls = [" ".join(ws[:h]), " ".join(ws[h:])]
        for j, l in enumerate(ls):
            x = (W - dd.textlength(l, font=fcap)) / 2
            dd.text((x + 4, 8 + j * 66 + 5), l, font=fcap, fill=(0, 0, 0, 190), stroke_width=7, stroke_fill=(0, 0, 0, 190))
            dd.text((x, 8 + j * 66), l, font=fcap, fill="white", stroke_width=7, stroke_fill=(8, 8, 8))
        return im
    caps = []
    for o in tl:
        words = o["text"].split(); chunks, cur = [], []
        for w_ in words:
            cur.append(w_)
            if len(cur) >= 7 or w_[-1] in ".?!":
                chunks.append(" ".join(cur)); cur = []
        if cur:
            chunks.append(" ".join(cur))
        tot = sum(len(c) + 2 for c in chunks); t_ = o["start"]
        for c in chunks:
            d = o["dur"] * (len(c) + 2) / tot; caps.append((t_, t_ + d, c)); t_ += d
    caps.append((CLIP + 0.3, TOTAL, C.get("closing") or "Thank you for listening to this story."))
    capims = {}
    INS = [tuple(i) for i in C["inserts"]]
    insimgs = {n: Image.open(P / "images" / n).convert("RGB").resize((1440, 1080), Image.LANCZOS) for n, _, _ in INS}
    (OUT / "overlays.json").write_text(json.dumps({"captions": caps, "inserts": INS, "clip": CLIP, "segs": C["segs"],
                                                   "format": "long", "title_card_s": TITLE_S, "title_card_box": [name, *box], "title_card_face_overlap": overlap,
                                                   "caption_box": [0, 890, W, 150], "caption_align": "centered", "music_track": C.get("_music_track"), "color_grade": GRADE, "credit_box": [0, 1030, W, 50]}, indent=1))
    dec = subprocess.Popen(f'ffmpeg -nostdin -v error -i "{OUT}/base.mp4" -f rawvideo -pix_fmt rgb24 -', shell=True, stdout=subprocess.PIPE)
    enc = subprocess.Popen(f'ffmpeg -nostdin -y -v error -f rawvideo -pix_fmt rgb24 -s {W}x{H} -r {FPS} -i - -i "{OUT}/mix_raw.wav" '
                           f'-af loudnorm=I=-14:TP=-1.5:LRA=11 -ar 48000 -c:v libx264 -preset veryfast -crf 20 -pix_fmt yuv420p '
                           f'-c:a aac -b:a 192k -movflags +faststart -shortest "{OUT}/final.mp4"', shell=True, stdin=subprocess.PIPE)
    fsz = W * H * 3; fi_ = 0; last = None; NT = int(round(TOTAL * FPS))
    while fi_ < NT:
        buf = dec.stdout.read(fsz)
        if len(buf) < fsz:
            if last is None:
                break
            buf = last
        last = buf
        tsec = fi_ / FPS
        fr = Image.frombuffer("RGB", (W, H), buf)
        for n, a, b in INS:
            if a <= tsec < b:
                p = (tsec - a) / (b - a); z = 1.0 + 0.08 * p
                iw, ih = int(1440 * z), int(1080 * z)
                im = insimgs[n].resize((iw, ih), Image.BILINEAR).crop(((iw - 1440) // 2, (ih - 1080) // 2, (iw - 1440) // 2 + 1440, (ih - 1080) // 2 + 1080))
                alpha = min(1, (tsec - a) / 0.2, (b - tsec) / 0.2)
                canvas = Image.new("RGB", (W, H), (0, 0, 0)); canvas.paste(im, (240, 0))
                fr = Image.blend(fr, canvas, alpha)
        if tsec >= CLIP:
            fr = Image.blend(fr, Image.new("RGB", fr.size, (0, 0, 0)), min(1, (tsec - CLIP) / 1.5) * 0.5)
        fr = fr.convert("RGBA")
        if tsec < TITLE_S:
            a_ = min(1.0, tsec / 0.4, (TITLE_S - tsec) / 0.5)
            c2 = card.copy(); c2.putalpha(c2.getchannel("A").point(lambda v: int(v * a_))); fr.alpha_composite(c2, (0, 0))
        for a, b, c in caps:
            if a <= tsec < b:
                if c not in capims:
                    capims.clear(); capims[c] = cap_img(c)
                fr.alpha_composite(capband, (0, H - 190)); fr.alpha_composite(capims[c], (0, 890))
                break
        fr.alpha_composite(credit, (0, 1030))
        enc.stdin.write(fr.convert("RGB").tobytes()); fi_ += 1
        if fi_ % 900 == 0:
            print(f"  frame {fi_}/{NT}", flush=True)
    enc.stdin.close(); enc.wait()
    dec.stdout.close(); dec.kill(); dec.wait()
    # logo slates / cutaways: seconds of base footage (no inserts) in runs of >= 2 s without any face
    cap1 = __import__("cv2").VideoCapture(str(OUT / "base.mp4")); run_, nof = 0, 0.0
    for s_ in range(int(CLIP)):
        cap1.set(0, (s_ + 0.5) * 1000); ok, img = cap1.read()
        if ok and not esf.faces(img):
            run_ += 1
        else:
            nof += run_ if run_ >= 2 else 0; run_ = 0
    nof += run_ if run_ >= 2 else 0
    cap1.release()
    ovj = json.loads((OUT / "overlays.json").read_text()); ovj["no_face_runs_s"] = float(nof)
    (OUT / "overlays.json").write_text(json.dumps(ovj, indent=1))
    (OUT / "render.json").write_text(json.dumps({"format": "long", "clip": CLIP, "total": TOTAL, "images": "automatic checks only (not human review)"}, indent=1))
    print("RENDERED", OUT / "final.mp4")
