"""Automatic quality gates for fully automated Felt Stories production (no human writes scripts or images).

head_check     every sampled frame: no person's head may be cut by the crop or by the source frame edge
               (YuNet face box + hair allowance above it, chin allowance below). Also rejects two-person framing
               in a vertical crop, where the speaker can end up outside the panel (the held Wc-CSzmfwio case).
speaker_gender median pitch (F0) of the voiced audio in the chosen window, plain autocorrelation. Clear male
               (< male_hz) or clear female (> female_hz) only; anything in between is "unsure" and the item is
               rejected rather than guessed. Rough signal, not identity detection; interviewer speech can skew it.
make_hook      emotional story title from the source title or from explicit facts in the transcript
               (e.g. "my father died" -> "He lost his father"). Never invents facts; if nothing qualifies -> None.
hook_ok        rejects mid-sentence fragments and format titles ("So I tried to make money in short time").
image_text     tesseract OCR on an AI insert: garbled lettering / watermark text -> reject.
"""
import re, subprocess

EMOTION = re.compile(r"\b(mother|mom|maa|father|dad|papa|daughter|son|wife|husband|brother|sister|family|grandmother|"
                     r"lost|loss|died|death|grief|cancer|poverty|poor|hungry|homeless|alone|survived|survivor|struggle|"
                     r"dream|tears|cried|sacrifice|sacrificed|married|widow|orphan|disabled|blind|abuse|fear|hope|home|"
                     r"village|officer|doctor|love|forgive|failed|nothing|eyes|heart|parent|children|kids|tragedy|pain)(?:s|es)?\b", re.I)
FORMAT = re.compile(r"\b(so i tried|i tried|how to|make money|earn money|money in|vlog|challenge|tips|tricks|review|unboxing|"
                    r"podcast|episode|ep\s*\d|interview|full video|part\s*\d|live|reaction|explained|motivational|"
                    r"subscribe|official|trailer|#|shorts?)\b", re.I)
DANGLING = {"a", "an", "the", "of", "to", "in", "on", "and", "or", "that", "for", "with", "because", "as", "so", "at",
            "by", "from", "my", "his", "her", "their", "our", "is", "was", "but", "if", "when", "then", "very", "this",
            "it", "i", "we", "you", "be", "been", "who", "which", "somehow", "just", "like", "about", "into"}
REL = r"(mother|mom|mum|father|dad|papa|husband|wife|son|daughter|brother|sister|grandmother|grandfather|baby)"
RELN = {"mom": "mother", "mum": "mother", "dad": "father", "papa": "father"}


def hook_ok(text, max_line=22):
    """True if text reads as a complete emotional story title that fits the 2-line hook band."""
    t = (text or "").strip()
    words = re.findall(r"[A-Za-z0-9']+", t)
    why = []
    if not t or re.search(r"[^\x00-\x7f]", t):
        why.append("empty or non-English")
    if len(words) < 3 or len(words) > 9:
        why.append(f"{len(words)} words (need 3-9)")
    if words and not t[0].isupper():
        why.append("does not start like a title")
    if words and words[-1].casefold() in DANGLING:
        why.append(f"ends mid-sentence on '{words[-1]}'")
    if words and words[0].casefold() in {"and", "but", "so", "because", "then", "or", "that", "which", "like"}:
        why.append(f"starts mid-sentence with '{words[0]}'")
    if FORMAT.search(t):
        why.append("format/clickbait title, not a story")
    if not EMOTION.search(t):
        why.append("no emotional story word")
    if len(t) > 2 * max_line + 4:
        why.append("too long for the hook band")
    return not why, why


def wrap2(text, width=22):
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + (1 if cur else 0) <= width:
            cur = (cur + " " + w).strip()
        else:
            lines.append(cur); cur = w
    lines.append(cur)
    return lines if len(lines) <= 2 and all(len(l) <= width for l in lines) else None


