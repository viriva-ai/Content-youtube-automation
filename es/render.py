"""v1-style renderer (port of emotional_test/v3/make.py, which is a 1:1 port of the approved v1).

Project layout (projects/<id>/):
  config.json   src, segs [[start,end,cx,cy,cw(,bg_from_crop)]], voices, lines, title (2 lines), credit,
                closing, inserts [[image, start, end]], image_prompts {image: scene}
  images/       AI inserts (4:3) + review.json
  tts/          Kokoro lines + timeline.json          (stage: tts)
  out/          base.mp4, mix_raw.wav, final.mp4       (stage: render)  - never committed
Style: 1080x1920, pink-purple band left empty because YouTube Shorts CC sits on top, hook title in the
lower black area at y=1170, 1080x845 speaker panel at y=300 over a blurred copy, captions at
y=1460, credit at y=1840, 1080x600 letterboxed inserts at y=540 so they end above the hook title, with 8% slow zoom and 0.2 s fades,
generated Am-F-C-G piano/pad with ducking, 2.5 s held ending with darken + closing caption, loudnorm -14.
"""
import glob, json, os, pathlib, subprocess
from .common import ROOT
from . import inserts as insert_rules

END = 2.5; FPS = 30; SR = 48000


def _load(project):
    P = pathlib.Path(project).resolve()
    C = json.loads((P / "config.json").read_text(encoding="utf-8"))
    src = pathlib.Path(C["src"])
    C["_src"] = str(src if src.is_absolute() else (P / src))
    offs, t = [], 0.0
    for sg in C["segs"]:
        offs.append((sg[0], sg[1], t)); t += sg[1] - sg[0]
    return P, C, offs, round(t, 3)


def _map(offs, ts):
    for s, e, o in offs:
        if s - 0.05 <= ts <= e + 0.05:
            return o + (ts - s)
    raise ValueError(f"line time {ts} is outside every segment")


def tts(project):
    import numpy as np, soundfile as sf
    from kokoro_onnx import Kokoro
    P, C, offs, CLIP = _load(project)
    kd = pathlib.Path(os.environ.get("KOKORO_DIR", ROOT / "models" / "kokoro"))
    k = Kokoro(str(kd / "kokoro-v1.0.onnx"), str(kd / "voices-v1.0.bin"))
    TT = P / "tts"; TT.mkdir(exist_ok=True)

    def trim(a, sr):
        idx = np.where(np.abs(a) > 0.01)[0]
        if len(idx) == 0:
            return a
        return a[max(0, idx[0] - int(0.03 * sr)):min(len(a), idx[-1] + int(0.08 * sr))]
    L = C["lines"]; out = []; prev_end = 0.0
    for i, ln in enumerate(L):
        s, e, spk, txt = ln[:4]; say = ln[4] if len(ln) > 4 else txt
        v, sp = C["voices"][spk]
        ms, me = _map(offs, s), _map(offs, e)
        nxt = _map(offs, L[i + 1][0]) if i + 1 < len(L) else me
        start = max(ms, prev_end + 0.12)
        avail = max(me, nxt) - start + (0.35 if i + 1 < len(L) else 0)
        avail = min(avail, CLIP - start) if i + 1 == len(L) else avail
        avail = max(avail, 0.25)  # overlapping Whisper lines can leave no room; speed then caps at 1.3
        for _ in range(4):
            a, sr = k.create(say, voice=v, speed=sp, lang="en-us"); a = trim(a, sr); d = len(a) / sr
            if d <= avail or sp >= 1.3:
                break
            sp = min(1.3, sp * d / avail * 1.02)
        sf.write(str(TT / f"l{i:02d}.wav"), a, sr)
        out.append({"i": i, "spk": spk, "voice": v, "speed": round(sp, 3), "start": round(start, 3), "dur": round(d, 3),
                    "slot_end": round(me, 3), "text": txt, "src": [s, e]})
        prev_end = start + d
    (TT / "timeline.json").write_text(json.dumps(out, indent=1))
    print("CLIP", CLIP, "lines", len(out))
    return out


