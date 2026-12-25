"""Original Felt Stories commentary: a short spoken intro hook and a closing takeaway for each Short.

Why: YouTube's reused-content / inauthentic-content review looks for the channel's own voice. Each Short gets
one brief, natural sentence of Felt Stories narration before the story and one closing takeaway after it,
both synthesised with the local Kokoro voice and shown as centred captions (es/render.py).

Rules: faithful to the story. A line only re-uses the video's own hook (written from the source title or an
explicit transcript fact) and never adds names, numbers or events. Structures rotate and never repeat the
immediately previous Short's commentary (data/style_rotation.json).
"""
import re
from . import style

INTROS = [
    "Some stories stay with you long after they end, and this is one of them.",
    "This is a story about quiet courage: {hook}.",
    "Behind every headline there is a family, and this is one of those stories.",
    "Take a minute for a true story: {hook_lc}.",
    "Not every victory is loud. Here is one that was earned slowly.",
    "Here is a real story worth hearing: {hook_lc}.",
]
CLOSINGS = [
    "Stories like this remind us how much quiet effort sits behind one proud moment.",
    "Whatever you are working toward, let this story be a little encouragement.",
    "Sometimes the people behind the scenes deserve the loudest applause.",
    "A reminder that patience and hard work can change a family's story.",
    "If this story moved you, carry a little of its hope into your day.",
    "Every such story begins with someone refusing to give up on someone they love.",
]
MAX_WORDS = 22


def _clean_hook(hook):
    h = re.sub(r"\s*#\w+", "", str(hook or "")).strip()
    return h.strip(".!? \"'\u201c\u201d")


def _lower_first(h):
    # keep acronyms such as UPSC / IAS intact
    if len(h) > 1 and h[1].isupper():
        return h
    return h[:1].lower() + h[1:]


def _fill(tpl, hook):
    if "{hook" in tpl and (not hook or len(hook.split()) > 12):
        return None
    s = tpl.format(hook=hook, hook_lc=_lower_first(hook))
    return s if len(s.split()) <= MAX_WORDS else None


def generate(hook, lines=None, project_key="", previous=None, avoid_previous=True):
    """{"intro", "closing", "intro_style", "closing_style"} tailored to the story hook.

    previous: commentary dict of the prior Short (default: from the rotation state)."""
    hook = _clean_hook(hook)
    if previous is None and avoid_previous:
        previous = style.previous_field(project_key, "commentary") or {}
    previous = previous or {}
    n = style._hash(project_key or hook)
    intro = closing = None
    i_style = c_style = 0
    for k in range(len(INTROS)):
        idx = (n + k) % len(INTROS)
        cand = _fill(INTROS[idx], hook)
        if cand and idx != previous.get("intro_style") and cand != previous.get("intro"):
            intro, i_style = cand, idx
            break
    for k in range(len(CLOSINGS)):
        idx = (n // 7 + k) % len(CLOSINGS)
        cand = _fill(CLOSINGS[idx], hook)
        if cand and idx != previous.get("closing_style") and cand != previous.get("closing"):
            closing, c_style = cand, idx
            break
    intro = intro or INTROS[0]
    closing = closing or CLOSINGS[0]
    return {"intro": intro, "closing": closing, "intro_style": i_style, "closing_style": c_style,
            "original_commentary": True}


def ensure(P, C, kind="short", persist=True):
    """Commentary dict stored in the project config (generated once, faithful to the hook)."""
    com = C.get("commentary")
    if isinstance(com, dict) and com.get("intro") and com.get("closing"):
        return com
    if com is False or C.get("commentary_enabled") is False:
        return None
    hook = C.get("hook") or " ".join(x for x in (C.get("title") or []) if x)
    key = str((C.get("source_meta") or {}).get("id") or P.name)
    com = generate(hook, [l[3] for l in C.get("lines", []) if len(l) > 3], project_key=key)
    C["commentary"] = com
    if persist:
        style.record(key, kind, commentary=com)
    return com


def synth_files(P, C, com):
    """Write tts/commentary_intro.wav and tts/commentary_outro.wav with the project's Kokoro voice.

    Returns (intro_wav, outro_wav) or (None, None) when Kokoro is unavailable (render then skips commentary)."""
    import os, pathlib
    TT = P / "tts"
    iw, ow = TT / "commentary_intro.wav", TT / "commentary_outro.wav"
    sig = TT / "commentary_sig.txt"
    voice = (C.get("voices") or {}).get("s1") or next(iter((C.get("voices") or {}).values()), ["am_michael", 0.95])
    want = f"{com['intro']}|{com['closing']}|{voice[0]}"
    if iw.exists() and ow.exists() and sig.exists() and sig.read_text() == want:
        return iw, ow
    try:
        import numpy as np, soundfile as sf
        from kokoro_onnx import Kokoro
        from .render import speak, paced_speed
        kd = pathlib.Path(os.environ.get("KOKORO_DIR", ROOT_MODELS))
        k = Kokoro(str(kd / "kokoro-v1.0.onnx"), str(kd / "voices-v1.0.bin"))

        def trim(a, sr):
            idx = np.where(np.abs(a) > 0.01)[0]
            if len(idx) == 0:
                return a
            return a[max(0, idx[0] - int(0.03 * sr)):min(len(a), idx[-1] + int(0.08 * sr))]
        sp = paced_speed(float(voice[1]) if len(voice) > 1 else 0.95)
        TT.mkdir(exist_ok=True)
        for text, path in ((com["intro"], iw), (com["closing"], ow)):
            a, sr = speak(k, text, voice[0], sp, trim)
            sf.write(str(path), a, sr)
        sig.write_text(want)
        return iw, ow
    except Exception as ex:
        print("commentary: Kokoro synthesis unavailable, rendering without spoken commentary:", ex)
        return None, None


from .common import ROOT as _ROOT  # noqa: E402
ROOT_MODELS = _ROOT / "models" / "kokoro"
