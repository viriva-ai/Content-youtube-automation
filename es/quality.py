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



# Indian-language emotional & real-life story terms across Devanagari (Hindi/Marathi/Nepali) and other Indic scripts
INDIC_EMOTION = re.compile(
    r"(?:आँखें\s*नम|आंखें\s*नम|आँसू|आंसू|रो\s*पड़|सच्ची\s*कहानी|मार्मिक\s*कहानी|भावुक|इमोशनल|"
    r"संघर्ष|दर्द|दुख|दुःख|त्याग|गरीब|गरीबी|ग़रीब|भूख|भूखे|अकेले|लाचार|मजबूर|"
    r"माँ|मां|माता|पिता|पापा|बेटी|बेटा|बच्चे|बच्चों|परिवार|विधवा|अनाथ|किसान|मजदूर|मेहनतकश|"
    r"कैंसर|मौत|निधन|गुजर\s*ग|सपना|सपने|उम्मीद|हिम्मत|हौसला|हौसलें|सफलता|कहानी|सफर|जिंदगी|ज़िंदगी|जीवन|"
    r"गाँव|गांव|घर|आँख|दिल|"
    # Marathi
    r"आई|वडील|मुलगी|मुलगा|कष्ट|लढा|दुःख|गोष्ट|"
    # Tamil
    r"அம்மா|அப்பா|மகள்|மகன்|கண்ணீர்|போராட்டம்|வலி|ஏழ்மை|கதை|உண்மை|"
    # Telugu
    r"అమ్మ|నాన్న|కూతురు|కొడుకు|కన్నీళ్లు|పోరాటం|బాధ|పేదరికం|కథ|"
    # Kannada
    r"ಅಮ್ಮ|ಅಪ್ಪ|ಮಗಳು|ಮಗ|ಕಣ್ಣೀರು|ಹೋರಾಟ|ನೋವು|ಬಡತನ|ಕಥೆ|"
    # Malayalam
    r"അമ്മ|അച്ഛൻ|മകൾ|മകൻ|കണ്ണീർ|പോരാട്ടം|വേദന|ദാരിദ്ര്യം|കഥ|"
    # Bengali
    r"মা|বাবা|মেয়ে|ছেলে|কান্না|সংগ্রাম|কষ্ট|দারিদ্র্য|গল্প|সত্যি|"
    # Gujarati
    r"માતા|પિતા|દીકરી|દીકરો|આંસુ|સંઘર્ષ|દર્દ|ગરીબી|વાર્તા|"
    # Punjabi (Gurmukhi)
    r"ਮਾਂ|ਪਿਤਾ|ਧੀ|ਪੁੱਤ|ਹੰਝੂ|ਸੰਘਰਸ਼|ਦਰਦ|ਗਰੀਬੀ|ਕਹਾਣੀ)"
)

_SCRIPT_TO_LANG = [
    (0x0900, 0x097F, "hi"),  # Devanagari (Hindi / Marathi)
    (0x0B80, 0x0BFF, "ta"),  # Tamil
    (0x0C00, 0x0C7F, "te"),  # Telugu
    (0x0C80, 0x0CFF, "kn"),  # Kannada
    (0x0D00, 0x0D7F, "ml"),  # Malayalam
    (0x0980, 0x09FF, "bn"),  # Bengali
    (0x0A80, 0x0AFF, "gu"),  # Gujarati
    (0x0A00, 0x0A7F, "pa"),  # Gurmukhi (Punjabi)
    (0x0600, 0x06FF, "ur"),  # Arabic/Urdu
]


def has_indic_emotion(text):
    """True if text contains Hindi or other Indian-language emotional/story words."""
    return bool(INDIC_EMOTION.search(str(text or "")))