def make_hook(source_title, en_lines, gender):
    """Returns (hook, origin) or (None, reasons). gender in {'male','female'} picks He/She for transcript facts."""
    tried = []
    # bilingual titles ("हिंदी शीर्षक | English title - CCA"): try every English part of the title
    st_ = re.sub(r"\s*[-–—]\s*(a\s+)?cca(\s+report)?\s*$", "", source_title or "", flags=re.I)
    for part in re.split(r"[|:#()\[\]]|\s[-–—]\s", st_):
        if re.search(r"[^\x00-\x7f]", part):
            continue
        head = re.sub(r"\b(cca|cca report|report|video volunteers|full video|watch)\b\s*$", "", part.strip(), flags=re.I)
        head = re.sub(r"[^A-Za-z0-9\s'.,!?&-]", "", head).strip(" !?.,'\"-")
        head = re.sub(r"\s+", " ", head)
        if not head:
            continue
        if head.isupper() or head == head.lower():
            head = head.capitalize()
        ok, why = hook_ok(head)
        if ok and wrap2(head):
            return head, "source title"
        short = re.sub(r"^(the|a|an)\s+", "", head, flags=re.I)
        if short != head and hook_ok(short.capitalize())[0] and wrap2(short.capitalize()):
            return short[0].upper() + short[1:], "source title"
        tried.append(f"title '{head[:40]}': {', '.join(why) or 'does not fit 2 lines'}")
    P, poss = ("She", "her") if gender == "female" else ("He", "his") if gender == "male" else (None, None)
    # facts come from the source title (the uploader's own claim) and the spoken transcript, never invented
    text = ((source_title or "") + " . " + " ".join(en_lines)).casefold()
    facts = []
    if P:
        m2 = re.search(r"\blost my " + REL + r"(?:s)? and (?:my )?" + REL, text)
        if m2:
            r1, r2 = RELN.get(m2.group(1), m2.group(1)), RELN.get(m2.group(2), m2.group(2))
            facts.append(f"{P} lost {poss} {r1} and {r2}" + (" in one day" if re.search(r"same day|one day", text) else ""))
        m = re.search(r"\bmy " + REL + r" (died|passed away|passed|left us|was killed|committed suicide)", text) or \
            re.search(r"\b(lost) my " + REL, text)
        if m:
            rel = m.group(1) if m.group(1) != "lost" else m.group(2)
            facts.append(f"{P} lost {poss} {RELN.get(rel, rel)}")
        if re.search(r"\b(married at|got married when i was) (1[0-7])\b", text):
            n = re.search(r"\b(married at|got married when i was) (1[0-7])\b", text).group(2)
            facts.append(f"{P} was married at {n}")
        if re.search(r"\b(cancer)\b", text) and re.search(r"\b(survived|recovered|beat|cured)\b", text):
            facts.append(f"{P} survived cancer")
        if re.search(r"\b(no money|no food|nothing to eat|slept hungry|we were poor|very poor|extreme poverty)\b", text):
            facts.append(f"{P} grew up with nothing")
        if re.search(r"\b(homeless|on the street|lived on the streets)\b", text):
            facts.append(f"{P} was once homeless")
        if re.search(r"\bmy (mother|mom|father|dad) (sold|worked|sacrificed|gave up)\b", text):
            rel = re.search(r"\bmy (mother|mom|father|dad) (sold|worked|sacrificed|gave up)\b", text).group(1)
            facts.append(f"{poss.capitalize()} {RELN.get(rel, rel)} gave up everything")
        if re.search(r"\b(i (became|am now) a (doctor|teacher|officer|nurse|lawyer|engineer))\b", text):
            job = re.search(r"\b(i (became|am now) a (doctor|teacher|officer|nurse|lawyer|engineer))\b", text).group(3)
            facts.append(f"{P} still became a {job}")
    for f in facts:
        ok, why = hook_ok(f)
        if ok and wrap2(f):
            return f, "transcript fact"
        tried.append(f"fact '{f}': {', '.join(why)}")
    if not P:
        tried.append("speaker voice unsure, transcript facts not phrased")
    return None, tried or ["no emotional story title in source title or transcript"]


