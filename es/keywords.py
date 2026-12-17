"""Titles, tags and hashtags tuned for a fast hook, weighted by what has worked (data/learned.json)."""
import re
from collections import Counter
from .common import ROOT, load_yaml, read_json

STOP = set("""a an and are as at be been but by can could did do does for from had has have he her him his how i if in
into is it its just me my no not now of on or our out she so some than that the their them then there they this to too
up us was we were what when where which who will with would you your yes very much many more also all one two three
would should mostly every then""".split())


def learned(root=None):
    return read_json((root or ROOT) / "data" / "learned.json", {}) or {}


def acronyms(text):
    """Exam/condition names etc. (UPSC, NET, JRF). Hashtag-worthy only if said at least twice."""
    found = re.findall(r"\b[A-Z]{2,6}\b", (text or "").replace("U P S C", "UPSC"))
    cnt = Counter(w for w in found if w not in ("I", "OK", "TV"))
    return [w for w, _ in cnt.most_common()], [w for w, c in cnt.most_common() if c >= 2 and len(w) >= 3]


def topic_terms(text, band=None, n=8):
    """Acronyms from the dub + content words from the reviewer's hook band. No generic filler words."""
    acr, _ = acronyms(text)
    bw = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z']+", " ".join(band or [])) if len(w) > 3 and w.lower() not in STOP]
    seen, out = set(), []
    for t in acr + bw:
        if t.casefold() not in seen:
            seen.add(t.casefold()); out.append(t)
    return out[:n]


def score_title(t, cats, kw, lw):
    s = sum((lw.get("category_weights") or {}).get(c, 1.0) for c in cats)
    low = t.casefold()
    s += 0.3 * sum(1 for p in kw["power_words"] if re.search(r"\b" + re.escape(p) + r"\b", low))
    s += 0.2 * sum((lw.get("keyword_weights") or {}).get(w, 1.0) - 1.0 for w in re.findall(r"[a-z]+", low))
    L = len(t)
    s -= 0 if 28 <= L <= kw["max_title_chars"] else 1.0
    s += 0.2 if any(ch.isdigit() for ch in t) else 0
    return round(s, 3)


def titles(cats, slots, band=None, kw=None, lw=None):
    kw, lw = kw or load_yaml("keywords.yaml"), lw if lw is not None else learned()
    cands = []
    slots = {k: v for k, v in (slots or {}).items() if v}
    band_t = " ".join(band).replace("  ", " ").strip() if band and any(band) else None
    if band_t:
        cands.append(band_t)
    pats = kw["title_patterns"]
    keys = [k for k in pats if k != "any" and set(k.split("+")) <= set(cats)] + ["any"]
    for k in keys:
        for p in pats.get(k) or []:
            try:
                cands.append(p.format(**slots))
            except KeyError:
                pass  # a slot the reviewer did not fill: skip rather than invent
    cands = [c[0].upper() + c[1:] for c in dict.fromkeys(c.strip() for c in cands if c.strip())]
    cands = [c for c in cands if len(c) <= kw["max_title_chars"]] or [c[:kw["max_title_chars"]] for c in cands]
    out = [{"title": c, "score": round(score_title(c, cats, kw, lw) + (kw.get("band_bonus", 1.0) if c == (band_t or "")[:1].upper() + (band_t or "")[1:] else 0), 3)} for c in cands]
    return sorted(out, key=lambda x: -x["score"])


def tags(cats, text, kw=None, lw=None, band=None):
    kw, lw = kw or load_yaml("keywords.yaml"), lw if lw is not None else learned()
    cw = lw.get("category_weights") or {}
    ordered = sorted(cats, key=lambda c: -cw.get(c, 1.0))
    out = []
    out += topic_terms(text, band, 6)
    for c in ordered:
        out += kw["category_tags"].get(c, [])
    out += kw["base_tags"]
    res, total = [], 0
    for t in dict.fromkeys(x.strip() for x in out if x.strip()):
        cost = len(t) + (2 if " " in t else 0) + 1
        if total + cost > kw["max_tags_chars"]:
            break
        res.append(t); total += cost
    tops = [kw["category_hashtags"][c] for c in ordered if c in kw["category_hashtags"]][:2]
    _, strong = acronyms(text)
    hashtags = ["#Shorts"] + tops + ["#" + a for a in strong[:1]]
    return res, list(dict.fromkeys(hashtags))[:4]
