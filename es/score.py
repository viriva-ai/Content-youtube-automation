"""Transcript-based emotional-peak scoring. Input: segments [{start,end,text}]."""
import re


def _hits(text, terms):
    """Latin terms match at a word start ('died' does not hit 'studied'); Devanagari is substring."""
    t = (text or "").casefold()
    n = 0
    for term in terms:
        c = str(term).casefold()
        if c.isascii():
            n += re.search(r"(?<![a-z])" + re.escape(c), t) is not None
        else:
            n += c in t
    return n


def segment_scores(segments, lexicon):
    out = []
    for s in segments:
        score = 0.0
        cats = set()
        for cat, spec in lexicon.items():
            h = _hits(s["text"], spec["terms"])
            if h:
                score += spec.get("weight", 1.0) * min(h, 3)
                cats.add(cat)
        # arcs score higher: a struggle and a turn in the same moment is the format
        if {"struggle", "turn"} <= cats or {"loss", "turn"} <= cats:
            score *= 1.3
        out.append({**s, "score": round(score, 2), "cats": sorted(cats)})
    return out


def best_windows(segments, lexicon, min_s=30, max_s=55, top=3):
    """Slide over segments, return top non-overlapping windows by score density + arc bonus."""
    scored = segment_scores(segments, lexicon)
    cands = []
    for i in range(len(scored)):
        total, cats = 0.0, set()
        for j in range(i, len(scored)):
            dur = scored[j]["end"] - scored[i]["start"]
            if dur > max_s:
                break
            total += scored[j]["score"]
            cats |= set(scored[j]["cats"])
            if dur >= min_s:
                arc = 1.25 if ("turn" in cats and ({"struggle", "loss"} & cats)) else 1.0
                cands.append({"start": scored[i]["start"], "end": scored[j]["end"],
                              "score": round(total * arc, 2), "cats": sorted(cats),
                              "text": " ".join(x["text"] for x in scored[i:j + 1])})
    cands.sort(key=lambda c: -c["score"])
    picked = []
    for c in cands:
        if c["score"] <= 0:
            break
        if all(c["end"] <= p["start"] or c["start"] >= p["end"] for p in picked):
            picked.append(c)
        if len(picked) == top:
            break
    return picked


def metadata_score(title, lexicon):
    """Cheap pre-score from title/description when no transcript is available (GH runners)."""
    return round(sum(spec.get("weight", 1.0) * min(_hits(title or "", spec["terms"]), 2)
                     for spec in lexicon.values()), 2)


def densest_window(segments, min_s=30, max_s=55):
    """Window [min_s, max_s] with the most spoken words (fallback when emotion terms exist in the story but no
    scored window of the strict length exists). None if the transcript is shorter than min_s."""
    best = None
    for i in range(len(segments)):
        words = 0
        for j in range(i, len(segments)):
            dur = segments[j]["end"] - segments[i]["start"]
            if dur > max_s:
                break
            words += len(str(segments[j]["text"]).split())
            if dur >= min_s and (best is None or words > best["words"]):
                best = {"start": segments[i]["start"], "end": segments[j]["end"], "score": 0.0, "cats": [],
                        "words": words, "text": " ".join(x["text"] for x in segments[i:j + 1])}
    if best:
        best.pop("words")
    return best
