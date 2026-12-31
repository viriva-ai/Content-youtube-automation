"""Dub sentence merging (31 Dec 2026).

Whisper / YouTube-caption translation segments often end mid-sentence ("So my mother said," /
"With her prayers, with her peace of mind,"). Before the dub quality check and TTS, adjacent English lines are
joined so every dub line is a complete sentence, and the window is trimmed to sentence boundaries.

When the merged English is still broken, or a merged piece has no sentence punctuation at all, the merged span of
the native transcript is re-translated offline (NLLB-200) and used only if that translation passes the unchanged
line check. es/quality.english_ok / line_problems are NOT changed: the check stays as strict as before.
"""
import json, re
from pathlib import Path

SENT_END = re.compile(r"[.!?\u0964\"']\s*$")
CONJ_END = {"and", "or", "but", "because", "so", "that", "which", "who", "whom", "whose", "if", "when", "while",
            "although", "though", "as", "since", "unless", "until", "whether"}
SPEECH_VERB_END = {"said", "says", "asked", "asks", "told", "replied", "answered", "added"}
START_CONJ = {"and", "but", "or", "because", "which", "so"}
MAX_GROUP_S = 24.0     # a merged dub line never spans more than this
MAX_GROUP_WORDS = 60


def _words(t):
    return re.findall(r"[A-Za-z']+", str(t))


def _norm_tail(t):
    t = str(t).strip()
    return re.sub(r",\s*\.$", ",", t)          # auto_creative adds '.' after a trailing comma -> ',.'


def ends_sentence(text):
    return bool(SENT_END.search(_norm_tail(text)))


def incomplete(text, nxt=None):
    """True if this English fragment needs the next segment to finish its sentence."""
    t = _norm_tail(text)
    if t.endswith((",", ":", ";", "-", "\u2014")):
        return True
    w = _words(t)
    if not w:
        return False
    last = w[-1].casefold()
    if not ends_sentence(t) and (last in CONJ_END or last in SPEECH_VERB_END):
        return True
    if nxt is not None and not ends_sentence(t):
        nw = _words(nxt)
        if nw and str(nxt).strip()[:1].islower() and nw[0].casefold() in START_CONJ:
            return True
    return False


def _join(a, b):
    return (_norm_tail(a) + " " + str(b).strip()).strip()


def merge_lines(lines, following=None):
    """lines: [[start, end, spk, text], ...]. following: English segments after the window (same time base),
    used to finish a sentence that the window cuts off. Returns (merged_lines, info)."""
    src = [list(l) for l in lines]
    pool = src + [list(l) for l in (following or [])]
    out, groups = [], []
    i, n_src = 0, len(src)
    while i < n_src:
        cur = list(pool[i]); members = [i]
        j = i
        while True:
            nxt = pool[j + 1] if j + 1 < len(pool) else None
            if nxt is None or not incomplete(cur[3], nxt[3]):
                break
            if float(nxt[1]) - float(cur[0]) > MAX_GROUP_S or len(_words(cur[3])) + len(_words(nxt[3])) > MAX_GROUP_WORDS:
                break
            if float(nxt[0]) - float(cur[1]) > 2.5:
                break
            cur[3] = _join(cur[3], nxt[3])
            cur[1] = max(float(cur[1]), float(nxt[1]))
            j += 1
            members.append(j)
        if len(members) > 1:
            groups.append({"members": members, "from_following": [m for m in members if m >= n_src],
                           "parts": [str(pool[m][3]) for m in members], "text": cur[3],
                           "start": cur[0], "end": cur[1]})
        cur[0] = round(float(cur[0]), 2); cur[1] = round(float(cur[1]), 2)
        out.append(cur)
        i = j + 1
    return out, {"merged_groups": groups}


def trim_to_sentences(lines, preceding=None):
    """Drop a leading fragment that continues a sentence started before the window, and a trailing fragment whose
    sentence never finishes inside the window. Returns (lines, dropped)."""
    L = [list(l) for l in lines]
    dropped = {"lead": [], "trail": []}
    prev_done = ends_sentence(preceding[-1][3]) if preceding else True
    while len(L) > 1 and not prev_done:
        t = str(L[0][3]).strip()
        if not t[:1].islower():
            break
        dropped["lead"].append(t); L.pop(0)
        prev_done = ends_sentence(t)
    while len(L) > 1 and incomplete(L[-1][3]):
        dropped["trail"].append(str(L[-1][3])); L.pop()
    return L, dropped


def stitch_native(segs):
    """segs: [(start, end, text)] possibly rolling YouTube captions. Returns [(approx_time, word)]."""
    out, prev = [], None
    norm = lambda x: x.strip(".,?!|\u0964 ")
    for s, e, t in segs:
        w = str(t).split()
        if not w:
            continue
        new = w
        if prev is not None and s < prev[1] - 0.05:
            pw = prev[2]
            best = 0
            for k in range(min(len(pw), len(w)), 0, -1):
                if [norm(x) for x in pw[-k:]] == [norm(x) for x in w[:k]]:
                    best = k
                    break
            new = w[best:]
        for i, x in enumerate(new):
            out.append((s + (e - s) * i / max(1, len(new)), x))
        prev = (s, e, w)
    return out


