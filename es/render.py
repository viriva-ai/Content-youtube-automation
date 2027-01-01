"""v1-style renderer (port of emotional_test/v3/make.py, which is a 1:1 port of the approved v1).

Project layout (projects/<id>/):
  config.json   src, segs [[start,end,cx,cy,cw(,bg_from_crop)]], voices, lines, title (2 lines), credit,
                closing, inserts [[image, start, end]], image_prompts {image: scene}
  images/       AI inserts (4:3) + review.json
  tts/          Kokoro lines + timeline.json          (stage: tts)
  out/          base.mp4, mix_raw.wav, final.mp4       (stage: render)  - never committed
Style: 1080x1920, pink-purple band left empty because YouTube Shorts CC sits on top, hook title in the
lower black area at y=1170, 1080x845 speaker panel at y=300 over a blurred copy (saturated cinematic grade), bold
captions centred on the frame middle (CAPTION_CY=980, on a soft dark plate), credit at y=1840, 1080x600 letterboxed
inserts at y=540 so they end above the hook title, with 8% slow zoom and 0.2 s fades,
real CC0 emotional piano music from assets/music (fallback: generated Am-F-C-G piano/pad) with ducking and an ending
swell, 2.5 s held ending with darken + closing caption, loudnorm -14.
"""
import glob, hashlib, json, os, pathlib, re, subprocess
from .common import ROOT
from . import inserts as insert_rules

END = 2.5; FPS = 30; SR = 48000
CAPTION_CY = 980          # vertical centre of the spoken captions (frame middle); top 300 px stays empty for Shorts CC
MUSIC_DIR = ROOT / "assets" / "music"
GRADE = "eq=saturation=1.25:contrast=1.08:brightness=0.02,colorbalance=rs=0.04:bs=-0.04:rm=0.02:bm=-0.02"


def _load(project):
    P = pathlib.Path(project).resolve()
    C = json.loads((P / "config.json").read_text(encoding="utf-8"))
    src = pathlib.Path(C["src"])
    C["_src"] = str(src if src.is_absolute() else (P / src))
    offs, t = [], 0.0
    for sg in C["segs"]:
        offs.append((sg[0], sg[1], t)); t += sg[1] - sg[0]
    return P, C, offs, round(t, 3)


LINE_EDGE_PAD = 0.5       # es/draft.py window_lines(pad=0.5): a line may start/end up to 0.5 s past the window edge


def _map(offs, ts):
    """Map a source time onto the concatenated segment timeline.

    Lines fully inside a segment (0.05 s tolerance) map linearly. draft.window_lines keeps English segments that
    overlap the chosen window and clips them to the window +-0.5 s, so a line can legitimately start up to 0.5 s
    before the first segment or end up to 0.5 s after the last one (e.g. oma5aRQWyu8: line 3.5, segment 4.0-57.31).
    Such an edge time is clamped to that segment edge. Anything farther outside every segment still raises."""
    for s, e, o in offs:
        if s - 0.05 <= ts <= e + 0.05:
            return o + (ts - s)
    best = None
    for s, e, o in offs:
        if s - LINE_EDGE_PAD - 0.01 <= ts < s - 0.05:
            cand = (s - ts, o)
        elif e + 0.05 < ts <= e + LINE_EDGE_PAD + 0.01:
            cand = (ts - e, o + (e - s))
        else:
            continue
        if best is None or cand[0] < best[0]:
            best = cand
    if best is not None:
        return round(best[1], 3)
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
        sp = paced_speed(sp)
        ms, me = _map(offs, s), _map(offs, e)
        nxt = _map(offs, L[i + 1][0]) if i + 1 < len(L) else me
        start = max(ms, prev_end + 0.12)
        avail = max(me, nxt) - start + (0.35 if i + 1 < len(L) else 0)
        avail = min(avail, CLIP - start) if i + 1 == len(L) else avail
        avail = max(avail, 0.25)  # overlapping Whisper lines can leave no room; speed then caps at 1.3
        for _ in range(4):
            a, sr = speak(k, say, v, sp, trim); d = len(a) / sr
            if d <= avail or sp >= 1.3:
                break
            sp = min(1.3, max(sp + 0.01, sp * d / avail * 1.02))
        sf.write(str(TT / f"l{i:02d}.wav"), a, sr)
        out.append({"i": i, "spk": spk, "voice": v, "speed": round(sp, 3), "start": round(start, 3), "dur": round(d, 3),
                    "slot_end": round(me, 3), "text": txt, "src": [s, e]})
        prev_end = start + d
    (TT / "timeline.json").write_text(json.dumps(out, indent=1))
    print("CLIP", CLIP, "lines", len(out))
    return out


def paced_speed(sp):
    """Measured, emotional base pacing: ~0.94x of the configured speed, kept inside 0.92-0.96 when the
    configured speed is around natural (and always inside Kokoro's 0.5..2.0 guard)."""
    sp = float(sp)
    if sp >= 0.92:
        sp = min(0.96, max(0.92, sp * 0.94)) if sp <= 1.02 else sp * 0.94
    return round(min(2.0, max(0.5, sp)), 3)


_CLAUSE = re.compile(r"(\.{3}|\u2026|[.!?;:\u2014\u2013]|,(?=\s))\s*")
_PAUSE_S = {"...": 0.34, "\u2026": 0.34, ".": 0.26, "!": 0.26, "?": 0.26, ";": 0.18, ":": 0.16, "\u2014": 0.2, "\u2013": 0.18, ",": 0.11}


