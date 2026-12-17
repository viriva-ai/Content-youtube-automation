"""Scheduled candidate generation. Uses the YouTube Data API (CC-only search) when YOUTUBE_API_KEY is
set - reliable on GitHub runners - and falls back to yt-dlp's flat search with the CC filter."""
import datetime as dt, json, re, subprocess, urllib.parse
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


PERSONAL = re.compile(r"\b(my|i|me|her|his|she|he|mother|father|maa|papa|son|daughter|wife|husband|family|life|journey|struggle|lost|story)\b", re.I)
TALK = re.compile(r"\b(podcast|interview|episode|ep\.?\s*\d+|talk show|panel|in conversation|q&a)\b", re.I)
STORYISH = re.compile(r"\b(story|stories|journey|struggle|life|lost|became|survived|fought|overcame|from|my)\b|कहानी|सफर|संघर्ष", re.I)


def off_niche(c, niche):
    """Not a rights decision: keeps drafts to real-person personal-story formats (no news, motivational talks,
    generic podcasts, scripted/animated stories). Later stages still check frames, hook and voice automatically."""
    from .policy import _term
    t = (c.get("title") or "").casefold()
    if not c.get("trusted_channel") and not any(_term(w, t) for w in niche.get("format_terms", [])):
        return "no story/interview word in the title"
    bad = next((w for w in niche.get("off_niche_terms", []) if _term(w, t)), None)
    if bad:
        return f"title term '{bad}'"
    if TALK.search(t) and not STORYISH.search(t):
        return "podcast/interview without a personal story in the title"
    if c.get("pre_score", 0) < niche.get("min_pre_score", 0):
        return f"emotion score {c.get('pre_score')} < {niche.get('min_pre_score')}"
    return None


def _queries(niche, pipe):
    """All queries (niche.yaml + pipeline.yaml discovery.queries + discovery.extra_queries).
    FELT_QUERIES (newline separated) overrides the list for a test run."""
    import os
    if os.environ.get("FELT_QUERIES"):
        return [q.strip() for q in os.environ["FELT_QUERIES"].splitlines() if q.strip()]
    return list(dict.fromkeys(list(niche["queries"]) + list(pipe.get("queries") or []) + list(pipe.get("extra_queries") or []) + list(pipe.get("indic_queries") or [])))


def _rotation(queries, k, today):
    """k API queries per day, rotating through the list so every query runs every few days."""
    if not k or k >= len(queries):
        return queries
    off = (dt.date.fromisoformat(today).toordinal() * k) % len(queries)
    return (queries + queries)[off:off + k]


def flat_run(today=None, runner=subprocess.run):
    """GitHub Actions side (no API key, no downloads): yt-dlp CC search pages for every query + title-level
    screen. Writes data/candidates/flat-<date>.json; the box enriches these ids with videos.list and runs the
    full rights screen. Search pages work on runners; per-video downloads do not, so none are attempted."""
    niche, sources = load_yaml("niche.yaml"), load_yaml("sources.yaml")
    pipe = (load_yaml("pipeline.yaml") or {}).get("discovery", {})
    today = today or dt.date.today().isoformat()
    n = pipe.get("flat_results_per_query", 40)
    seen = set((read_json(ROOT / "data" / "seen.json", {}) or {}).get("ids", []))
    keep, drop, per_q, ids = [], {}, {}, set()
    for q in _queries(niche, pipe):
        batch = search(q, n, True, runner)
        per_q[q] = len(batch)
        for c in batch:
            if c["id"] in ids or c["id"] in seen:
                continue
            ids.add(c["id"])
            tier, why = classify(c, sources)
            c["pre_score"] = metadata_score(c.get("title") or "", niche["lexicon"])
            reason = why if tier == "X" else (None if not c.get("duration") or c["duration"] >= niche.get("min_duration_s", 0) else "too short")
            reason = reason or off_niche({**c, "pre_score": max(c["pre_score"], niche.get("min_pre_score", 0))}, niche)
            if reason:
                k = reason.split(":")[0].split(" (")[0]
                drop[k] = drop.get(k, 0) + 1
            else:
                keep.append(c)
    # Indian-language titles first (main path: non-English Indian speech dubbed into English), then emotion score
    for c in keep:
        c["indic_title"] = bool(re.search(r"[\u0900-\u0DFF]", c.get("title") or ""))
    keep.sort(key=lambda c: (not c["indic_title"], -c.get("pre_score", 0)))
    write_json(ROOT / "data" / "candidates" / f"flat-{today}.json",
               {"date": today, "via": "yt-dlp-flat (GitHub Actions)", "queries": len(per_q), "results_per_query": per_q,
                "title_screen_rejects": drop, "ids": [c["id"] for c in keep], "candidates": keep})
    print(f"flat {today}: {len(per_q)} queries, {sum(per_q.values())} results, {len(ids)} new unique, {len(keep)} kept after title screen {drop}")
    return keep