def native_text_between(stitched, a, b):
    return " ".join(w for t, w in stitched if a - 0.15 <= t <= b + 0.15).strip()


def _needs_retranslation(group):
    from .quality import line_problems
    return bool(line_problems(group["text"]))


def retranslate_groups(groups, transcript, offset, source_language, translate_fn=None):
    """Try NLLB native->English for merged groups. Returns {index: {native, text}} for accepted replacements."""
    from .quality import line_problems
    if not transcript or not source_language or source_language == "en":
        return {}
    native = transcript.get("native") or []
    if not native or transcript.get("language") == "en":
        return {}
    stitched = stitch_native([(float(s["start"]), float(s["end"]), s["text"]) for s in native])
    todo = []
    for gi, g in enumerate(groups):
        if _needs_retranslation(g):
            txt = native_text_between(stitched, float(g["start"]) + offset, float(g["end"]) + offset)
            if len(txt.split()) >= 3:
                todo.append((gi, txt))
    if not todo:
        return {}
    if translate_fn is None:
        try:
            from .localize import _get_translator, LANGUAGES
            if source_language not in LANGUAGES:
                return {}
            tr = _get_translator()
            translate_fn = lambda texts: tr.translate_batch(texts, "en", source_language)
        except Exception as e:
            print("dubmerge: re-translation unavailable:", type(e).__name__, e)
            return {}
    try:
        outs = translate_fn([t for _, t in todo])
    except Exception as e:
        print("dubmerge: re-translation failed:", type(e).__name__, e)
        return {}
    res = {}
    for (gi, src_txt), o in zip(todo, outs):
        o = " ".join(str(o or "").split()).strip()
        g = groups[gi]
        g["retranslation_candidate"] = o
        # re-translate only when the joined English itself fails the (unchanged) line check
        if line_problems(g["text"]) and o and not line_problems(o) and ends_sentence(o) and not incomplete(o):            res[gi] = {"native": src_txt, "text": o}
    return res


def apply(cfg, project_dir, translate_fn=None, allow_retranslate=True, src_duration=None):
    """Merge + trim cfg['lines'] in place (idempotent). Returns info dict."""
    P = Path(project_dir)
    if (cfg.get("dub_merge") or {}).get("done"):
        return cfg["dub_merge"]
    lines = [list(l) for l in cfg.get("lines") or []]
    if len(lines) < 2:
        cfg["dub_merge"] = {"done": True, "merged_groups": [], "note": "too few lines"}
        return cfg["dub_merge"]
    offset = float(cfg.get("src_offset_s") or 0.0)
    tr = None
    tp = P / "transcript.json"
    if tp.exists():
        try:
            tr = json.loads(tp.read_text())
        except Exception:
            tr = None
    following, preceding = [], []
    if tr and tr.get("en"):
        en = sorted(tr["en"], key=lambda s: float(s["start"]))
        last_end = float(lines[-1][1])
        for s in en:
            a, b = float(s["start"]) - offset, float(s["end"]) - offset
            if a >= last_end - 0.3 and a <= last_end + 2.5 and str(s["text"]).strip() != str(lines[-1][3]).strip():
                if src_duration is not None and a > src_duration - 0.2:
                    break
                following.append([round(a, 2), round(min(b, src_duration) if src_duration else b, 2), "s1", s["text"]])
        first_start = float(lines[0][0])
        for s in en:
            a, b = float(s["start"]) - offset, float(s["end"]) - offset
            if b <= first_start + 0.3 and a < first_start - 0.05 and str(s["text"]).strip() != str(lines[0][3]).strip():
                preceding.append([a, b, "s1", s["text"]])
    merged, info = merge_lines(lines, following)
    if allow_retranslate and info["merged_groups"]:
        rep = retranslate_groups(info["merged_groups"], tr, offset, cfg.get("source_language"), translate_fn)
        for gi, r in rep.items():
            g = info["merged_groups"][gi]
            for m in merged:
                if abs(float(m[0]) - float(g["start"])) < 0.01 and str(m[3]) == g["text"]:
                    m[3] = r["text"]
                    g["retranslated"] = r
                    break
    trimmed, dropped = trim_to_sentences(merged, preceding)
    info.update({"done": True, "dropped": dropped, "lines_before": len(lines), "lines_after": len(trimmed),
                 "original_lines": lines})
    cfg["lines"] = trimmed
    if len(cfg.get("segs") or []) == 1 and trimmed:
        sg = cfg["segs"][0]
        a = float(sg[0]); b = float(sg[1])
        if dropped["lead"]:
            a = max(a, float(trimmed[0][0]) - 0.5)
        if dropped["trail"]:
            b = min(b, float(trimmed[-1][1]) + 1.0)
        if info["merged_groups"] and any(g["from_following"] for g in info["merged_groups"]) and float(trimmed[-1][1]) > b:
            b = float(trimmed[-1][1]) + 0.3
            if src_duration is not None:
                b = min(b, float(src_duration))
        cfg["segs"][0] = [round(a, 2), round(b, 2), *sg[2:]]
    cfg["dub_merge"] = info
    return info
