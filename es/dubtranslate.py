"""Source-first dub translation with NLLB-200 and Whisper cross-check faithfulness gate (31 Dec 2026).

Pipeline for a non-English candidate window:
  1. Transcribe the window in the source language (Whisper task="transcribe" with detected language).
  2. Merge native transcript segments into complete sentences (reusing dubmerge's boundary rules + Indic danda).
  3. Translate merged native sentences -> English using offline NLLB-200 (es.localize.NLLBTranslator).
  4. Keep Whisper task="translate" output for the same window as an independent cross-check.
  5. Run per-line faithfulness check comparing NLLB English vs Whisper English + number/keyword survival +
     optional NLLB back-translation similarity. Lines that disagree badly or hallucinate place names fail.
  6. Cache results in projects/<id>/dub_translation.json keyed by window + language + native text hash.

es/quality.line_problems and es/quality.english_ok are NOT loosened.
"""
import hashlib
import json
import re
from pathlib import Path

from . import dubmerge, quality

INDIC_SENT_END = re.compile(r"[.!?\u0964\u0965\"\']\s*$")
MAX_NATIVE_GROUP_S = 24.0
MAX_NATIVE_GROUP_WORDS = 55

# Indic digit ranges -> ASCII 0-9
_DIGIT_RANGES = [
    (0x0966, 0x096F),  # Devanagari
    (0x09E6, 0x09EF),  # Bengali
    (0x0A66, 0x0A6F),  # Gurmukhi
    (0x0AE6, 0x0AEF),  # Gujarati
    (0x0BE6, 0x0BEF),  # Tamil
    (0x0C66, 0x0C6F),  # Telugu
    (0x0CE6, 0x0CEF),  # Kannada
    (0x0D66, 0x0D6F),  # Malayalam
]

_NUM_WORDS = {
    "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
    "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
    "eleven": "11", "twelve": "12", "fifteen": "15", "twenty": "20",
    "thirty": "30", "forty": "40", "fifty": "50", "hundred": "100",
    "thousand": "1000", "lakh": "100000",
    # Common Hindi number words
    "एक": "1", "दो": "2", "तीन": "3", "चार": "4", "पांच": "5", "पाँच": "5",
    "छह": "6", "सात": "7", "आठ": "8", "नौ": "9", "दस": "10", "बीस": "20",
    "पचास": "50", "सौ": "100",
}

_STOPWORDS = {
    "the", "and", "for", "that", "this", "with", "from", "have", "has", "had", "was", "were", "are", "been",
    "being", "will", "would", "could", "should", "into", "onto", "upon", "about", "there", "their", "they",
    "them", "then", "than", "when", "what", "where", "which", "while", "who", "whom", "whose", "why", "how",
    "not", "but", "yet", "still", "also", "very", "just", "only", "even", "much", "many", "more", "most",
    "some", "any", "all", "each", "every", "both", "few", "own", "same", "such", "too", "can", "did", "does",
    "done", "his", "her", "hers", "him", "she", "you", "your", "our", "ours", "its", "myself", "himself",
    "herself", "because", "since", "until", "after", "before", "during", "through", "over", "under", "again",
    "here", "now", "got", "get", "getting", "make", "made", "take", "took", "come", "came", "went", "going",
    "said", "says", "told", "tell", "like", "know", "really", "actually", "basically",
}