def _music(N, TOTAL, C):
    import numpy as np

    def note(f, dur, amp=1.0):
        n = int(dur * SR); tt = np.arange(n) / SR
        env = np.exp(-tt * 2.2) * (1 - np.exp(-tt * 80))
        w = np.sin(2 * np.pi * f * tt) + 0.35 * np.sin(2 * np.pi * 2 * f * tt) * np.exp(-tt * 3) + 0.12 * np.sin(2 * np.pi * 3 * f * tt) * np.exp(-tt * 5)
        return (w * env * amp).astype(np.float32)
    mid = lambda q: 440 * 2 ** ((q - 69) / 12)
    chords = C.get("chords", [[57, 60, 64], [53, 57, 60], [48, 52, 55], [55, 59, 62]]); bpm = C.get("bpm", 68)
    beat = 60 / bpm; bar = 4 * beat
    mus = np.zeros(N, np.float32); pad = np.zeros(N, np.float32)
    for b in range(int(TOTAL / bar) + 1):
        ch = chords[b % 4]; t0 = b * bar
        pat = [ch[0], ch[1], ch[2] + 12, ch[1] + 12, ch[2], ch[1] + 12, ch[2] + 12, ch[0] + 12]
        for j, q in enumerate(pat):
            s = int((t0 + j * beat / 2) * SR)
            if s >= N:
                break
            nn = note(mid(q), 2.5, 0.22 if j else 0.3); mus[s:s + len(nn)] += nn[:N - s]
        s = int(t0 * SR); n = min(int(bar * SR * 1.2), N - s)
        if n > 0:
            tt = np.arange(n) / SR; env = np.minimum(1, tt / 1.2) * np.minimum(1, (n / SR - tt) / 1.0)
            p = sum(np.sin(2 * np.pi * mid(q - 12) * tt) * 0.5 + np.sin(2 * np.pi * mid(q - 12) * 1.003 * tt) * 0.5 for q in ch) / 3
            pad[s:s + n] += (p * env * 0.12).astype(np.float32)
    rev = mus.copy()
    for dl, g in [(0.113, 0.35), (0.173, 0.28), (0.241, 0.22), (0.337, 0.16)]:
        kk = int(dl * SR); rev[kk:] += mus[:-kk] * g
    music = rev + pad
    return music / (np.abs(music).max() + 1e-9)


def _font(sz, bold=True):
    c = glob.glob("/usr/share/fonts/**/Poppins-Bold.ttf", recursive=True) + glob.glob("/usr/share/fonts/**/Montserrat-Bold.ttf", recursive=True) + ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
    if not bold:
        c = glob.glob("/usr/share/fonts/**/Poppins-Medium.ttf", recursive=True) + ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    from PIL import ImageFont
    return ImageFont.truetype(c[0], sz)