def split_clauses(text):
    """[(clause_text, pause_after_s)]: natural micro-pauses at sentence ends, ellipses, dashes, semicolons, commas."""
    out, pos = [], 0
    for m in _CLAUSE.finditer(text):
        piece = text[pos:m.end()].strip()
        if piece:
            out.append([piece, _PAUSE_S.get(m.group(1), 0.15)])
        pos = m.end()
    tail = text[pos:].strip()
    if tail:
        out.append([tail, 0.0])
    if not out:
        out = [[text, 0.0]]
    out[-1][1] = 0.0
    return [tuple(x) for x in out]


def speak(k, say, voice, speed, trim):
    """Kokoro synthesis clause by clause with short silences between clauses (same voice/speed)."""
    import numpy as np
    parts = split_clauses(say)
    chunks, sr = [], 24000
    for j, (piece, pause) in enumerate(parts):
        a, sr = k.create(piece, voice=voice, speed=speed, lang="en-us")
        a = trim(np.asarray(a, np.float32), sr)
        chunks.append(a)
        if pause and j + 1 < len(parts):
            chunks.append(np.zeros(int(pause * sr), np.float32))
    return (np.concatenate(chunks) if chunks else np.zeros(1, np.float32)), sr


def _synth_music(N, TOTAL, C):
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



def music_tracks():
    if not MUSIC_DIR.is_dir():
        return []
    return sorted(p for p in MUSIC_DIR.iterdir() if p.suffix.lower() in (".ogg", ".mp3", ".m4a", ".wav", ".flac"))


def project_key(C, P=None):
    return str((C.get("source_meta") or {}).get("id") or (P.name if P is not None else C.get("src", "")))


def pick_style(C, P=None, kind="short", persist=True):
    """Theme + track for this project (es/style.py): never the previous Short's theme or track."""
    from . import style
    if "_style" not in C:
        C["_style"] = style.choose(project_key(C, P), music_tracks(), forced_theme=C.get("theme"),
                                   forced_track=C.get("music"), kind=kind, persist=persist)
    return C["_style"]


def pick_track(C, P=None):
    """Track chosen by the non-repeating rotation (es/style.py); a project can force one with "music"."""
    tracks = music_tracks()
    if not tracks:
        return None
    if C.get("music"):
        for t in tracks:
            if t.name == C["music"] or t.stem == C["music"]:
                return t
    kind = "long" if C.get("format") == "long" else "short"
    name = pick_style(C, P, kind=kind, persist=not C.get("_preview")).get("track")
    for t in tracks:
        if t.name == name:
            return t
    key = project_key(C, P)
    return tracks[int(hashlib.sha1(key.encode()).hexdigest(), 16) % len(tracks)]


def _decode(path):
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "2", "-ar", str(SR), "-"],
                         capture_output=True, check=True).stdout
    a = np.frombuffer(raw, np.float32).reshape(-1, 2).copy()
    # trim quiet lead-in and the faded tail so loop joins do not dip
    hop = int(0.1 * SR)
    n = len(a) // hop
    if n > 20:
        db = 20 * np.log10(np.sqrt((a[:n * hop].reshape(n, hop, 2) ** 2).mean((1, 2))) + 1e-9)
        loud = db > np.median(db) - 12
        idx = np.where(loud)[0]
        if len(idx):
            a = a[idx[0] * hop:(idx[-1] + 1) * hop]
    return a