# Canonical semantic stems so equivalent English translations ("mother"/"mom", "died"/"passed") match cleanly.
_CANON_MAP = {
    "mom": "mother", "mum": "mother", "mama": "mother", "maa": "mother", "mothers": "mother",
    "dad": "father", "papa": "father", "daddy": "father", "fathers": "father",
    "passed": "died", "death": "died", "dead": "died", "dying": "died", "die": "died", "expired": "died",
    "collapse": "fall", "collapsed": "fall", "collapsing": "fall", "fell": "fall", "falling": "fall", "fallen": "fall",
    "mud": "mud", "clay": "mud", "raw": "mud", "kacha": "mud", "kacchi": "mud", "earthen": "mud", "unpaved": "mud",
    "wall": "wall", "walls": "wall",
    "house": "house", "home": "house", "houses": "house", "homes": "house", "makan": "house", "shelter": "house",
    "built": "build", "building": "build", "construct": "build", "constructed": "build", "construction": "build",
    "wife": "wife", "spouse": "wife",
    "husband": "husband",
    "daughter": "daughter", "daughters": "daughter",
    "son": "son", "sons": "son",
    "child": "child", "children": "child", "kids": "child", "kid": "child",
    "brother": "brother", "brothers": "brother",
    "sister": "sister", "sisters": "sister",
    "ill": "sick", "serious": "sick", "seriously": "sick", "critical": "sick", "injured": "sick", "hospital": "sick",
    "years": "year", "months": "month", "days": "day",
    "village": "village", "villager": "village", "rural": "village",
    "office": "office", "offices": "office", "department": "office", "official": "office", "officials": "office",
    "attention": "attention", "listen": "attention", "heard": "attention", "care": "attention", "ignored": "attention",
    "poor": "poor", "poverty": "poor", "hungry": "poor", "money": "money", "rupees": "money",
    "work": "work", "working": "work", "worked": "work", "job": "work", "labour": "work", "labor": "work",
    "school": "school", "study": "school", "studied": "school", "studying": "school", "education": "school", "college": "school",
    "struggle": "struggle", "struggled": "struggle", "struggling": "struggle", "hardship": "struggle",
    "crying": "cry", "cried": "cry", "tears": "cry", "wept": "cry",
    "nobody": "noone", "none": "noone", "anyone": "noone",
    "despite": "despite", "spite": "despite", "even": "despite",
    "given": "give", "gave": "give", "giving": "give", "provided": "give", "provide": "give",
    "family": "family", "parents": "family",
}

# High-signal Indic source keywords -> acceptable English concepts that MUST survive translation.
# Each entry: (concept_name, compiled_source_regex, set_of_acceptable_english_words_or_stems)
SOURCE_CONCEPTS = [
    ("mother", re.compile(r"(?:^|\W)(?:माँ|मां|मम्मी|अम्मा|आई|அம்மா|అమ్మ|ಅಮ್ಮ|അമ്മ|মা)(?:$|\W)"),
     {"mother", "mom", "mum", "mama", "maa", "parent", "parents"}),
    ("father", re.compile(r"(?:^|\W)(?:पिता|पिताजी|पापा|बाप|अब्बा|वडील|அப்பா|నాన్న|ಅಪ್ಪ|അച്ഛൻ|বাবা)(?:$|\W)"),
     {"father", "dad", "papa", "daddy", "parent", "parents"}),
    ("wife", re.compile(r"(?:^|\W)(?:पत्नी|बीवी|वाइफ|बाइफ|बायको|மனைவி|భార్య|ಹೆಂಡತಿ|ഭാര്യ|স্ত্রী)(?:$|\W)"),
     {"wife", "spouse", "partner", "married"}),
    ("husband", re.compile(r"(?:^|\W)(?:पति|शौहर|हसबैंड|नवरा|கணவர்|భర్త|ಗಂಡ|ഭർത്താവ്|স্বামী)(?:$|\W)"),
     {"husband", "spouse", "partner"}),
    ("wall", re.compile(r"(?:दीवार|दीवाल|कच्ची\s+दीवार|कची\s+द्वार|कच्ची\s+द्वार|भिंत|சுவர்|గోడ|ಗೋಡೆ|മതിൽ|দেয়াল)"),
     {"wall", "walls", "mud", "clay", "house", "home", "roof", "collapsed", "collapse", "fell", "fall"}),
    ("mud_wall", re.compile(r"(?:कच्ची\s+दीवार|कच्ची\s+दीवाल|मिट्टी\s+की\s+दीवार|कची\s+द्वार|कच्ची\s+द्वार)"),
     {"wall", "walls", "mud", "clay", "earthen", "raw", "unpaved", "house", "collapsed", "collapse"}),
    ("house", re.compile(r"(?:^|\W)(?:घर|मकान|मकांट|आवास|पक्का\s+मकान|पक्का\s+घर|வீடு|ఇల్లు|ಮನೆ|വീട്|বাড়ি)(?:$|\W)"),
     {"house", "home", "shelter", "roof", "residence", "place", "room", "building", "built", "build"}),
    ("death", re.compile(r"(?:मौत|मोत|मृत्यु|निधन|गुजर\s+ग|मर\s+ग|மரணம்|చనిపో|ಸಾವು|മരണം|মৃত্যু)"),
     {"died", "death", "dead", "passed", "pass", "lost", "killed", "expired", "demise"}),
    ("daughter", re.compile(r"(?:^|\W)(?:बेटी|बेटियाँ|बेटियां|लड़की|मुलगी|மகள்|కూతురు|ಮಗಳು|മകൾ|মেয়ে)(?:$|\W)"),
     {"daughter", "daughters", "girl", "girls", "child", "children"}),
    ("son", re.compile(r"(?:^|\W)(?:बेटा|बेटे|लड़का|मुलगा|மகன்|కొడుకు|ಮಗ|മകൻ|ছেলে)(?:$|\W)"),
     {"son", "sons", "boy", "boys", "child", "children"}),
    ("cancer", re.compile(r"(?:कैंसर|कॅन्सर|புற்றுநோய்|క్యాన్సర్|ಕ್ಯಾನ್ಸರ್|കാൻസർ|ক্যান্সার)"),
     {"cancer", "tumor", "tumour"}),
    ("hospital", re.compile(r"(?:अस्पताल|हॉस्पिटल|दवाखाना|மருத்துவமனை|ఆసుపత్రి|ಆಸ್ಪತ್ರೆ|ആശുപത്രി|হাসপাতাল)"),
     {"hospital", "clinic", "doctor", "doctors", "medical", "treatment"}),
    ("school", re.compile(r"(?:स्कूल|विद्यालय|पाठशाला|शाळा|பள்ளி|పాఠశాల|ಶಾಲೆ|സ്കൂൾ|স্কুল)"),
     {"school", "schools", "class", "education", "study", "studied", "studying", "teacher"}),
]