def _f0(x, sr):
    import numpy as np
    n = int(0.04 * sr); hop = int(0.02 * sr); lo, hi = int(sr / 300), int(sr / 70)
    out = []
    for i in range(0, len(x) - n, hop):
        fr = x[i:i + n] - x[i:i + n].mean()
        e = float((fr ** 2).mean())
        if e < 1e-4:
            continue
        ac = np.correlate(fr, fr, "full")[n - 1:]
        if ac[0] <= 0:
            continue
        ac = ac / ac[0]
        k = lo + int(np.argmax(ac[lo:hi]))
        if ac[k] > 0.45:
            out.append(sr / k)
    return out


def speaker_gender(media, start, end, male_hz=150, female_hz=175):
    """('male'|'female'|'unsure', median F0 Hz, voiced frames)."""
    import numpy as np
    sr = 8000
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(max(0, start)), "-to", str(end), "-i", str(media),
                        "-vn", "-ac", "1", "-ar", str(sr), "-af", "highpass=f=60,lowpass=f=1000", "-f", "f32le", "-"],
                       capture_output=True)
    x = np.frombuffer(r.stdout, np.float32)
    if len(x) < sr * 5:
        return "unsure", 0.0, 0
    x = x / (np.abs(x).max() + 1e-9)
    f = _f0(x, sr)
    if len(f) < 60:
        return "unsure", 0.0, len(f)
    med = float(np.median(f))
    g = "male" if med < male_hz else "female" if med > female_hz else "unsure"
    if g == "unsure":
        # Slightly relaxed 23 Dec 2026: a borderline median is resolved only when the voiced frames clearly lean
        # one way (>= 55 % clearly male / clearly female, and >= 1.6x the other side). Mixed / two-speaker audio
        # stays "unsure" and is still rejected, so no voice is guessed.
        f = np.asarray(f)
        m_share, f_share = float((f < male_hz).mean()), float((f > female_hz).mean())
        if m_share >= 0.55 and m_share >= 1.6 * f_share:
            g = "male"
        elif f_share >= 0.55 and f_share >= 1.6 * m_share:
            g = "female"
    return g, round(med, 1), len(f)


def image_text(path, min_conf=70):
    """Words tesseract reads with confidence >= min_conf (3+ letters). Painted inserts should have none."""
    try:
        r = subprocess.run(["tesseract", str(path), "stdout", "--psm", "11", "tsv"], capture_output=True, text=True, timeout=60)
    except Exception:
        return None
    words = []
    for row in r.stdout.splitlines()[1:]:
        c = row.split("\t")
        if len(c) >= 12 and c[11].strip():
            try:
                conf = float(c[10])
            except ValueError:
                continue
            w = re.sub(r"[^A-Za-z0-9]", "", c[11])
            if conf >= min_conf and len(w) >= 3:
                words.append(w)
    return words