def _music(N, TOTAL, C, project=None):
    """Real CC0 emotional piano from assets/music (stereo, looped with 2 s equal-power crossfades);
    the generated piano/pad is only a fallback when assets/music has no audio files.
    Returns float32 (N, 2)."""
    import numpy as np
    track = pick_track(C, project)
    a = None
    if track is not None:
        try:
            a = _decode(track)
        except Exception as ex:  # unreadable file -> fallback, never crash a render
            print("music decode failed, using generated fallback:", ex)
    if a is None or len(a) < SR:
        m = _synth_music(N, TOTAL, C)
        C["_music_track"] = "generated_fallback"
        return np.stack([m, m], 1)
    xf = int(2.0 * SR)
    if len(a) >= N:
        out = a[:N].copy()
        fo = min(int(1.5 * SR), N)  # ease the cut at the end of a track that is longer than the video
        out[-fo:] *= np.linspace(1, 0, fo, dtype=np.float32)[:, None] ** 0.7
    else:
        fi = min(int(0.4 * SR), len(a) // 4)  # short fade-in of the trimmed start (the mix also fades in over 1 s)
        a[:fi] *= np.linspace(0, 1, fi, dtype=np.float32)[:, None]
        fo = min(int(0.6 * SR), len(a) // 4)
        a[-fo:] *= np.linspace(1, 0, fo, dtype=np.float32)[:, None]
        out = a.copy()
        while len(out) < N:
            x = min(xf, len(out) // 2, len(a) // 2)
            t = np.linspace(0, np.pi / 2, x, dtype=np.float32)[:, None]
            join = out[-x:] * np.cos(t) + a[:x] * np.sin(t)
            out = np.concatenate([out[:-x], join, a[x:]])
        out = out[:N]
    rms = float(np.sqrt(np.mean(out ** 2))) + 1e-9
    out = out / rms * 0.10  # consistent bed level across tracks before ducking
    pk = float(np.abs(out).max())
    if pk > 0.9:
        out *= 0.9 / pk
    C["_music_track"] = track.name
    return out.astype(np.float32)


def warm_voice(voice):
    """Gentle cleanup/warmth for the Kokoro voice: high-pass 80 Hz, light low warmth, soft compression."""
    import numpy as np, soundfile as sf, tempfile
    with tempfile.TemporaryDirectory() as d:
        src, dst = pathlib.Path(d) / "v.wav", pathlib.Path(d) / "w.wav"
        sf.write(str(src), voice, SR)
        af = ("highpass=f=80,bass=g=2.5:f=180:w=0.6,treble=g=-1.5:f=7500,"
              "acompressor=threshold=0.125:ratio=2.5:attack=8:release=160:makeup=1.6")
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(src), "-af", af, "-ar", str(SR), str(dst)], check=True)
        w, _ = sf.read(str(dst), dtype="float32")
    if w.ndim == 2:
        w = w.mean(1)
    if len(w) < len(voice):
        w = np.concatenate([w, np.zeros(len(voice) - len(w), np.float32)])
    return w[:len(voice)].astype(np.float32)


def mix_audio(voice, music, CLIP, short=True):
    """Voice + music: music quiet under speech, lifts in pauses, swells through the 2.5 s held ending, then fades."""
    import numpy as np
    N = len(voice)
    if music.ndim == 1:
        music = np.stack([music, music], 1)
    env = np.convolve(np.abs(voice), np.ones(2400) / 2400, mode="same")
    under, pause = (0.24, 0.46) if short else (0.20, 0.42)
    duck = np.where(env > 0.008, under, pause).astype(np.float32)
    k = np.hanning(int(0.25 * SR)); k /= k.sum()
    duck = np.convolve(duck, k, mode="same").astype(np.float32)
    gain = np.ones(N, np.float32)
    fi = int(1.0 * SR); gain[:fi] = np.linspace(0, 1, fi)
    c0 = min(N, int(CLIP * SR))
    if c0 < N:  # ending swell: rise to ~1.8x over the held ending
        n_end = N - c0
        rise = min(n_end, int(1.6 * SR))  # swell up over the first ~1.6 s of the held ending, hold, fade at the very end
        g = np.ones(n_end, np.float32); g[:rise] = np.linspace(1.0, 2.0, rise)
        g[rise:] = 2.0
        gain[c0:] *= g
    fo = int(0.7 * SR); gain[-fo:] *= np.linspace(1, 0, fo).astype(np.float32) ** 1.5
    st = np.stack([voice, voice], 1)
    mix = st + music[:N] * (duck * gain)[:, None]
    mix /= np.abs(mix).max() + 1e-9
    return (mix * 0.95).astype(np.float32)


def _font(sz, bold=True):
    c = glob.glob("/usr/share/fonts/**/Poppins-Bold.ttf", recursive=True) + glob.glob("/usr/share/fonts/**/Montserrat-Bold.ttf", recursive=True) + ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
    if not bold:
        c = glob.glob("/usr/share/fonts/**/Poppins-Medium.ttf", recursive=True) + ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    from PIL import ImageFont
    return ImageFont.truetype(c[0], sz)




def _to_sr(a, sr):
    import numpy as np
    if getattr(a, "ndim", 1) == 2:
        a = a.mean(1)
    if sr != SR:
        x = np.linspace(0, len(a) - 1, int(len(a) * SR / sr)); a = np.interp(x, np.arange(len(a)), a)
    return np.asarray(a, np.float32)


def _text_mask_filter(C, theme, panel_h):
    """FFmpeg filter fragment to cover a detected burned-in text band with a soft theme-matched band.
    Strictly enforces <= 22% of panel height and never touches the top 300 px band."""
    tm = C.get("text_mask") or {}
    if not tm:
        return ""
    y0f = float(tm.get("y0_frac", 0.0))
    y1f = float(tm.get("y1_frac", 0.0))
    if y1f <= y0f or (y1f - y0f) > 0.225:
        return ""
    my = max(0, int(round(y0f * panel_h)))
    mh = max(2, int(round((y1f - y0f) * panel_h)))
    if my + mh > panel_h:
        mh = max(2, panel_h - my)
    c0 = (theme.get("band") or [(24, 18, 36)])[0]
    hex_c = f"0x{int(c0[0]):02x}{int(c0[1]):02x}{int(c0[2]):02x}"
    # Soft feathered edges (6 px top/bottom at 0.45 opacity) + solid theme-matched cover (0.94 opacity)
    parts = []
    if my >= 6:
        parts.append(f"drawbox=x=0:y={my - 6}:w=iw:h=6:color={hex_c}@0.45:t=fill")
    parts.append(f"drawbox=x=0:y={my}:w=iw:h={mh}:color={hex_c}@0.94:t=fill")
    if my + mh + 6 <= panel_h:
        parts.append(f"drawbox=x=0:y={my + mh}:w=iw:h=6:color={hex_c}@0.45:t=fill")
    return "," + ",".join(parts)


def theme_band(theme):
    """Empty top 300 px band in the theme palette (never any text: YouTube Shorts CC sits there)."""
    import numpy as np
    from PIL import Image, ImageDraw
    g = np.zeros((300, 1080, 4), np.uint8)
    x = np.linspace(0, 1, 1080)[None, :]; y = np.linspace(0, 1, 300)[:, None]
    c1 = np.array(theme["band"][0]); c2 = np.array(theme["band"][1]); mixc = (x * 0.75 + y * 0.25)[..., None]
    g[..., :3] = (c1 * (1 - mixc) + c2 * mixc).astype(np.uint8); g[..., 3] = 255
    band = Image.fromarray(g, "RGBA")
    if theme.get("accent"):
        ImageDraw.Draw(band).rectangle((0, 294, 1080, 300), fill=tuple(theme["accent"]))
    return band


def theme_vignette(theme):
    """Per-pixel brightness mask (float HxW) for a subtle vignette, or None."""
    import numpy as np
    v = float(theme.get("vignette") or 0)
    if v <= 0:
        return None
    yy, xx = np.mgrid[0:1920, 0:1080].astype(np.float32)
    d = np.sqrt(((xx - 540) / 540) ** 2 + ((yy - 960) / 960) ** 2) / 1.4142
    m = 1.0 - v * np.clip((d - 0.45) / 0.55, 0, 1) ** 1.6
    return m.astype(np.float32)


def _apply_vignette(fr, mask):
    import numpy as np
    from PIL import Image
    a = np.asarray(fr, np.float32) * mask[..., None]
    return Image.fromarray(a.clip(0, 255).astype(np.uint8), "RGB")


def caption_free_thumbnail(project, dest, t=None):
    """Shorts thumbnail from a real-footage frame WITHOUT the centred captions.

    Takes the frame from out/base.mp4 (graded footage, no overlays), then adds the theme band, hook title,
    credit and vignette exactly as in the video, but no captions. t is an output-timeline time; default is a
    story moment with no AI insert on screen. Returns dest or None."""
    import numpy as np
    from PIL import Image, ImageDraw
    from . import style
    P = pathlib.Path(project).resolve()
    OUT = P / "out"
    base = OUT / "base.mp4"
    if not base.exists():
        return None
    C = json.loads((P / "config.json").read_text(encoding="utf-8"))
    ov = json.loads((OUT / "overlays.json").read_text()) if (OUT / "overlays.json").exists() else {}
    theme = style.theme_by_id(ov.get("theme") or C.get("theme") or THEMES_DEFAULT)
    start = float(ov.get("story_start") or 0.0); end = float(ov.get("clip") or 0.0)
    if t is None:
        ins = [(i[1], i[2]) for i in ov.get("inserts", [])]
        for cand in (2.0, 7.0, 10.0, 16.0, 20.0, 26.0, 30.0, 1.2):
            tt = start + cand
            if tt < end - 0.5 and all(not (a - 0.4 <= tt <= b + 0.4) for a, b in ins):
                t = tt
                break
        t = start + 1.0 if t is None else t
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{t:.2f}", "-i", str(base), "-frames:v", "1",
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    if len(raw) < 1080 * 1920 * 3:
        return None
    fr = Image.frombuffer("RGB", (1080, 1920), raw[:1080 * 1920 * 3])
    vg = theme_vignette(theme)
    if vg is not None:
        fr = _apply_vignette(fr, vg)
    fr = fr.convert("RGBA")
    fr.alpha_composite(theme_band(theme), (0, 0))
    f1 = _font(56)
    title_im = Image.new("RGBA", (1080, 180), (0, 0, 0, 0)); dt = ImageDraw.Draw(title_im)
    for k_, line in enumerate(C.get("title") or []):
        w = dt.textlength(line, font=f1)
        if w < 1040:
            dt.text(((1080 - w) / 2, 8 + k_ * 72), line, font=f1, fill="white", stroke_width=3,
                    stroke_fill=tuple(theme.get("title_stroke", (60, 0, 90))))
    fr.alpha_composite(title_im, (0, 1170))
    credit = Image.new("RGBA", (1080, 60), (0, 0, 0, 0)); dc = ImageDraw.Draw(credit); fc_ = _font(26, False)
    ct = C.get("credit") or ""
    if C.get("original_voice"):
        ct = ct.replace("English AI dub", "original voice, English subtitles")
    if ct and dc.textlength(ct, font=fc_) < 1060:
        dc.text(((1080 - dc.textlength(ct, font=fc_)) / 2, 14), ct, font=fc_, fill=(255, 255, 255, 190))
    fr.alpha_composite(credit, (0, 1840))
    dest = pathlib.Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fr.convert("RGB").save(dest, quality=92)
    return dest


THEMES_DEFAULT = "rose_editorial"



def original_timeline(C, offs):
    """Subtitle timeline from the English lines, timed to the source speech (no TTS)."""
    out = []
    for i, ln in enumerate(C.get("lines") or []):
        s, e, txt = float(ln[0]), float(ln[1]), str(ln[3])
        ms, me = _map(offs, s), _map(offs, e)
        if me <= ms:
            me = ms + 0.4
        out.append({"i": i, "spk": ln[2] if len(ln) > 2 else "s1", "start": round(ms, 3),
                    "dur": round(me - ms, 3), "slot_end": round(me, 3), "text": txt, "src": [s, e]})
    # Rolling captions overlap in time. End each subtitle when the next one starts so two lines are never drawn together.
    for i in range(len(out) - 1):
        nxt = out[i + 1]["start"]
        if out[i]["start"] + out[i]["dur"] > nxt > out[i]["start"]:
            out[i]["dur"] = round(nxt - out[i]["start"], 3)
    return merge_subtitle_sentences(out)


def _dedupe_join(a, b):
    """Join caption fragments, dropping a repeated prefix caused by rolling captions."""
    aw, bw = a.split(), b.split()
    maxk = min(len(aw), len(bw))
    for k in range(maxk, 0, -1):
        if [w.casefold().strip(".,?!") for w in aw[-k:]] == [w.casefold().strip(".,?!") for w in bw[:k]]:
            bw = bw[k:]
            break
    return " ".join(aw + bw).strip()


def merge_subtitle_sentences(tl):
    """Join consecutive caption fragments into whole sentences or clauses."""
    merged = []
    for o in tl:
        text = " ".join(str(o.get("text") or "").split())
        if not text:
            continue
        src_prev = merged[-1].get("src") if merged else None
        src_cur = o.get("src")
        overlaps = bool(src_prev and src_cur and float(src_cur[0]) < float(src_prev[1]) - 0.15)
        continues = merged and (overlaps or merged[-1]["text"].rstrip()[-1:] not in ".?!")
        if continues:
            prev = merged[-1]
            prev["text"] = _dedupe_join(prev["text"], text)
            prev["dur"] = round(float(o["start"]) + float(o["dur"]) - float(prev["start"]), 3)
        else:
            merged.append(dict(o, text=text))
    for i in range(len(merged) - 1):
        nxt = float(merged[i + 1]["start"])
        if float(merged[i]["start"]) + float(merged[i]["dur"]) > nxt > float(merged[i]["start"]):
            merged[i]["dur"] = round(nxt - float(merged[i]["start"]), 3)
    return merged


def original_story_audio(C, sr=SR):
    """Concatenated source audio for the story segments, lightly normalised. Keeps the speaker's real voice."""
    import numpy as np
    import subprocess, tempfile
    import soundfile as sf
    src = C["_src"]
    chunks = []
    for sg in C["segs"]:
        start, end = float(sg[0]), float(sg[1])
        dur = max(0.05, end - start)
        with tempfile.NamedTemporaryFile(suffix=".wav") as f:
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}",
                            "-i", src, "-vn", "-ac", "1", "-ar", str(sr), f.name], check=True)
            a, got = sf.read(f.name, dtype="float32")
        if a.ndim > 1:
            a = a.mean(axis=1)
        a = _to_sr(a, got)
        chunks.append(a.astype(np.float32))
    if not chunks:
        return np.zeros(1, np.float32)
    story = np.concatenate(chunks)
    # light normalisation: bring peaks toward 0.9 without heavy compression
    peak = float(np.abs(story).max() + 1e-9)
    story = story / peak * 0.9
    return story.astype(np.float32)



