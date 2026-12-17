"""Feedback loop: public stats -> data/learned.json (emotion-category and keyword weights).

Source: our own channel once it has >= analytics.min_own_videos Shorts older than 2 days, otherwise a
benchmark channel (config/niche.yaml benchmark_handle). Uses only the API key (about 10 units per run).
Retention, CTR and swipe-away rate need the YouTube Analytics API with OAuth - not configured yet.
Weights are shrunk toward 1.0 for small samples and clipped to [0.7, 1.5] so one viral video cannot
swing the whole channel.
"""
import datetime as dt, math, os, re, statistics
from collections import defaultdict
from .common import ROOT, load_yaml, write_json, read_json
from . import ytapi
from .keywords import STOP
from .score import _hits


def cats_for(v, lexicon):
    text = " ".join([v.get("title") or "", (v.get("description") or "")[:300], " ".join(v.get("tags") or [])])
    return sorted(c for c, spec in lexicon.items() if _hits(text, spec["terms"]))


def weights(rows, key, k=10, lo=0.7, hi=1.5, min_n=3):
    allv = [r["vpd"] for r in rows]
    if not allv:
        return {}, {}
    base = statistics.median(allv) or 1.0
    groups = defaultdict(list)
    for r in rows:
        for g in key(r):
            groups[g].append(r["vpd"])
    w, n = {}, {}
    for g, vals in groups.items():
        if len(vals) < min_n:
            continue
        ratio = statistics.median(vals) / base
        shrunk = 1 + (ratio - 1) * len(vals) / (len(vals) + k)
        w[g], n[g] = round(min(hi, max(lo, shrunk)), 3), len(vals)
    return w, n


def _vocab(niche):
    """Only learn weights for words we would actually use (power words, tag words, lexicon), so a
    benchmark full of celebrity clips cannot push titles toward celebrity names."""
    kw = load_yaml("keywords.yaml")
    words = set(kw["power_words"])
    for tags in kw["category_tags"].values():
        for t in tags:
            words |= set(t.casefold().split())
    for spec in niche["lexicon"].values():
        for t in spec["terms"]:
            words |= set(str(t).casefold().split())
    return {w for w in words if len(w) >= 4}


def run(handle=None, benchmark=None, now=None):
    if not ytapi.has_key():
        print("analytics skipped: YOUTUBE_API_KEY not set"); return None
    niche = load_yaml("niche.yaml")
    own = handle or os.environ.get("CHANNEL_HANDLE") or niche.get("own_handle")
    now = now or dt.datetime.now(dt.timezone.utc)
    source, vids = None, []
    if own and not benchmark:
        ch, vids = ytapi.channel_videos(handle=own)
        vids = [v for v in vids if (v["duration"] or 999) <= 180]
        if len(vids) >= niche.get("min_own_videos", 20):
            source = own
    if source is None:
        source = benchmark or niche.get("benchmark_handle") or niche.get("channel_handle")
        ch, vids = ytapi.channel_videos(handle=source)
    rows = []
    for v in vids:
        pub = dt.datetime.fromisoformat(v["published"].replace("Z", "+00:00"))
        age = (now - pub).total_seconds() / 86400
        if age < 2 or (v["duration"] or 999) > 180:
            continue
        words = {w for w in re.findall(r"[a-z]{4,}", (v["title"] or "").casefold()) if w not in STOP}
        rows.append({"id": v["id"], "title": v["title"], "views": v["views"], "vpd": v["views"] / age,
                     "cats": cats_for(v, niche["lexicon"]), "words": sorted(words)})
    cw, cn = weights(rows, lambda r: r["cats"])
    vocab = _vocab(niche)
    kw, kn = weights(rows, lambda r: [w for w in r["words"] if w in vocab], min_n=4)
    kw = dict(sorted(kw.items(), key=lambda x: -abs(x[1] - 1))[:40])
    out = {"updated": now.isoformat(timespec="seconds"), "source": source, "shorts_used": len(rows),
           "median_views_per_day": round(statistics.median([r["vpd"] for r in rows]), 1) if rows else None,
           "category_weights": cw, "category_n": cn, "keyword_weights": kw,
           "uncategorised_share": round(sum(1 for r in rows if not r["cats"]) / max(1, len(rows)), 2),
           "top": [{k: r[k] for k in ("id", "title", "views", "cats")} for r in sorted(rows, key=lambda r: -r["vpd"])[:5]],
           "retention": "needs YouTube Analytics API (OAuth) - not configured"}
    write_json(ROOT / "data" / "learned.json", out)
    write_json(ROOT / "reports" / f"analytics-{now.date().isoformat()}.json", out)
    print(f"analytics: {source}, {len(rows)} Shorts, category weights {cw}")
    return out
