"""Scheduled candidate generation. Uses the YouTube Data API (CC-only search) when YOUTUBE_API_KEY is
set - reliable on GitHub runners - and falls back to yt-dlp's flat search with the CC filter."""
import datetime as dt, json, subprocess, urllib.parse
from .common import ROOT, load_yaml, read_json, write_json
from .policy import classify
from .score import metadata_score
from . import rights, ytapi

CC_FILTER = "EgIwAQ%3D%3D"  # YouTube search filter: Creative Commons


def search(query, limit, cc=True, runner=subprocess.run):
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    if cc:
        url += "&sp=" + CC_FILTER
    cmd = ["yt-dlp", "--flat-playlist", "-J", "--playlist-end", str(limit), url]
    r = runner(cmd, capture_output=True, text=True, timeout=180)
    if r.returncode != 0 or not r.stdout.strip():
        print("search failed:", query, (r.stderr or "")[-200:])
        return []
    out = []
    for e in json.loads(r.stdout).get("entries") or []:
        if not e or not e.get("id"):
            continue
        out.append({"id": e["id"], "title": e.get("title"), "channel": e.get("channel") or e.get("uploader"),
                    "channel_id": e.get("channel_id"), "duration": e.get("duration"),
                    "views": e.get("view_count"), "url": f"https://www.youtube.com/watch?v={e['id']}",
                    "license": "creative_commons" if cc else None, "query": query, "via": "yt-dlp-flat"})
    return out


def api_search(query, limit, seen):
    ids = [i for i in ytapi.search_cc(query, limit) if i not in seen]
    return [ytapi.normalize(v, query) for v in ytapi.videos(ids)] if ids else []


def off_niche(c, niche):
    """Not a rights decision: keeps drafts to real-person story formats. A human still reviews every draft."""
    from .policy import _term
    t = (c.get("title") or "").casefold()
    if not any(_term(w, t) for w in niche.get("format_terms", [])):
        return "no story/interview word in the title"
    bad = next((w for w in niche.get("off_niche_terms", []) if _term(w, t)), None)
    if bad:
        return f"title term '{bad}'"
    if c.get("pre_score", 0) < niche.get("min_pre_score", 0):
        return f"emotion score {c.get('pre_score')} < {niche.get('min_pre_score')}"
    return None


def run(runner=subprocess.run, today=None, use_api=None):
    niche, sources = load_yaml("niche.yaml"), load_yaml("sources.yaml")
    use_api = ytapi.has_key() if use_api is None else use_api
    today = today or dt.date.today().isoformat()
    seen = set((read_json(ROOT / "data" / "seen.json", {}) or {}).get("ids", []))
    disc = sources.get("discovery", {})
    n = disc.get("max_results_per_query", 25)
    found, rejected, stats = [], [], {"searched": 0, "duplicates": 0}
    for q in niche["queries"]:
        try:
            batch = api_search(q, n, seen) if use_api else search(q, n, disc.get("cc_filter", True), runner)
        except Exception as e:  # one failed query must not kill the run
            print("query failed:", q, e); continue
        for c in batch:
            stats["searched"] += 1
            if c["id"] in seen:
                stats["duplicates"] += 1; continue
            seen.add(c["id"])
            c["tier"], c["tier_reason"] = classify(c, sources)
            c["rights"] = rights.check(c, sources, niche)
            c["pre_score"] = metadata_score((c.get("title") or "") + " " + (c.get("description") or "")[:300], niche["lexicon"])
            why = off_niche(c, niche)
            if c["rights"]["ok"] and why:
                c["rights"] = {**c["rights"], "ok": False, "reasons": c["rights"]["reasons"] + ["off-niche: " + why]}
            (found if c["rights"]["ok"] else rejected).append(c)
    found.sort(key=lambda c: -c["pre_score"])
    reasons = {}
    for c in rejected:
        k = c["rights"]["reasons"][0].split(" (")[0].split(":")[0]
        reasons[k] = reasons.get(k, 0) + 1
    for c in found + rejected:
        c.pop("description", None)
    write_json(ROOT / "data" / "candidates" / f"{today}.json",
               {"date": today, "via": "api" if use_api else "yt-dlp", "stats": stats, "reject_reasons": reasons,
                "candidates": found, "rejected": rejected[:200]})
    write_json(ROOT / "data" / "seen.json", {"ids": sorted(seen)[-20000:]})
    print(f"{today}: {stats['searched']} results, {len(found)} passed the rights screen, {len(rejected)} rejected {reasons}")
    return found