def build_subtitle_cues(tl):
    """Whole-line English subtitle cues: no time overlap, word-boundary wraps, at most 2 lines."""
    cues = []
    items = sorted(tl, key=lambda o: float(o["start"]))
    for i, o in enumerate(items):
        text = " ".join(str(o.get("text") or "").split())
        if not text:
            continue
        start = float(o["start"])
        end = start + float(o["dur"])
        if i + 1 < len(items):
            nxt = float(items[i + 1]["start"])
            if end > nxt:
                end = nxt
        if end <= start + 0.05:
            continue
        parts = _clause_parts(text)
        span = end - start
        weights = [max(1, len(x)) for x in parts]
        tot = sum(weights)
        t0 = start
        for j, part in enumerate(parts):
            t1 = end if j == len(parts) - 1 else t0 + span * weights[j] / tot
            if t1 > t0 + 0.05:
                cues.append([round(t0, 3), round(t1, 3), _wrap_two_lines(part)])
            t0 = t1
    # final overlap guard
    for i in range(len(cues) - 1):
        if cues[i][1] > cues[i + 1][0]:
            cues[i][1] = cues[i + 1][0]
    return [c for c in cues if c[1] > c[0] + 0.05]


def _clause_parts(text, limit=96):
    """Split a long sentence at sentence or clause punctuation, never inside a word."""
    import re
    text = " ".join(text.replace(">>", " ").split())
    if len(text) <= limit:
        return [text]
    bits = re.split(r"(?<=[.!?,;:])\s+", text)
    parts, cur = [], ""
    for b in bits:
        cand = (cur + " " + b).strip()
        if cur and len(cand) > limit:
            parts.append(cur)
            cur = b
        else:
            cur = cand
    if cur:
        parts.append(cur)
    out = []
    for part in parts:
        if len(part) <= limit:
            out.append(part)
            continue
        words = part.split()
        buf = []
        for w in words:
            if buf and len(" ".join(buf + [w])) > limit and w.lower() in {"and", "but", "so", "because", "when", "if"}:
                out.append(" ".join(buf))
                buf = [w]
            elif buf and len(" ".join(buf + [w])) > limit + 12:
                out.append(" ".join(buf))
                buf = [w]
            else:
                buf.append(w)
        if buf:
            out.append(" ".join(buf))
    return out or [text]