_PLACE_PREP_RE = re.compile(r"\b(?:in|at|from|near|to)\s+([A-Z][a-z]{3,}(?:\s+[A-Z][a-z]{3,})?)\b")
_IGNORE_CAP = {
    "I", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday",
    "January", "February", "March", "April", "May", "June", "July", "August",
    "September", "October", "November", "December", "India", "Indian", "God", "English",
    "Hindi", "Tamil", "Telugu", "Kannada", "Malayalam", "Marathi", "Bengali", "Gujarati",
    "Punjabi", "Urdu", "Mother", "Father", "Day", "Lockdown", "Covid", "Corona",
}


def normalize_digits(text):
    """Convert Indic script digits to ASCII 0-9."""
    out = []
    for ch in str(text or ""):
        cp = ord(ch)
        mapped = ch
        for lo, hi in _DIGIT_RANGES:
            if lo <= cp <= hi:
                mapped = chr(ord("0") + (cp - lo))
                break
        out.append(mapped)
    return "".join(out)


def extract_numbers(text):
    """Extract normalized numeric tokens (digits + common number words) as a set of strings."""
    norm = normalize_digits(text)
    nums = set(re.findall(r"\b\d+\b", norm))
    for w in re.findall(r"[A-Za-z]+|[\u0900-\u097F]+", norm.casefold()):
        if w in _NUM_WORDS:
            nums.add(_NUM_WORDS[w])
    return nums


def content_tokens(text):
    """Normalized English content tokens with light canonicalization."""
    toks = set()
    for w in re.findall(r"[a-z]{3,}", str(text or "").casefold()):
        if w in _STOPWORDS:
            continue
        toks.add(_CANON_MAP.get(w, w))
    return toks


def _char_ngrams(text, n=3):
    s = re.sub(r"\s+", " ", str(text or "").strip().casefold())
    if len(s) < n:
        return {s} if s else set()
    return {s[i:i + n] for i in range(len(s) - n + 1)}