def render(project, allow_unreviewed_images=False, auto_checked=False):
    import numpy as np, soundfile as sf
    from PIL import Image, ImageDraw
    P, C, offs, CLIP = _load(project)
    TOTAL = CLIP + END
    errs = insert_rules.check(C["inserts"], CLIP)
    if errs:
        raise SystemExit("insert rules failed (v1 style): " + "; ".join(errs))
    rv = json.loads((P / "images" / "review.json").read_text()) if (P / "images" / "review.json").exists() else {}
    if auto_checked and not allow_unreviewed_images:
        # Automated-checks mode (daily engine): every insert must pass images.validate and match the checked file.
        # This is NOT human approval; it is recorded separately in out/render.json.
        from .images import file_sha
        rows = {r_["image"]: r_ for r_ in rv.get("images", [])}
        for n_, _, _ in C["inserts"]:
            row = rows.get(n_) or {}
            if row.get("auto") != "pass":
                raise SystemExit(f"{n_} did not pass the automatic image checks: " + "; ".join(row.get("problems", []) or ["missing"]))
            if not row.get("sha256") or file_sha(P / "images" / n_) != row["sha256"]:
                raise SystemExit(f"{n_} changed after the automatic image check; re-run images review")
        allow_unreviewed_images = None  # skip the human-approval block below
    if allow_unreviewed_images is False and not rv.get("all_human_ok"):
        raise SystemExit("images/review.json is not human-approved; run 'python -m es images review' and set human_ok "
                         "(or pass --preview for a private preview render)")
    if allow_unreviewed_images is False:
        from .images import file_sha
        rows = {r_["image"]: r_ for r_ in rv.get("images", [])}
        for n_, _, _ in C["inserts"]:
            want = (rows.get(n_) or {}).get("sha256")
            if not want or file_sha(P / "images" / n_) != want:
                raise SystemExit(f"{n_} is not the exact file a human approved (sha256 mismatch or missing); re-run images review")
    OUT = P / "out"; OUT.mkdir(exist_ok=True)
    tl = json.loads((P / "tts" / "timeline.json").read_text())
    N = int(TOTAL * SR); voice = np.zeros(N, np.float32)
    for o in tl:
        a, sr = sf.read(str(P / "tts" / f"l{o['i']:02d}.wav"), dtype="float32")
        if sr != SR:
            x = np.linspace(0, len(a) - 1, int(len(a) * SR / sr)); a = np.interp(x, np.arange(len(a)), a).astype(np.float32)
        s = int(o["start"] * SR); voice[s:s + len(a)] += a[:N - s]
    voice /= (np.abs(voice).max() + 1e-9); voice *= 0.9
    music = _music(N, TOTAL, C)
    fade = np.ones(N, np.float32); fi = int(1.0 * SR); fade[:fi] = np.linspace(0, 1, fi); fo = int(2.5 * SR); fade[-fo:] = np.linspace(1, 0, fo)
    env = np.convolve(np.abs(voice), np.ones(2400) / 2400, mode="same"); duck = np.where(env > 0.01, 0.13, 0.22)
    duck = np.convolve(duck, np.ones(4800) / 4800, mode="same")
    mix = voice + music * duck * fade; mix /= np.abs(mix).max() + 1e-9; mix *= 0.95
    sf.write(str(OUT / "mix_raw.wav"), np.stack([mix, mix], 1), SR)
    SEGS = C["segs"]; SRC = C["_src"]
    ins = " ".join(f"-ss {sg[0]} -t {sg[1] - sg[0]:.3f} -i '{SRC}'" for sg in SEGS)
    fc = ""
    for i, (s, e, cx, cy, cw, *opt) in enumerate(SEGS):
        ch = round(cw * 610 / 780)
        bgsrc = f"crop={cw}:{ch}:{cx}:{cy}," if opt else ""
        fc += (f"[{i}:v]fps={FPS},setpts=PTS-STARTPTS,split[a{i}][b{i}];[a{i}]{bgsrc}scale=-2:1920,crop=1080:1920,boxblur=30:3,"
               f"eq=brightness=-0.18:saturation=0.7[bg{i}];[b{i}]crop={cw}:{ch}:{cx}:{cy},scale=1080:845:flags=lanczos[fg{i}];"
               f"[bg{i}][fg{i}]overlay=0:300,setsar=1[v{i}];")
    fc += "".join(f"[v{i}]" for i in range(len(SEGS))) + f"concat=n={len(SEGS)}:v=1:a=0,trim=0:{CLIP},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={END}[out]"
    print("audio mix done; building base video", flush=True)
    subprocess.run(f'ffmpeg -nostdin -y -v error {ins} -filter_complex "{fc}" -map "[out]" -an -c:v libx264 -preset veryfast -crf 16 "{OUT}/base.mp4"', shell=True, check=True)
    g = np.zeros((300, 1080, 4), np.uint8)
    x = np.linspace(0, 1, 1080)[None, :]; y = np.linspace(0, 1, 300)[:, None]
    c1 = np.array([255, 79, 154]); c2 = np.array([122, 47, 247]); mixc = (x * 0.75 + y * 0.25)[..., None]
    g[..., :3] = (c1 * (1 - mixc) + c2 * mixc).astype(np.uint8); g[..., 3] = 255
    band = Image.fromarray(g, "RGBA")
    # Leave the top band empty. YouTube Shorts closed captions are drawn over it.
    f1 = _font(56)
    title_im = Image.new("RGBA", (1080, 180), (0, 0, 0, 0)); dt = ImageDraw.Draw(title_im)
    for k_, line in enumerate(C["title"]):
        w = dt.textlength(line, font=f1); assert w < 1040, line
        dt.text(((1080 - w) / 2, 8 + k_ * 72), line, font=f1, fill="white", stroke_width=3, stroke_fill=(60, 0, 90))
    credit = Image.new("RGBA", (1080, 60), (0, 0, 0, 0)); dc = ImageDraw.Draw(credit); fc_ = _font(26, False)
    ct = C["credit"]; assert dc.textlength(ct, font=fc_) < 1060, "credit line too long"
    dc.text(((1080 - dc.textlength(ct, font=fc_)) / 2, 14), ct, font=fc_, fill=(255, 255, 255, 190))
    fcap = _font(70)

    def cap_img(text):
        im = Image.new("RGBA", (1080, 200), (0, 0, 0, 0)); dd = ImageDraw.Draw(im)
        words = text.split(); lines = [text]
        if dd.textlength(text, font=fcap) > 980:
            h = len(words) // 2; lines = [" ".join(words[:h]), " ".join(words[h:])]
        for j, l in enumerate(lines):
            w = dd.textlength(l, font=fcap); dd.text(((1080 - w) / 2, 10 + j * 88), l, font=fcap, fill="white", stroke_width=6, stroke_fill="black")
        return im
    caps = []
    for o in tl:
        words = o["text"].split(); chunks = []; cur = []
        for w_ in words:
            cur.append(w_)
            if len(cur) >= 3 or w_[-1] in ".?!,":
                chunks.append(" ".join(cur)); cur = []
        if cur:
            chunks.append(" ".join(cur))
        tot = sum(len(c) + 2 for c in chunks); t_ = o["start"]
        for c in chunks:
            dur = o["dur"] * (len(c) + 2) / tot; caps.append((t_, t_ + dur, c)); t_ += dur
    caps.append((CLIP + 0.3, TOTAL, C["closing"]))
    capims = {c: cap_img(c) for _, _, c in caps}
    INS = [tuple(i) for i in C["inserts"]]
    insimgs = {n: Image.open(P / "images" / n).convert("RGB").resize((1080, 600), Image.LANCZOS) for n, _, _ in INS}
    (OUT / "overlays.json").write_text(json.dumps({"captions": caps, "inserts": INS, "clip": CLIP, "segs": SEGS}, indent=1))
    dec = subprocess.Popen(f'ffmpeg -nostdin -v error -i "{OUT}/base.mp4" -f rawvideo -pix_fmt rgb24 -', shell=True, stdout=subprocess.PIPE)
    enc = subprocess.Popen(f'ffmpeg -nostdin -y -v error -f rawvideo -pix_fmt rgb24 -s 1080x1920 -r {FPS} -i - -i "{OUT}/mix_raw.wav" '
                           f'-af loudnorm=I=-14:TP=-1.5:LRA=11 -ar 48000 -c:v libx264 -preset medium -crf 19 -pix_fmt yuv420p '
                           f'-c:a aac -b:a 192k -movflags +faststart -shortest "{OUT}/final.mp4"', shell=True, stdin=subprocess.PIPE)
    fs = 1080 * 1920 * 3; fi_ = 0; last = None; NT = int(round(TOTAL * FPS))
    while fi_ < NT:
        buf = dec.stdout.read(fs)
        if len(buf) < fs:
            if last is None:
                break
            buf = last
        last = buf
        tsec = fi_ / FPS
        fr = Image.frombuffer("RGB", (1080, 1920), buf)
        for n, a, b in INS:
            if a <= tsec < b:
                p = (tsec - a) / (b - a); z = 1.0 + 0.08 * p
                src = insimgs[n]; iw = int(1080 * z); ih = int(600 * z)
                im = src.resize((iw, ih), Image.BILINEAR).crop(((iw - 1080) // 2, (ih - 600) // 2, (iw - 1080) // 2 + 1080, (ih - 600) // 2 + 600))
                alpha = min(1, (tsec - a) / 0.2, (b - tsec) / 0.2)
                canvas = Image.new("RGB", (1080, 1920), (0, 0, 0)); canvas.paste(im, (0, 540))
                fr = Image.blend(fr, canvas, alpha)
        if tsec >= CLIP:
            dk = min(1, (tsec - CLIP) / 1.5) * 0.45
            fr = Image.blend(fr, Image.new("RGB", fr.size, (0, 0, 0)), dk)
        fr = fr.convert("RGBA")
        fr.alpha_composite(band, (0, 0)); fr.alpha_composite(title_im, (0, 1170)); fr.alpha_composite(credit, (0, 1840))
        for a, b, c in caps:
            if a <= tsec < b:
                fr.alpha_composite(capims[c], (0, 1460))
        enc.stdin.write(fr.convert("RGB").tobytes()); fi_ += 1
        if fi_ % 300 == 0:
            print(f"  frame {fi_}/{NT}", flush=True)
    enc.stdin.close(); enc.wait()
    dec.stdout.close(); dec.kill(); dec.wait()  # base.mp4 can be longer than TOTAL: never block on a full pipe
    if enc.returncode != 0:
        raise SystemExit(f"encoder failed ({enc.returncode})")
    print("frames", fi_, "CLIP", CLIP, "->", OUT / "final.mp4")
    return OUT / "final.mp4"