def _infer_indic_lang(text, source_language=None):
    if source_language and source_language != "en":
        return source_language
    counts = {}
    for ch in str(text or ""):
        cp = ord(ch)
        for lo, hi, lang in _SCRIPT_TO_LANG:
            if lo <= cp <= hi:
                counts[lang] = counts.get(lang, 0) + 1
                break
    if not counts:
        return "hi"
    return max(counts.items(), key=lambda kv: kv[1])[0]


def _clean_hook_candidate(text):
    head = re.sub(r"\b(cca|cca report|report|video volunteers|full video|watch|hindi|marathi|tamil|telugu|kannada)\b\s*$", "",
                  str(text or "").strip(), flags=re.I)
    head = re.sub(r"[^A-Za-z0-9\s'.,!?&-]", "", head).strip(" !?.,'\"-")
    head = re.sub(r"\s+", " ", head)
    if head and (head.isupper() or head == head.lower()):
        head = head.capitalize()
    elif head and head[0].islower():
        head = head[0].upper() + head[1:]
    return head


def _try_hook_candidate(head, tried, allow_indic_story=False):
    if not head:
        return None
    # Try full candidate, article-stripped, and concise sub-clauses if long
    variants = [head]
    short = re.sub(r"^(the|a|an)\s+", "", head, flags=re.I)
    if short != head and short:
        variants.append(short[0].upper() + short[1:])
    if len(head) > 44:
        for sub in re.split(r"[,;:\u2014\u2013-]", head):
            sc = _clean_hook_candidate(sub)
            if sc and sc not in variants:
                variants.append(sc)
    for v in variants:
        ok, why = hook_ok(v)
        if not ok and allow_indic_story and why == ["no emotional story word"]:
            # Source Indic title explicitly had an emotional/story word (e.g. 'सच्ची कहानी', 'आँखें नम')
            # and passed every other hook_ok gate (length, casing, non-clickbait FORMAT, no dangling end).
            if re.search(r"\b(story|journey|life|true|real|hero|mother|father|child|children|village|farmer|teacher|student|woman|man)\b", v, re.I):
                ok, why = True, []
        if ok and wrap2(v):
            return v
    ok0, why0 = hook_ok(head)
    tried.append(f"title '{head[:40]}': {', '.join(why0) or 'does not fit 2 lines'}")
    return None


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


def make_hook(source_title, en_lines, gender, source_language=None, translate_fn=None):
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
    # Non-English / bilingual Indic titles (e.g. "Mother's Day पर बच्चों की आँखें नम | HM की सच्ची कहानी"):
    # split on separators first so NLLB translates each clause cleanly, and check Indic emotional/story words.
    non_ascii_parts = [p.strip() for p in re.split(r"[|:#()\[\]]|\s[-–—]\s", st_) if p.strip() and re.search(r"[^\x00-\x7f]", p)]
    if non_ascii_parts:
        lang = _infer_indic_lang(st_, source_language)
        indic_hits = [has_indic_emotion(p) for p in non_ascii_parts]
        # Only translate parts when at least one part has Indic emotional/story words OR source_language is Indic
        if any(indic_hits) or lang != "en":
            if translate_fn is None:
                try:
                    from .localize import _get_translator, LANGUAGES
                    if lang in LANGUAGES:
                        tr_obj = _get_translator()
                        translate_fn = lambda texts, _l=lang: tr_obj.translate_batch(texts, "en", _l)
                except Exception:
                    translate_fn = None
            if translate_fn is not None:
                try:
                    translated_parts = translate_fn(non_ascii_parts)
                except Exception:
                    translated_parts = []
                # Prefer parts that matched INDIC_EMOTION first
                ordered = sorted(zip(indic_hits, translated_parts), key=lambda x: not x[0])
                for has_ind, tr_part in ordered:
                    cand = _clean_hook_candidate(tr_part)
                    hit = _try_hook_candidate(cand, tried, allow_indic_story=bool(has_ind))
                    if hit:
                        return hit, "source title (translated)"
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