def _jaccard(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _overlap_f1(a, b):
    if not a or not b:
        return 0.0
    inter = len(a & b)
    if inter == 0:
        return 0.0
    p = inter / len(a)
    r = inter / len(b)
    return 2 * p * r / (p + r)


def _clean_english(text):
    t = re.sub(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\u266a\u266b\ufeff]", "", str(text or ""))
    t = re.sub(r"\s+", " ", t).strip()
    if t and t[0].islower():
        t = t[0].upper() + t[1:]
    if t and t[-1] not in ".!?":
        t += "."
    return t


def _native_ends_sentence(text):
    return bool(INDIC_SENT_END.search(str(text or "").strip()))


def _is_valid_native_segs(segs, min_words=10):
    """True if native segments have real readable text (no UTF-8 replacement garbage and >= min_words)."""
    if not segs:
        return False
    full = " ".join(str(s.get("text", "")) for s in segs)
    if "\ufffd" in full:
        return False
    return len(full.split()) >= min_words


def _dedup_overlap_words(prev_text, next_text):
    """Strip repeated rolling-caption prefix words when adjacent YouTube captions overlap in time."""
    pw = str(prev_text).split()
    nw = str(next_text).split()
    if not pw or not nw:
        return str(next_text).strip()
    norm = lambda x: x.strip(".,?!|\u0964\u0965 ")
    best = 0
    for k in range(min(len(pw), len(nw), 8), 0, -1):
        if [norm(x) for x in pw[-k:]] == [norm(x) for x in nw[:k]]:
            best = k
            break
    return " ".join(nw[best:]).strip()


def merge_native_segments(segs, max_gap_s=2.0, max_group_s=MAX_NATIVE_GROUP_S, max_words=MAX_NATIVE_GROUP_WORDS):
    """Merge native-language Whisper/caption segments into complete sentences.
    Reuses dubmerge's boundary idea (sentence punctuation + gap + max duration/word cap) with Indic danda support
    and rolling-caption overlap deduplication."""
    clean = []
    for s in segs or []:
        t = " ".join(str(s.get("text", "")).split()).strip()
        a, b = float(s.get("start", 0.0)), float(s.get("end", 0.0))
        if t and b > a:
            clean.append({"start": round(a, 2), "end": round(b, 2), "text": t})
    if not clean:
        return []
    clean.sort(key=lambda x: x["start"])
    out = []
    cur = dict(clean[0])
    for nxt in clean[1:]:
        gap = nxt["start"] - cur["end"]
        nxt_txt = _dedup_overlap_words(cur["text"], nxt["text"]) if gap < -0.05 else nxt["text"]
        if not nxt_txt:
            cur["end"] = round(max(cur["end"], nxt["end"]), 2)
            continue
        dur = nxt["end"] - cur["start"]
        words = len(cur["text"].split()) + len(nxt_txt.split())
        if (not _native_ends_sentence(cur["text"]) and gap <= max_gap_s
                and dur <= max_group_s and words <= max_words):
            cur["text"] = (cur["text"] + " " + nxt_txt).strip()
            cur["end"] = round(max(cur["end"], nxt["end"]), 2)
        else:
            out.append(cur)
            cur = {"start": nxt["start"], "end": nxt["end"], "text": nxt_txt}
    out.append(cur)
    return out


def align_crosscheck(nllb_lines, whisper_en_segs, offset=0.0):
    """Align Whisper-translate English segments to each NLLB line [start, end, spk, text].
    Returns list of Whisper English strings (same length as nllb_lines)."""
    segs = []
    for s in whisper_en_segs or []:
        if isinstance(s, dict):
            a, b, t = float(s["start"]) - offset, float(s["end"]) - offset, str(s.get("text", "")).strip()
        else:
            a, b, t = float(s[0]) - offset, float(s[1]) - offset, str(s[3]).strip()
        if t and b > a:
            segs.append((a, b, t))
    segs.sort(key=lambda x: x[0])
    aligned = []
    for l in nllb_lines:
        la, lb = float(l[0]), float(l[1])
        parts = []
        for sa, sb, st in segs:
            ov = min(lb, sb) - max(la, sa)
            if ov <= 0:
                continue
            sdur = max(0.05, sb - sa)
            ldur = max(0.05, lb - la)
            if ov >= 0.4 or ov >= 0.35 * min(sdur, ldur):
                parts.append(st)
        aligned.append(" ".join(parts).strip())
    return aligned


def check_line_faithfulness(native_text, nllb_en, whisper_en="", source_language="hi",
                            back_native=None, min_overlap=0.22):
    """Per-line faithfulness check comparing NLLB English vs Whisper English + source keywords + numbers +
    optional back-translation similarity.

    Returns (ok: bool, score: float, reasons: list[str], details: dict).
    """
    reasons = []
    nllb_s = str(nllb_en or "").strip()
    whisp_s = str(whisper_en or "").strip()
    nat_s = str(native_text or "").strip()

    # 1. Never loosen the broken-line check
    probs = quality.line_problems(nllb_s)
    if not nllb_s or probs:
        reasons.append("broken English line: " + (", ".join(probs) or "empty"))

    # 2. Numbers survival (years and multi-digit numbers from native source must survive in NLLB)
    nat_nums = extract_numbers(nat_s)
    nllb_nums = extract_numbers(nllb_s)
    whisp_nums = extract_numbers(whisp_s)
    # Require 4-digit years and numbers confirmed by both native & whisper (or explicit digits in native)
    nat_digits = set(re.findall(r"\b\d{2,}\b", normalize_digits(nat_s)))
    must_nums = {n for n in nat_nums if len(n) >= 4} | nat_digits | (nat_nums & whisp_nums)
    missing_nums = sorted(n for n in must_nums if n not in nllb_nums)
    if missing_nums:
        reasons.append(f"number(s) lost or altered: {', '.join(missing_nums)}")

    # 3. High-signal Indic concept survival (e.g., mud wall must not turn into a place name)
    nllb_words_raw = set(re.findall(r"[a-z]+", nllb_s.casefold()))
    nllb_canon = content_tokens(nllb_s)
    nllb_all = nllb_words_raw | nllb_canon
    missing_concepts = []
    if nat_s:
        for cname, cre, expected_en in SOURCE_CONCEPTS:
            if cre.search(nat_s):
                if not (nllb_all & expected_en):
                    missing_concepts.append(cname)
        # De-duplicate wall / mud_wall reporting
        if "mud_wall" in missing_concepts and "wall" in missing_concepts:
            missing_concepts.remove("wall")
    if missing_concepts:
        reasons.append(f"key source concept(s) lost: {', '.join(missing_concepts)}")

    # 4. Fabricated place-name check: "in/at/from ProperName" present in nllb_s but absent from both native & whisper
    # (catches Whisper/NLLB turning a Hindi phrase like "kacchi deewar" into "in Kachidwara")
    fabricated_places = []
    for m in _PLACE_PREP_RE.finditer(nllb_s):
        place = m.group(1)
        if place in _IGNORE_CAP:
            continue
        # If Whisper also has it (case-insensitive) or native contains it in Latin, it's corroborated
        if whisp_s and place.casefold() in whisp_s.casefold():
            continue
        if nat_s and place.casefold() in nat_s.casefold():
            continue
        # If a mud_wall/wall concept was lost and a fabricated place appeared, definitely flag
        if missing_concepts:
            fabricated_places.append(place)
        # Even without missing_concepts, flag suspicious uncorroborated place names when whisper disagrees
        elif whisp_s and _overlap_f1(content_tokens(nllb_s), content_tokens(whisp_s)) < 0.45:
            fabricated_places.append(place)
    if fabricated_places:
        reasons.append(f"uncorroborated place name: {', '.join(fabricated_places)}")

    # 5. Cross-check agreement between NLLB English and Whisper English
    ntok = content_tokens(nllb_s)
    wtok = content_tokens(whisp_s)
    overlap = _overlap_f1(ntok, wtok) if (ntok and wtok) else (1.0 if not whisp_s else 0.0)
    len_ratio = (max(len(ntok), len(wtok)) / max(1, min(len(ntok), len(wtok)))) if (ntok and wtok) else 1.0
    if whisp_s and len(ntok) >= 3 and len(wtok) >= 3:
        if overlap < min_overlap:
            reasons.append(f"NLLB and Whisper disagree badly (overlap {overlap:.2f} < {min_overlap:.2f})")
        elif len_ratio > 3.2 and overlap < 0.35:
            reasons.append(f"large length mismatch between NLLB and Whisper ({len_ratio:.1f}x, overlap {overlap:.2f})")

    # 6. Optional back-translation similarity check (NLLB EN -> source_language compared against native_text)
    bt_sim = None
    if back_native is not None and nat_s:
        bt_sim = round(_jaccard(_char_ngrams(nat_s, 3), _char_ngrams(back_native, 3)), 3)
        if len(nat_s) >= 20 and bt_sim < 0.14 and (not whisp_s or overlap < 0.45):
            reasons.append(f"back-translation drifted from source (char3 jaccard {bt_sim:.2f})")

    score = round(overlap if bt_sim is None else 0.65 * overlap + 0.35 * min(1.0, bt_sim * 2.5), 3)
    details = {
        "overlap": round(overlap, 3),
        "len_ratio": round(len_ratio, 2),
        "back_sim": bt_sim,
        "missing_nums": missing_nums,
        "missing_concepts": missing_concepts,
        "fabricated_places": fabricated_places,
    }
    return not reasons, score, reasons, details


def check_window_faithfulness(native_segs, nllb_lines, whisper_en_segs=None, source_language="hi",
                              offset=0.0, backtranslate_fn=None, max_bad_share=0.08):
    """Run faithfulness check over every line in a window.
    Returns (ok: bool, report: dict)."""
    if not nllb_lines:
        return False, {"ok": False, "lines": 0, "bad_count": 0, "bad_lines": [], "reason": "no dub lines"}

    aligned_whisp = align_crosscheck(nllb_lines, whisper_en_segs or [], offset=offset) if whisper_en_segs else [""] * len(nllb_lines)
    nat_texts = []
    for i, l in enumerate(nllb_lines):
        if i < len(native_segs):
            nat_texts.append(str(native_segs[i].get("text", "") if isinstance(native_segs[i], dict) else native_segs[i]))
        else:
            nat_texts.append("")

    back_texts = [None] * len(nllb_lines)
    if backtranslate_fn is not None:
        try:
            bt_out = backtranslate_fn([str(l[3]) for l in nllb_lines])
            if bt_out and len(bt_out) == len(nllb_lines):
                back_texts = bt_out
        except Exception as e:
            print("dubtranslate: back-translation skipped:", type(e).__name__, e)

    per_line = []
    bad = []
    for i, l in enumerate(nllb_lines):
        ok, score, reasons, det = check_line_faithfulness(
            nat_texts[i], l[3], aligned_whisp[i],
            source_language=source_language, back_native=back_texts[i],
        )
        entry = {
            "index": i,
            "start": l[0],
            "end": l[1],
            "native": nat_texts[i],
            "nllb_en": l[3],
            "whisper_en": aligned_whisp[i],
            "back_native": back_texts[i],
            "ok": ok,
            "score": score,
            "reasons": reasons,
            **det,
        }
        per_line.append(entry)
        if not ok:
            bad.append(entry)

    bad_share = len(bad) / len(nllb_lines)
    ok_all = len(nllb_lines) > 0 and bad_share <= max_bad_share
    reason = ""
    if not ok_all:
        sample = "; ".join(f"L{b['index']+1}: {', '.join(b['reasons'][:2])}" for b in bad[:3])
        reason = f"dub faithfulness failed ({len(bad)}/{len(nllb_lines)} lines): {sample}"
    return ok_all, {
        "ok": ok_all,
        "lines": len(nllb_lines),
        "bad_count": len(bad),
        "bad_share": round(bad_share, 3),
        "avg_score": round(sum(x["score"] for x in per_line) / len(per_line), 3),
        "reason": reason,
        "per_line": per_line,
    }


def _cache_key(window, source_language, native_segs, model_size=""):
    payload = {
        "w": [round(float(window[0]), 2), round(float(window[1]), 2)],
        "lang": source_language,
        "model": model_size or "",
        "native": [[round(float(s["start"]), 2), round(float(s["end"]), 2), str(s["text"])] for s in native_segs],
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()[:16]


def translate_window_nllb(native_segs, source_language, window, whisper_en_segs=None,
                          project_dir=None, translate_fn=None, backtranslate_fn=None,
                          offset=0.0, model_size="", use_cache=True):
    """Merge native segments inside window -> translate with NLLB-200 -> run faithfulness check -> cache.

    Returns dict with keys: cache_key, source_language, window, native_merged, lines, faithfulness.
    """
    w0, w1 = float(window[0]), float(window[1])
    # Filter native segments overlapping the window (+0.5s pad)
    win_nat = []
    for s in native_segs or []:
        a, b = float(s["start"]), float(s["end"])
        ov = min(b, w1 + 0.5) - max(a, w0 - 0.5)
        if ov <= 0:
            continue
        if ov < min(0.8, 0.45 * max(0.01, b - a)) and not (a >= w0 - 0.5 and b <= w1 + 0.5):
            continue
        win_nat.append({"start": round(max(a, w0 - 0.5), 2), "end": round(min(b, w1 + 0.5), 2), "text": str(s["text"]).strip()})

    merged_nat = merge_native_segments(win_nat)
    ckey = _cache_key((w0, w1), source_language, merged_nat, model_size=model_size)
    cache_path = Path(project_dir) / "dub_translation.json" if project_dir else None

    if use_cache and cache_path and cache_path.exists():
        try:
            cached = json.loads(cache_path.read_text())
            if cached.get("cache_key") == ckey and cached.get("lines"):
                return cached
        except Exception:
            pass

    if not merged_nat:
        res = {
            "cache_key": ckey,
            "source_language": source_language,
            "window": [round(w0, 2), round(w1, 2)],
            "native_merged": [],
            "lines": [],
            "faithfulness": {"ok": False, "lines": 0, "bad_count": 0, "reason": "no native segments in window", "per_line": []},
        }
        return res

    if translate_fn is None:
        from .localize import _get_translator, LANGUAGES
        if source_language not in LANGUAGES:
            raise ValueError(f"Unsupported source language for NLLB dub translation: {source_language}")
        tr = _get_translator()
        translate_fn = lambda texts: tr.translate_batch(texts, "en", source_language)
        if backtranslate_fn is None:
            backtranslate_fn = lambda texts: tr.translate_batch(texts, source_language, "en")

    en_texts = translate_fn([s["text"] for s in merged_nat])
    lines = []
    for s, et in zip(merged_nat, en_texts):
        cleaned = _clean_english(et)
        lines.append([round(s["start"] - offset, 2), round(s["end"] - offset, 2), "s1", cleaned])

    # Run dubmerge.merge_lines on the NLLB English lines too in case NLLB emitted a trailing comma/conjunction
    merged_lines, merge_info = dubmerge.merge_lines(lines)
    # Keep native_merged aligned with merged_lines if any English lines were joined further
    aligned_nat = []
    if len(merged_lines) == len(merged_nat):
        aligned_nat = merged_nat
    else:
        for ml in merged_lines:
            la, lb = float(ml[0]) + offset, float(ml[1]) + offset
            parts = [s["text"] for s in merged_nat if min(s["end"], lb) - max(s["start"], la) > 0.1]
            aligned_nat.append({"start": round(la, 2), "end": round(lb, 2), "text": " ".join(parts).strip()})

    ok_f, faith = check_window_faithfulness(
        aligned_nat, merged_lines, whisper_en_segs=whisper_en_segs,
        source_language=source_language, offset=offset, backtranslate_fn=backtranslate_fn,
    )

    res = {
        "cache_key": ckey,
        "source_language": source_language,
        "window": [round(w0, 2), round(w1, 2)],
        "native_merged": aligned_nat,
        "lines": merged_lines,
        "merge_info": merge_info,
        "faithfulness": faith,
    }
    if cache_path:
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_text(json.dumps(res, indent=2, ensure_ascii=False))
        except Exception:
            pass
    return res


def _covered_seconds(lines):
    spans = sorted((float(l[0]), float(l[1])) for l in lines if float(l[1]) > float(l[0]))
    total, cs, ce = 0.0, None, None
    for a, b in spans:
        if cs is None:
            cs, ce = a, b
        elif a <= ce:
            ce = max(ce, b)
        else:
            total += ce - cs
            cs, ce = a, b
    if cs is not None:
        total += ce - cs
    return total


def keep_faithful_subtitles(lines, per_line, window, min_coverage=0.80):
    """Drop unfaithful subtitle lines instead of failing the Short.

    The viewer hears the original voice, so a bad line can be omitted if the kept lines still cover
    at least min_coverage of the story window and at least 3 lines remain. Never rewrites a line.
    Returns (ok, kept_lines, info).
    """
    lines = list(lines or [])
    bad_idx = {int(e["index"]) for e in (per_line or []) if not e.get("ok")}
    kept = [l for i, l in enumerate(lines) if i not in bad_idx]
    w0, w1 = float(window[0]), float(window[1])
    span = max(0.01, w1 - w0)
    coverage = _covered_seconds(kept) / span
    ok = len(kept) >= 3 and coverage >= min_coverage
    return ok, kept, {
        "dropped": len(lines) - len(kept),
        "kept": len(kept),
        "coverage": round(coverage, 3),
        "min_coverage": min_coverage,
        "ok": ok,
    }
