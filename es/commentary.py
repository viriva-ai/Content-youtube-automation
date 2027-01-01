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


CLAIM_WORDS = {
    "courage": r"\b(courage\w*|brave\w*|fearless\w*)\b",
    "love": r"\b(love[sd]?|loving|loved ones)\b",
    "victory": r"\b(victor\w*|won|win|success\w*|achieve\w*|cleared|rank)\b",
    "patience": r"\b(patien\w*|hard work|worked hard|years)\b",
    "proud": r"\b(proud\w*|happy|happiness|congratulat\w*)\b",
    "hope": r"\b(hope\w*)\b",
    "effort": r"\b(effort\w*|hard work|worked hard|struggle\w*)\b",
}


def _closing_faithful(text, window_text):
    """A closing is faithful only when its content words are actually in the story."""
    stop = {"the","a","an","and","or","to","of","in","on","for","this","that","its","it","is","are","be","you","your","we","our","let","story","stories","like","little"}
    words = [w.strip(".,!?").lower() for w in text.split()]
    content = [w for w in words if len(w) > 3 and w not in stop]
    blob = window_text.lower()
    hits = [w for w in content if w in blob]
    return len(hits) >= 2


def _supported(text, window_text):
    """Every claim word used in a commentary line must appear (as a word stem) in the window's dub text."""
    for key, pat in CLAIM_WORDS.items():
        if re.search(pat, text, re.I) and not re.search(pat, window_text, re.I):
            return False
    return True


def _complete_sentence(excerpt, lines):
    """True only when the excerpt is a whole sentence from one subtitle line, not a fragment."""
    ex = " ".join(str(excerpt).split()).strip()
    if len(ex.split()) < 4:
        return False
    for l in lines or []:
        t = " ".join(str(l[3] if isinstance(l, (list, tuple)) and len(l) > 3 else l).split()).strip()
        if ex.rstrip(".!?") == t.rstrip(".!?"):
            if not (t[-1:] in ".?!" and t[:1].isupper()):
                return False
            import re
            bits = [b.strip() for b in re.split(r"[.!?]+", t) if b.strip()]
            if any(len(b.split()) < 4 for b in bits):
                return False
            if "?" in t and len(t.split()) < 8:
                return False
            return True
    return False


def _excerpt(lines, max_words=12):
    """A short verbatim excerpt from the window: the first dub line of 4..max_words words that names a person."""
    from . import fit
    for l in lines or []:
        t = " ".join(str(l[3] if isinstance(l, (list, tuple)) and len(l) > 3 else l).split()).strip()
        w = t.split()
        if 4 <= len(w) <= max_words and fit.PERSON_RE.search(t):
            return t.rstrip(".!?,;: ")
    return None


def generate(hook, lines=None, project_key="", previous=None, avoid_previous=True, item=None):
    """Faithful commentary, or None when no faithful line can be built (render then skips commentary).

    30 Dec 2026: commentary must be built from what the window actually says. Generic claims ("quiet courage",
    "someone refusing to give up on someone they love", "victory", "proud moment") are only used when the
    window's dub text supports them. The intro quotes a short verbatim excerpt of the window; the closing is a
    supported reflection. If the content-fit check says the window is not a specific person's real-life story,
    or no usable excerpt exists, returns None instead of inventing a line."""
    from . import fit
    hook = _clean_hook(hook)
    lines = lines or []
    window_text = " ".join(str(l[3]) for l in lines if isinstance(l, (list, tuple)) and len(l) > 3)
    if item is not None and not fit.check(item, lines)[0]:
        return None
    if item is not None and fit.original_voice_reject(item, lines):
        return None
    if item is None and not fit.window_narrates_event(lines)[0]:
        return None
    excerpt = _excerpt(lines)
    if excerpt and not _complete_sentence(excerpt, lines):
        excerpt = None
    generic_intro = False
    if not excerpt:
        generic_intro = True
    if previous is None and avoid_previous:
        previous = style.previous_field(project_key, "commentary") or {}
    previous = previous or {}
    n = style._hash(project_key or hook)
    intro_opts = [
        f"In their own words: {excerpt}.",
        f"Listen to this, in their own words: {excerpt}.",
        f"Here is how it is told: {excerpt}.",
    ]
    intro = None
    i_style = 0
    if generic_intro:
        intro, i_style = "A real story, told in the speaker's own words.", -1
    for k in range(len(intro_opts)):
        if generic_intro:
            break
        idx = (n + k) % len(intro_opts)
        cand = intro_opts[idx]
        if len(cand.split()) <= MAX_WORDS + 4 and idx != previous.get("intro_style"):
            intro, i_style = cand, idx
            break
    if intro is None:
        intro = intro_opts[0] if len(intro_opts[0].split()) <= MAX_WORDS + 4 else None
    if intro is None:
        return None
    closing = None
    c_style = 0
    for k in range(len(CLOSINGS)):
        idx = (n // 7 + k) % len(CLOSINGS)
        cand = CLOSINGS[idx]
        if _supported(cand, window_text) and _closing_faithful(cand, window_text) and idx != previous.get("closing_style"):
            closing, c_style = cand, idx
            break
    if closing is None:
        # No supported closing: omit it rather than add a generic line that is not faithful to the story.
        closing, c_style = "", len(CLOSINGS)
    return {"intro": intro, "closing": closing, "intro_style": i_style, "closing_style": c_style,
            "original_commentary": True, "faithful_excerpt": excerpt or "", "generic_intro": generic_intro}


def ensure(P, C, kind="short", persist=True):
    """Commentary dict stored in the project config, or None when no faithful commentary can be built.

    A stored commentary is re-validated against the current window so older generic lines are not reused."""
    com = C.get("commentary")
    if com is False or C.get("commentary_enabled") is False:
        return None
    lines = [l for l in C.get("lines", []) if len(l) > 3]
    item = C.get("source_meta") or None
    if isinstance(com, dict) and com.get("intro") and (com.get("faithful_excerpt") or com.get("generic_intro")):
        window_text = " ".join(str(l[3]) for l in lines)
        excerpt_ok = bool(com.get("generic_intro")) or (
            com.get("faithful_excerpt") in window_text and _complete_sentence(com.get("faithful_excerpt"), lines)
        )
        closing_ok = (not com.get("closing")) or _supported(com["closing"], window_text)
        if excerpt_ok and closing_ok:
            return com
    hook = C.get("hook") or " ".join(x for x in (C.get("title") or []) if x)
    key = str((C.get("source_meta") or {}).get("id") or P.name)
    com = generate(hook, lines, project_key=key, item=item)
    C["commentary"] = com if com else False
    if persist and com:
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
        for text, path in ((com["intro"], iw), (com.get("closing") or "", ow)):
            if not str(text).strip():
                import numpy as np
                sf.write(str(path), np.zeros(int(0.05 * 24000), dtype="float32"), 24000)
                continue
            a, sr = speak(k, text, voice[0], sp, trim)
            sf.write(str(path), a, sr)
        sig.write_text(want)
        return iw, ow
    except Exception as ex:
        print("commentary: Kokoro synthesis unavailable, rendering without spoken commentary:", ex)
        return None, None


from .common import ROOT as _ROOT  # noqa: E402
ROOT_MODELS = _ROOT / "models" / "kokoro"