def acceptable_close_up(face, W, H, crop, chin=0.2):
    """Allow cutting only hair/crown at the top when all facial features remain visible with a margin.
    Without YuNet landmarks the old, stricter decision is kept."""
    import math
    lm = getattr(face, "landmarks", None)
    if not lm or len(lm) != 5:
        return False
    x, y, w, h = face
    if w <= 0 or h <= 0:
        return False
    cx, cy, cw, ch = crop if crop else (0, 0, W, H)
    left, top_edge = max(0, cx), max(0, cy)
    right, bottom = min(W, cx + cw), min(H, cy + ch)
    side = max(1.0, 0.02 * w)
    margin = max(2.0, 0.04 * h)
    if x < left or x + w > right:
        return False
    if y + h * (1 + chin) > bottom:
        return False
    try:
        pts = [(float(a), float(b)) for a, b in lm]
    except (TypeError, ValueError):
        return False
    if not all(math.isfinite(a) and math.isfinite(b) for a, b in pts):
        return False
    eyes, nose, mouth = pts[:2], pts[2], pts[3:]
    if max(a for a, b in pts) == 0 and max(b for a, b in pts) == 0:
        return False
    eye_y = min(b for a, b in eyes)
    eye_low = max(b for a, b in eyes)
    mouth_y = max(b for a, b in mouth)
    # Landmarks must describe a plausible upright face.
    if not (eye_y < nose[1] < mouth_y and eye_low < mouth_y):
        return False
    for a, b in pts:
        if a < x - 0.15 * w or a > x + w * 1.15 or b < y - 0.15 * h or b > y + h * 1.15:
            return False
        if a < left + side or a > right - side or b > bottom - margin:
            return False
    # YuNet has no brow points; estimate the brows above the eyes and keep an additional margin.
    brows = eye_y - 0.15 * h
    if brows - margin < top_edge:
        return False
    # The detected face box ends at the chin; keep the chin and its existing allowance inside.
    chin_y = y + h
    if chin_y + margin > bottom or mouth_y >= chin_y:
        return False
    return True


def head_check(faces_per_frame, W, H, crop=None, rules=None):
    """faces_per_frame: list of [(x,y,w,h), ...] in source pixels. crop: [cx, cy, cw, ch] or None (full frame).
    Returns (ok, reasons, stats)."""
    r = {"hair": 0.35, "chin": 0.2, "max_cut_share": 0.2, "max_two_person_share": 0.3, **(rules or {})}
    cx, cy, cw, ch = crop if crop else (0, 0, W, H)
    cut = two = n = closeups = 0
    for fs in faces_per_frame:
        if not fs:
            continue
        n += 1
        big = max(f[3] for f in fs)
        sig = [f for f in fs if f[3] >= 0.6 * big]
        bad = False
        close = False
        for face in sig:
            x, y, w, h = face
            top, bot = y - r["hair"] * h, y + h * (1 + r["chin"])
            inside_any = x + w > cx and x < cx + cw and y + h > cy and y < cy + ch
            fully = x >= cx and x + w <= cx + cw and top >= cy and bot <= cy + ch
            src_cut = top < 0 or bot > H or x < 0 or x + w > W
            if (inside_any and not fully) or src_cut:
                if len(sig) == 1 and acceptable_close_up(face, W, H, crop, r["chin"]):
                    close = True
                else:
                    bad = True
        if bad:
            cut += 1
        elif close:
            closeups += 1
        if crop and len(sig) >= 2:
            two += 1
    reasons = []
    if n and cut / n > r["max_cut_share"]:
        reasons.append(f"speaker head cut off by the frame/crop in {cut}/{n} face frames")
    if crop and n and two / n > r["max_two_person_share"]:
        reasons.append(f"two people of similar size in {two}/{n} frames: a vertical crop can cut out the speaker")
    stats = {"face_frames": n, "head_cut_frames": cut, "two_person_frames": two}
    if closeups:
        stats["acceptable_closeup_frames"] = closeups
    return not reasons, reasons, stats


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