def _wrap_two_lines(text, width=42):
    """Wrap at word boundaries into at most 2 lines."""
    words = text.split()
    if len(text) <= width or len(words) < 2:
        return text
    best = None
    for i in range(1, len(words)):
        a, b = " ".join(words[:i]), " ".join(words[i:])
        if len(a) <= width and len(b) <= width:
            score = abs(len(a) - len(b))
            if best is None or score < best[0]:
                best = (score, a + chr(10) + b)
    if best:
        return best[1]
    # still too wide: keep two balanced lines even if slightly over width, never split a word
    mid = max(1, len(words) // 2)
    return " ".join(words[:mid]) + chr(10) + " ".join(words[mid:])



def cue_problems(cues, max_cps=21):
    """Problems in a rendered cue list: overlaps, partial words, fragments, too many lines, too fast."""
    problems = []
    prev_end = None
    for i, c in enumerate(cues):
        if len(c) < 3:
            continue
        a, b, text = float(c[0]), float(c[1]), str(c[2])
        if prev_end is not None and a < prev_end - 0.01:
            problems.append(f"cue {i+1} overlaps previous")
        prev_end = b
        words = text.split()
        if not words:
            problems.append(f"cue {i+1} empty")
            continue
        flat = " ".join(text.split())
        if flat[:1].islower() and i > 0:
            prev = " ".join(str(cues[i-1][2]).split())
            if prev[-1:] in ".?!":
                problems.append(f"cue {i+1} starts mid-sentence: {flat[:40]}")
        if len(words) < 2:
            problems.append(f"cue {i+1} fragment: {text[:40]}")
        if text.rstrip()[-1:] not in ".?!" and len(words) <= 4:
            problems.append(f"cue {i+1} fragment: {text[:40]}")
        dur = max(0.01, b - a)
        cps = len(text.replace(" ", "")) / dur
        if cps > max_cps:
            problems.append(f"cue {i+1} too fast ({cps:.1f} cps)")
        # partial word: token that is a single letter glued? check hyphen cuts
        if any(w.endswith("-") for w in words):
            problems.append(f"cue {i+1} partial word")
        import re
        if re.search(r"[a-z][A-Z]", text):
            problems.append(f"cue {i+1} partial word: {text[:40]}")
        if len(text.splitlines()) > 2:
            problems.append(f"cue {i+1} more than 2 lines")
    return problems


def render(project, allow_unreviewed_images=False, auto_checked=False, preview=False):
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
    if preview:
        C["_preview"] = True
    from . import style
    theme = style.theme_by_id(pick_style(C, P, "short", persist=not preview).get("theme"))
    # Original Felt Stories commentary: spoken intro before the story (first frame held) + spoken closing takeaway.
    INTRO, outro_audio, intro_audio, com = 0.0, None, None, None
    if not preview:
        from . import commentary as commentary_mod
        com = commentary_mod.ensure(P, C, "short")
        if com:
            iw, ow = commentary_mod.synth_files(P, C, com)
            if iw and ow:
                intro_audio, sr_i = sf.read(str(iw), dtype="float32")
                outro_audio, sr_o = sf.read(str(ow), dtype="float32")
                intro_audio = _to_sr(intro_audio, sr_i); outro_audio = _to_sr(outro_audio, sr_o)
                INTRO = round(0.25 + len(intro_audio) / SR + 0.35, 3)
    if outro_audio is not None:
        END_HOLD = max(END, 0.3 + len(outro_audio) / SR + 0.6)
    else:
        END_HOLD = END
    STORY_END = INTRO + CLIP
    TOTAL = STORY_END + END_HOLD
    original = bool(C.get("original_voice"))
    if original:
        tl = original_timeline(C, offs)
        (P / "tts").mkdir(exist_ok=True)
        (P / "tts" / "timeline.json").write_text(json.dumps(tl, indent=1))
    else:
        tl = json.loads((P / "tts" / "timeline.json").read_text())
    N = int(TOTAL * SR); voice = np.zeros(N, np.float32)
    if original:
        story = original_story_audio(C, SR)
        s = int(INTRO * SR)
        voice[s:s + len(story)] += story[:max(0, N - s)]
    else:
        for o in tl:
            a, sr = sf.read(str(P / "tts" / f"l{o['i']:02d}.wav"), dtype="float32")
            a = _to_sr(a, sr)
            s = int((o["start"] + INTRO) * SR); voice[s:s + len(a)] += a[:N - s]
    if intro_audio is not None:
        s = int(0.25 * SR); voice[s:s + len(intro_audio)] += intro_audio[:N - s]
    if outro_audio is not None:
        s = int((STORY_END + 0.3) * SR); voice[s:s + len(outro_audio)] += outro_audio[:N - s]
    voice = warm_voice(voice)
    voice /= (np.abs(voice).max() + 1e-9); voice *= 0.9
    music = _music(N, TOTAL, C, P)
    mix = mix_audio(voice, music, CLIP, short=True)
    sf.write(str(OUT / "mix_raw.wav"), mix, SR)
    SEGS = C["segs"]; SRC = C["_src"]
    ins = " ".join(f"-ss {sg[0]} -t {sg[1] - sg[0]:.3f} -i '{SRC}'" for sg in SEGS)
    fc = ""
    wide = C.get("layout") == "wide_full_frame"   # 31 Dec 2026: full source frame in the middle panel (no speaker crop)
    if wide:
        from .frames import probe as _probe, wide_geometry
        _sw, _sh, _ = _probe(SRC)
        WG = wide_geometry(_sw, _sh)
    for i, (s, e, cx, cy, cw, *opt) in enumerate(SEGS):
        ch = round(cw * 610 / 780)
        if wide:
            fg = f"scale={WG['scaled_w']}:{WG['scaled_h']}:flags=lanczos," + GRADE + _text_mask_filter(C, theme, WG["scaled_h"])
            ov = f"overlay={WG['x']}:{WG['y']}"
            fc += (f"[{i}:v]fps={FPS},setpts=PTS-STARTPTS,split[a{i}][b{i}];[a{i}]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=30:3,"
                   f"eq=brightness=-0.18:saturation=0.7[bg{i}];[b{i}]{fg}[fg{i}];"
                   f"[bg{i}][fg{i}]{ov},setsar=1[v{i}];")
            continue
        bgsrc = f"crop={cw}:{ch}:{cx}:{cy}," if opt else ""
        ins_px = int(theme.get("panel_inset") or 0)
        if ins_px:
            pw = 1080 - 2 * ins_px; ph = round(845 * pw / 1080)
            fg = (f"crop={cw}:{ch}:{cx}:{cy},scale={pw}:{ph}:flags=lanczos," + GRADE + _text_mask_filter(C, theme, ph))
            ov = f"overlay={ins_px}:{300 + (845 - ph) // 2}"
        else:
            fg = f"crop={cw}:{ch}:{cx}:{cy},scale=1080:845:flags=lanczos," + GRADE + _text_mask_filter(C, theme, 845)
            ov = "overlay=0:300"
        fc += (f"[{i}:v]fps={FPS},setpts=PTS-STARTPTS,split[a{i}][b{i}];[a{i}]{bgsrc}scale=-2:1920,crop=1080:1920,boxblur=30:3,"
               f"eq=brightness=-0.18:saturation=0.7[bg{i}];[b{i}]{fg}[fg{i}];"
               f"[bg{i}][fg{i}]{ov},setsar=1[v{i}];")
    inset = int(theme.get("panel_inset") or 0)
    if inset:  # subtle framing difference: slightly narrower panel over the blurred background
        fc = fc.replace("overlay=0:300,", f"overlay=0:300,")
    fc += ("".join(f"[v{i}]" for i in range(len(SEGS))) + f"concat=n={len(SEGS)}:v=1:a=0,trim=0:{CLIP},setpts=PTS-STARTPTS,"
           + f"tpad=stop_mode=clone:stop_duration={END_HOLD}[out]")
    print("audio mix done; building base video", flush=True)
    subprocess.run(f'ffmpeg -nostdin -y -v error {ins} -filter_complex "{fc}" -map "[out]" -an -c:v libx264 -preset veryfast -crf 16 "{OUT}/base.mp4"', shell=True, check=True)
    if INTRO > 0:
        # Hold the first frame for the spoken Felt Stories intro. (tpad start padding is unreliable after concat
        # in this ffmpeg build, so the hold is prepended in a second pass.)
        tmp = OUT / "base_story.mp4"
        (OUT / "base.mp4").replace(tmp)
        subprocess.run(f'ffmpeg -nostdin -y -v error -i "{tmp}" -vf "tpad=start_mode=clone:start_duration={INTRO}" '
                       f'-an -c:v libx264 -preset veryfast -crf 16 "{OUT}/base.mp4"', shell=True, check=True)
        tmp.unlink(missing_ok=True)
    band = theme_band(theme)
    vignette = theme_vignette(theme)
    # Leave the top band empty. YouTube Shorts closed captions are drawn over it.
    f1 = _font(56)
    title_im = Image.new("RGBA", (1080, 180), (0, 0, 0, 0)); dt = ImageDraw.Draw(title_im)
    for k_, line in enumerate(C["title"]):
        w = dt.textlength(line, font=f1); assert w < 1040, line
        dt.text(((1080 - w) / 2, 8 + k_ * 72), line, font=f1, fill="white", stroke_width=3, stroke_fill=tuple(theme.get("title_stroke", (60, 0, 90))))
    credit = Image.new("RGBA", (1080, 60), (0, 0, 0, 0)); dc = ImageDraw.Draw(credit); fc_ = _font(26, False)
    ct = C["credit"]
    if C.get("original_voice"):
        ct = ct.replace("English AI dub", "original voice, English subtitles")
    assert dc.textlength(ct, font=fc_) < 1060, "credit line too long"
    dc.text(((1080 - dc.textlength(ct, font=fc_)) / 2, 14), ct, font=fc_, fill=(255, 255, 255, 190))
    fcap = _font(74)

    def cap_img(text):
        from PIL import ImageFilter
        H_ = 260
        im = Image.new("RGBA", (1080, H_), (0, 0, 0, 0)); dd = ImageDraw.Draw(im)
        fnt, lh = fcap, 92
        words = text.split(); lines = [text]
        if dd.textlength(text, font=fnt) > 940:
            h = len(words) // 2; lines = [" ".join(words[:h]), " ".join(words[h:])]
        fnt, lh = fcap, 92
        if len(lines) > 1 and max(dd.textlength(l, font=fnt) for l in lines) > 940:
            # long text (e.g. the spoken Felt Stories intro/closing): wrap greedily by width, up to 3 lines,
            # shrinking the font only if needed so nothing is cut off at the frame edges
            for size in (74, 66, 58, 50):
                fnt = fcap if size == 74 else _font(size)
                lines, cur = [], ""
                for w_ in words:
                    trial = (cur + " " + w_).strip()
                    if cur and dd.textlength(trial, font=fnt) > 900:
                        lines.append(cur); cur = w_
                    else:
                        cur = trial
                if cur:
                    lines.append(cur)
                if len(lines) <= 3 and max(dd.textlength(l, font=fnt) for l in lines) <= 940:
                    break
            lh = 92 if size == 74 else int(size * 1.24)
        widths = [dd.textlength(l, font=fnt) for l in lines]
        top = (H_ - lh * len(lines)) // 2
        # soft dark plate behind the text so it reads over bright footage and over AI inserts
        plate = Image.new("RGBA", im.size, (0, 0, 0, 0)); dp = ImageDraw.Draw(plate)
        pw = min(1040, max(widths) + 90)
        box = ((1080 - pw) / 2, top - 14, (1080 + pw) / 2, top + lh * len(lines) + 18)
        shape = theme.get("plate_shape", "rounded")
        if shape == "rect":
            dp.rectangle(box, fill=tuple(theme.get("plate", (0, 0, 0, 120))))
        elif shape == "pill":
            dp.rounded_rectangle(box, int((box[3] - box[1]) / 2), fill=tuple(theme.get("plate", (0, 0, 0, 120))))
        else:
            dp.rounded_rectangle(box, 34, fill=tuple(theme.get("plate", (0, 0, 0, 120))))
        plate = plate.filter(ImageFilter.GaussianBlur(10))
        im.alpha_composite(plate)
        if theme.get("accent"):  # thin accent rule under the plate (theme styling only)
            da = ImageDraw.Draw(im)
            da.rounded_rectangle(((1080 - pw * 0.42) / 2, box[3] + 2, (1080 + pw * 0.42) / 2, box[3] + 8), 3, fill=tuple(theme["accent"]))
        shadow = Image.new("RGBA", im.size, (0, 0, 0, 0)); ds = ImageDraw.Draw(shadow)
        for j, l in enumerate(lines):
            ds.text(((1080 - widths[j]) / 2 + 5, top + j * lh + 7), l, font=fnt, fill=(0, 0, 0, 210), stroke_width=7, stroke_fill=(0, 0, 0, 210))
        im.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(4)))
        for j, l in enumerate(lines):
            dd.text(((1080 - widths[j]) / 2, top + j * lh), l, font=fnt, fill="white", stroke_width=7, stroke_fill=(10, 10, 10))
        return im, H_
    caps = []
    if intro_audio is not None:
        caps.append((0.2, INTRO - 0.1, com["intro"], "intro"))
    if original:
        for a, b, text in build_subtitle_cues(tl):
            caps.append((a, b, text))
    else:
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
    caps = [(a + INTRO, b + INTRO, c) if len(x) == 3 else (a, b, c) for x in caps for a, b, c in [x[:3]]]
    if outro_audio is not None:
        caps.append((STORY_END + 0.3, TOTAL, com["closing"])) if str(com.get("closing") or "").strip() else None
    else:
        caps.append((STORY_END + 0.3, TOTAL, C["closing"]))
    capims = {c: cap_img(c) for _, _, c in caps}
    CAP_TOP = CAPTION_CY - 130
    INS = [(i[0], i[1] + INTRO, i[2] + INTRO) for i in C["inserts"]]
    insimgs = {n: Image.open(P / "images" / n).convert("RGB").resize((1080, 600), Image.LANCZOS) for n, _, _ in INS}
    (OUT / "overlays.json").write_text(json.dumps({"captions": caps, "inserts": INS, "clip": STORY_END, "story_start": INTRO,
                                                   "story_clip_s": CLIP, "segs": SEGS,
                                                   "theme": theme["id"], "commentary": com if intro_audio is not None else None,
                                                   "caption_box": [0, CAP_TOP, 1080, 260], "caption_center_y": CAPTION_CY,
                                                   "layout": C.get("layout") or "speaker_crop", "wide_box": ([WG["x"], WG["y"], WG["scaled_w"], WG["scaled_h"]] if wide else None), "caption_layout": "centered", "hook_y": 1170, "insert_box": [0, 540, 1080, 600],
                                                   "top_cc_band_px": 300, "music_track": C.get("_music_track"),
                                                   "color_grade": GRADE, "text_mask": C.get("text_mask")}, indent=1))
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
                p = (tsec - a) / (b - a); zoom = float(theme.get("zoom", 0.08)); motion = theme.get("motion", "in")
                z = 1.0 + zoom * (1 - p) if motion == "out" else 1.0 + zoom * p
                src = insimgs[n]; iw = int(1080 * z); ih = int(600 * z)
                cx0 = (iw - 1080) // 2
                if motion == "pan":
                    cx0 = int((iw - 1080) * p)
                im = src.resize((iw, ih), Image.BILINEAR).crop((cx0, (ih - 600) // 2, cx0 + 1080, (ih - 600) // 2 + 600))
                alpha = min(1, (tsec - a) / 0.2, (b - tsec) / 0.2)
                canvas = Image.new("RGB", (1080, 1920), (0, 0, 0)); canvas.paste(im, (0, 540))
                fr = Image.blend(fr, canvas, alpha)
        if tsec >= STORY_END:
            dk = min(1, (tsec - STORY_END) / 1.5) * 0.45
            fr = Image.blend(fr, Image.new("RGB", fr.size, (0, 0, 0)), dk)
        if vignette is not None:
            fr = _apply_vignette(fr, vignette)
        fr = fr.convert("RGBA")
        fr.alpha_composite(band, (0, 0)); fr.alpha_composite(title_im, (0, 1170)); fr.alpha_composite(credit, (0, 1840))
        for a, b, c in caps:
            if a <= tsec < b:
                fr.alpha_composite(capims[c][0], (0, CAP_TOP))
        enc.stdin.write(fr.convert("RGB").tobytes()); fi_ += 1
        if fi_ % 300 == 0:
            print(f"  frame {fi_}/{NT}", flush=True)
    enc.stdin.close(); enc.wait()
    dec.stdout.close(); dec.kill(); dec.wait()  # base.mp4 can be longer than TOTAL: never block on a full pipe
    if enc.returncode != 0:
        raise SystemExit(f"encoder failed ({enc.returncode})")
    print("frames", fi_, "CLIP", CLIP, "theme", theme["id"], "->", OUT / "final.mp4")
    try:
        caption_free_thumbnail(P, OUT / "thumbnail_clean.jpg")
    except Exception as ex:
        print("caption-free thumbnail failed:", ex)
    if not preview:
        (P / "config.json").write_text(json.dumps({k: v for k, v in C.items() if not k.startswith("_")}, indent=1, ensure_ascii=False))
    return OUT / "final.mp4"