def _flat_ids(today):
    out = []
    for f in sorted((ROOT / "data" / "candidates").glob("flat-*.json"))[-3:]:
        out += (read_json(f, {}) or {}).get("ids", [])
    return list(dict.fromkeys(out))


def run(runner=subprocess.run, today=None, use_api=None):
    niche, sources = load_yaml("niche.yaml"), load_yaml("sources.yaml")
    use_api = ytapi.has_key() if use_api is None else use_api
    today = today or dt.date.today().isoformat()
    seen = set((read_json(ROOT / "data" / "seen.json", {}) or {}).get("ids", []))
    disc = sources.get("discovery", {})
    pipe = (load_yaml("pipeline.yaml") or {}).get("discovery", {}) if (ROOT / "config" / "pipeline.yaml").exists() else {}
    n = pipe.get("max_results_per_query") or disc.get("max_results_per_query", 25)
    allq = _queries(niche, pipe)
    import os
    queries = allq if os.environ.get("FELT_QUERIES") else _rotation(allq, pipe.get("api_queries_per_run"), today)
    found, rejected, stats = [], [], {"searched": 0, "duplicates": 0, "queries_total": len(allq), "queries_api": 0, "flat_ids": 0}
    pool = []
    for q in (queries if use_api else allq):
        try:
            if use_api:
                stats["queries_api"] += 1
                ids = [i for i in ytapi.search_cc(q, n) if i not in seen]
                pool += [(i, q) for i in ids]
            else:
                pool += [(c, q) for c in search(q, n, disc.get("cc_filter", True), runner)]
        except Exception as e:  # one failed query (or quota) must not kill the run
            print("query failed:", q, str(e)[:160])
            if "quota" in str(e).casefold() or "403" in str(e):
                break
    trusted = {}
    if use_api:
        # Trusted Indian community-video channels with Creative Commons uploads (the approved v1 sources came from
        # these). Their uploads are listed with playlistItems (1 unit per 50) - no search quota needed.
        for tc in pipe.get("trusted_channels") or []:
            try:
                ch = ytapi.get("channels", part="contentDetails", id=tc["id"])["items"][0]
                pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]
                ids, tok = [], None
                while len(ids) < int(tc.get("scan", 2000)):
                    pg = ytapi.get("playlistItems", part="contentDetails", playlistId=pl, maxResults=50, pageToken=tok)
                    ids += [i["contentDetails"]["videoId"] for i in pg.get("items", [])]
                    tok = pg.get("nextPageToken")
                    if not tok:
                        break
                new = [i for i in ids if i not in seen]
                stats.setdefault("trusted_channel_ids", {})[tc.get("name", tc["id"])] = len(new)
                for i in new:
                    trusted[i] = tc.get("name", tc["id"])
                    pool.append((i, "trusted:" + tc.get("name", tc["id"])))
            except Exception as e:
                print("trusted channel failed:", tc.get("name"), str(e)[:160])
        flat = [i for i in _flat_ids(today) if i not in seen]   # ids found by the GitHub Actions flat search
        stats["flat_ids"] = len(flat)
        pool += [(i, "github-flat") for i in flat]
        uniq = {}
        for i, q in pool:
            uniq.setdefault(i, q)
        batch = []
        try:
            batch = [ytapi.normalize(v, uniq.get(v["id"])) for v in ytapi.videos(list(uniq))]
        except Exception as e:
            print("videos.list failed:", str(e)[:160])
    else:
        batch = [c for c, _ in pool]
    for c in batch:
        stats["searched"] += 1
        if c["id"] in seen:
            stats["duplicates"] += 1; continue
        seen.add(c["id"])
        if c["id"] in trusted:
            c["trusted_channel"] = trusted[c["id"]]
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