def head_check(faces_per_frame, W, H, crop=None, rules=None):
    """faces_per_frame: list of [(x,y,w,h), ...] in source pixels. crop: [cx, cy, cw, ch] or None (full frame).
    Returns (ok, reasons, stats)."""
    r = {"hair": 0.35, "chin": 0.2, "max_cut_share": 0.2, "max_two_person_share": 0.3, **(rules or {})}
    cx, cy, cw, ch = crop if crop else (0, 0, W, H)
    cut = two = n = 0
    for fs in faces_per_frame:
        if not fs:
            continue
        n += 1
        big = max(f[3] for f in fs)
        sig = [f for f in fs if f[3] >= 0.6 * big]
        bad = False
        for (x, y, w, h) in sig:
            top, bot = y - r["hair"] * h, y + h * (1 + r["chin"])
            inside_any = x + w > cx and x < cx + cw and y + h > cy and y < cy + ch
            fully = x >= cx and x + w <= cx + cw and top >= cy and bot <= cy + ch
            src_cut = top < 0 or bot > H or x < 0 or x + w > W
            if (inside_any and not fully) or src_cut:
                bad = True
        if bad:
            cut += 1
        if crop and len(sig) >= 2:
            two += 1
    reasons = []
    if n and cut / n > r["max_cut_share"]:
        reasons.append(f"speaker head cut off by the frame/crop in {cut}/{n} face frames")
    if crop and n and two / n > r["max_two_person_share"]:
        reasons.append(f"two people of similar size in {two}/{n} frames: a vertical crop can cut out the speaker")
    return not reasons, reasons, {"face_frames": n, "head_cut_frames": cut, "two_person_frames": two}


INTRO = re.compile(r"\b(welcome (back )?to|subscribe|like and share|hit the bell|this is your host|i'?m your host|our guest|"
                   r"today we have|today i have|thank you for having me|thanks for having me|joining us|on the show|"
                   r"one on one|podcast|episode|sponsor|link in the description|follow us)\b", re.I)
FILLER = re.compile(r"^(yeah|yes|okay|ok|right|uh+|um+|hmm+|so|you know|i mean|like|wow|mm+|alright)[.,!? ]*$", re.I)


def clean_lines(lines):
    """Drop pure filler lines ("Yeah.", "Okay.") and show/host intro lines at the start or end of the window.
    Returns (kept_lines, intro_inside) where intro_inside lists intro lines that sit in the middle (item fails)."""
    keep = [l for l in lines if not FILLER.match(str(l[3]).strip())]
    while keep and INTRO.search(str(keep[0][3])):
        keep.pop(0)
    while keep and INTRO.search(str(keep[-1][3])):
        keep.pop()
    inside = [l[3] for l in keep if INTRO.search(str(l[3]))]
    return keep, inside


def line_problems(text):
    t = str(text).strip()
    w = re.findall(r"[A-Za-z']+", t)
    p = []
    if re.search(r",\s*[.!?]$|\s[.,]$|\.\.\s*\.$", t):
        p.append("broken punctuation")
    if w and w[-1].casefold() in DANGLING - {"it", "this", "you", "be", "been", "about", "like", "then", "i", "me", "is", "was", "that", "who", "which"}:
        p.append(f"ends on '{w[-1]}'")
    if re.search(r"\b(\w+) \1\b", t, re.I):
        p.append("repeated word")
    if re.search(r"\b(some of (bad|good|the) \w+ stuff|was like,|i just was|you to \w+ your)\b", t, re.I):
        p.append("ungrammatical phrase")
    if len(w) < 2:
        p.append("fragment")
    if re.search(r"[^\x00-\x7f\u2018\u2019\u201c\u201d\u2014\u2013\u2026]", t):
        p.append("non-English characters (translation hallucination)")
    if re.search(r"(\b\w+\b[ ,]+)(\1){2,}", t + " ", re.I) or re.search(r"\b(\w+ \w+ \w+)\b.*\b\1\b.*\b\1\b", t, re.I):
        p.append("looping repetition")
    ws = [x.casefold() for x in w]
    grams = [" ".join(ws[i:i + 4]) for i in range(len(ws) - 3)]
    if len(grams) != len(set(grams)) and "looping repetition" not in p:
        p.append("repeated phrase")
    return p


def english_ok(lines, max_bad_share=0.08):
    """Dub script gate: at most max_bad_share of lines may show breakage; returns (ok, bad_lines)."""
    bad = [(l[3], line_problems(l[3])) for l in lines if line_problems(l[3])]
    ok = len(lines) > 0 and len(bad) / len(lines) <= max_bad_share
    return ok, bad
