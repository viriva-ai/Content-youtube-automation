"""Scheduled candidate generation. Uses the YouTube Data API (CC-only search) when YOUTUBE_API_KEY is
set - reliable on GitHub runners - and falls back to yt-dlp's flat search with the CC filter."""
import datetime as dt, json, re, subprocess, urllib.parse
from .common import ROOT, load_yaml, read_json, write_json
from .policy import classify
from .score import metadata_score
from . import rights, ytapi

CC_FILTER = "EgIwAQ%3D%3D"  # YouTube search filter: Creative Commons

# YouTube search `sp=` values, all keeping the Creative Commons filter (checked 18 Dec 2026: results never overlap an
# unfiltered search). Sort by view count / rating with CC returns (almost) the relevance list or almost nothing, so the
# rotation uses sort order + duration buckets + deeper result pages instead. Upload-date *filters* drop the CC flag
# and are not used.
SEARCH_MODES = {
    "cc_relevance": "EgIwAQ%3D%3D",            # CC, relevance
    "cc_upload_date": "CAISAjAB",             # CC, sorted by upload date
    "cc_relevance_4to20min": "EgQwARgD",      # CC, relevance, 4-20 min
    "cc_relevance_over20min": "EgQwARgC",     # CC, relevance, > 20 min
    "cc_upload_date_4to20min": "CAISBDABGAM%3D",   # CC, upload date, 4-20 min
    "cc_upload_date_over20min": "CAISBDABGAI%3D",  # CC, upload date, > 20 min
    "cc_relevance_deep": "EgIwAQ%3D%3D",       # CC, relevance, deeper page (flat_deep_results)
}


def search(query, limit, cc=True, runner=subprocess.run, sp=None):
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote(query)
    if sp:
        url += "&sp=" + sp
    elif cc:
        url += "&sp=" + CC_FILTER
    from .ytdlp import cmd as _yt
    cmd = _yt("--flat-playlist", "-J", "--playlist-end", str(limit), url)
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
    return list(dict.fromkeys(list(niche["queries"]) + list(pipe.get("queries") or []) + list(pipe.get("extra_queries") or []) + list(pipe.get("indic_queries") or []) + list(pipe.get("wide_queries") or [])))


INDIC_SCRIPT = re.compile(r"[\u0600-\u06FF\u0900-\u0DFF]")   # Urdu/Arabic + Devanagari ... Malayalam
INDIC_LATIN = re.compile(r"\b(kahani|kahaani|sangharsh|jeevan|zindagi|meri|mera|maa|mummy|papa|pita|gaon|gareeb|garib|mazdoor|kisan|mehnat|kathai|kadhai|katha|jeevitham|baduku|jibon|kahaniyan|vaazhkai|vazhkai|porattam|poratam)\b", re.I)
QUEUE = ROOT / "data" / "candidates" / "discovery_queue.json"
STATE = ROOT / "data" / "candidates" / "discovery_state.json"



ENGLISH_HINT = re.compile(
    r"\b(the|and|of|with|from|this|that|how|why|what|my|your|his|her|their|story|stories|life|interview|"
    r"success|struggle|journey|about|into|for|was|were|have|has|who|when|after|before)\b", re.I)
NEWS_CHANNEL = re.compile(r"news|live|\btv\b|samachar|समाचार|न्यूज", re.I)
NEWS_TITLE = re.compile(r"\|\|[^|]*(news|समाचार|न्यूज़|न्यूज)|\bnews\b|समाचार|ब्रेकिंग|breaking", re.I)
DISTRICT_COLON = re.compile(r"^\s*[^:|]{2,28}:\s*\S")
STORY_BOOST = re.compile(
    r"मेरी कहानी|संघर्ष की कहानी|आपबीती|मेरी आपबीती|माँ की कहानी|मां की कहानी|"
    r"என் கதை|என் வாழ்க்கை|నా కథ|నా జీవిత|ನನ್ನ ಕಥೆ|ನನ್ನ ಜೀವನ|"
    r"video\s*volunteers|indiaunheard|chal\s*chitra|"
    r"inspiring story of a mother|mother'?s struggle|"
    r"माँ का संघर्ष|मां का संघर्ष|विधवा माँ|विधवा मां",
    re.I)
TRUSTED_STORY_CHANNELS = re.compile(r"video\s*volunteers|chal\s*chitra|indiaunheard|community radio", re.I)


def looks_english_source(title, channel="", trusted=False):
    """True when the title/channel look like an English-language source.

    Indian-script titles and transliterated Indian-language titles are kept. Trusted community-video
    channels (VideoVolunteers, ChalChitra Abhiyaan) are kept even when their title is English, because
    the speech is often an Indian-language testimony. Caption language is used later, after transcription.
    """
    title, channel = title or "", channel or ""
    if trusted or TRUSTED_STORY_CHANNELS.search(channel):
        return False
    if INDIC_SCRIPT.search(title) or INDIC_SCRIPT.search(channel):
        return False
    if INDIC_LATIN.search(title) or INDIC_LATIN.search(channel):
        return False
    letters = [ch for ch in title if ch.isalpha()]
    if not letters:
        return False
    ascii_share = sum(1 for ch in letters if ord(ch) < 128) / len(letters)
    if ascii_share < 0.9:
        return False
    return bool(ENGLISH_HINT.search(title))


def news_bulletin(title, channel=""):
    """True for local news-bulletin patterns: district + colon titles, '|| ... News', news/live/TV/samachar channels."""
    title, channel = title or "", channel or ""
    if NEWS_CHANNEL.search(channel):
        return True
    if NEWS_TITLE.search(title):
        return True
    if DISTRICT_COLON.search(title) and not STORY_BOOST.search(title):
        return True
    return False


def story_rank_bonus(title, channel="", query=""):
    """Positive for first-person / NGO testimony signals; negative for news-bulletin patterns."""
    blob = " ".join([title or "", channel or "", query or ""])
    bonus = 0
    if STORY_BOOST.search(blob) or TRUSTED_STORY_CHANNELS.search(channel or ""):
        bonus += 4
    if news_bulletin(title, channel):
        bonus -= 6
    return bonus


def indic_priority(title, query=""):
    """2 = Indian-script title, 1 = transliterated Indian-language title or found by an Indian-language query, 0 = other."""
    title, query = title or "", query or ""
    if INDIC_SCRIPT.search(title):
        return 2
    if INDIC_LATIN.search(title) or INDIC_SCRIPT.search(query) or INDIC_LATIN.search(query):
        return 1
    return 0


def _screen(c, niche, sources):
    """Title-level screen shared by the flat search (same rules as before)."""
    tier, why = classify(c, sources)
    c["pre_score"] = metadata_score(c.get("title") or "", niche["lexicon"])
    reason = why if tier == "X" else (None if not c.get("duration") or c["duration"] >= niche.get("min_duration_s", 0) else "too short")
    if not reason and looks_english_source(c.get("title"), c.get("channel"), bool(c.get("trusted_channel"))):
        reason = "english-language source"
    return reason or off_niche({**c, "pre_score": max(c["pre_score"], niche.get("min_pre_score", 0))}, niche)


def _seed_queue():
    """Start the persistent queue from earlier flat-<date>.json files (already title-screened)."""
    q = read_json(QUEUE, None)
    if q is not None:
        q.setdefault("items", []); q.setdefault("seen_ids", [])
        return q
    q = {"version": 1, "items": [], "seen_ids": []}
    ids = set()
    done = set()
    for f in sorted((ROOT / "data" / "candidates").glob("flat-*.json")):
        d = read_json(f, {}) or {}
        done = set((read_json(ROOT / "data" / "seen.json", {}) or {}).get("ids", []))
        for c in d.get("candidates", []):
            if c.get("id") and c["id"] not in ids and c["id"] not in done:
                ids.add(c["id"])
                q["items"].append(_qitem(c, d.get("date") or "", c.get("query") or "", "seed:" + f.name))
    # ids the box already enriched/rejected, and every id earlier flat searches looked at, are never re-queued
    q["seen_ids"] = sorted(ids | done | set((read_json(ROOT / "data" / "seen.json", {}) or {}).get("ids", [])))
    return q


def _qitem(c, first_seen, query, mode):
    ip = indic_priority(c.get("title"), query)
    return {"id": c["id"], "title": c.get("title"), "channel": c.get("channel"), "channel_id": c.get("channel_id"),
            "duration": c.get("duration"), "views": c.get("views"), "url": c.get("url") or f"https://www.youtube.com/watch?v={c['id']}",
            "license": "creative_commons", "first_seen": first_seen, "query": query, "mode": mode,
            "indic_priority": ip, "indic_title": ip == 2, "pre_score": c.get("pre_score", 0), "status": "pending"}


def _rank(items):
    return sorted(items, key=lambda c: (-(c.get("indic_priority") or 0),
                                        -(story_rank_bonus(c.get("title"), c.get("channel"), c.get("query") if isinstance(c.get("query"), str) else "")),
                                        -(c.get("pre_score") or 0), c.get("first_seen") or ""))


def _prune(q, pipe, today):
    """Keep the queue bounded: drop entries older than queue_max_age_days, then the lowest-priority tail beyond
    queue_max_items. seen_ids keeps pruned ids from being queued again (capped to the most recent seen_ids_max)."""
    max_age = int(pipe.get("queue_max_age_days", 60))
    cap = int(pipe.get("queue_max_items", 6000))
    cutoff = (dt.date.fromisoformat(today) - dt.timedelta(days=max_age)).isoformat()
    items = [c for c in q["items"] if (c.get("first_seen") or today) >= cutoff]
    if len(items) > cap:
        items = sorted(_rank(items)[:cap], key=lambda c: c.get("first_seen") or "")
    q["items"] = items
    smax = int(pipe.get("seen_ids_max", 60000))
    if len(q["seen_ids"]) > smax:
        keep = {c["id"] for c in items}
        rest = [i for i in q["seen_ids"] if i not in keep]
        q["seen_ids"] = sorted(keep) + rest[-(smax - len(keep)):] if smax > len(keep) else sorted(keep)
    return q



def _rotation(queries, k, today):
    """k API queries per day, rotating through the list so every query runs every few days."""
    if not k or k >= len(queries):
        return queries
    off = (dt.date.fromisoformat(today).toordinal() * k) % len(queries)
    return (queries + queries)[off:off + k]


def flat_run(today=None, runner=subprocess.run, batch=None, mode=None):
    """GitHub Actions side (no API key, no downloads), run every 15 min, 24/7.

    Each run searches ONE rotating batch of queries (discovery.flat_batch_size) with ONE rotating search mode
    (SEARCH_MODES: CC + relevance / upload date / duration buckets / deep page). The cursor lives in
    data/candidates/discovery_state.json. Results go through the title-level screen and NEW ids are appended to the
    persistent deduplicated queue data/candidates/discovery_queue.json (never re-queued: queue seen_ids).
    data/candidates/flat-<date>.json stays as a compatible snapshot of the whole queue (Indic priority first).
    The box enriches queue ids with videos.list and runs the full rights screen."""
    import os
    niche, sources = load_yaml("niche.yaml"), load_yaml("sources.yaml")
    pipe = (load_yaml("pipeline.yaml") or {}).get("discovery", {})
    today = today or dt.datetime.now(dt.timezone.utc).date().isoformat()
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    n = int(pipe.get("flat_results_per_query", 100))
    deep = int(pipe.get("flat_deep_results", 200))
    queries = _queries(niche, pipe)
    modes = list(pipe.get("search_modes") or SEARCH_MODES)
    modes = [m for m in modes if m in SEARCH_MODES] or list(SEARCH_MODES)
    state = read_json(STATE, {}) or {}
    cursor = int(state.get("cursor", 0))
    runs = int(state.get("runs", 0))
    bsize = int(batch or os.environ.get("FELT_FLAT_BATCH") or pipe.get("flat_batch_size", 24))
    if os.environ.get("FELT_FLAT_ALL"):
        bsize = len(queries)
    bsize = max(1, min(bsize, len(queries)))
    mode = mode or modes[runs % len(modes)]
    batch_q = [queries[(cursor + i) % len(queries)] for i in range(bsize)]
    limit = deep if mode.endswith("_deep") else n

    q = _seed_queue()
    queued = {c["id"] for c in q["items"]}
    # ids already enriched/rejected by the box (committed data/seen.json) are never queued again
    known = set(q["seen_ids"]) | queued | set((read_json(ROOT / "data" / "seen.json", {}) or {}).get("ids", []))
    drop, per_q, ids, new_items, failed = {}, {}, set(), [], 0
    for query in batch_q:
        res = search(query, limit, True, runner, sp=SEARCH_MODES[mode])
        per_q[query] = len(res)
        failed += not res
        for c in res:
            if c["id"] in ids:
                continue
            ids.add(c["id"])
            if c["id"] in known:
                continue
            known.add(c["id"])
            reason = _screen(c, niche, sources)
            if reason:
                k = reason.split(":")[0].split(" (")[0]
                drop[k] = drop.get(k, 0) + 1
            else:
                new_items.append(_qitem(c, today, query, mode))
    q["items"] += new_items
    q["seen_ids"] = sorted(set(q["seen_ids"]) | known)
    _prune(q, pipe, today)
    ranked = _rank(q["items"])
    q.update(version=1, updated=now, count=len(q["items"]),
             indic_items=sum(1 for c in q["items"] if c.get("indic_priority")),
             note="Persistent discovery queue (GitHub Actions, every 15 min). Items are pending candidates; the box tracks enriched/rejected ids locally in data/seen.json.")
    q = {k: q[k] for k in ("version", "updated", "count", "indic_items", "note", "items", "seen_ids") if k in q}
    write_json(QUEUE, q)

    # snapshot for compatibility (daily_prep / _flat_ids read flat-<date>.json)
    snap_drop = dict(drop)
    write_json(ROOT / "data" / "candidates" / f"flat-{today}.json",
               {"date": today, "via": "yt-dlp-flat (GitHub Actions, persistent queue snapshot)", "updated": now,
                "queries": len(queries), "batch_queries": len(batch_q), "mode": mode,
                "results_per_query": per_q, "title_screen_rejects": snap_drop, "new_this_run": len(new_items),
                "ids": [c["id"] for c in ranked], "candidates": ranked})

    ok_searches = len(batch_q) - failed
    if ok_searches > 0:   # advance only if YouTube answered at least one search (otherwise retry the same batch)
        state.update(cursor=(cursor + bsize) % len(queries), runs=runs + 1)
    state.update(updated=now, queries_total=len(queries), batch_size=bsize, modes=modes, last_mode=mode,
                 last_batch=batch_q, last_new=len(new_items), last_results=sum(per_q.values()),
                 last_failed_searches=failed, queue_count=len(q["items"]),
                 cycles_done=round((runs + 1) * bsize / len(queries), 2))
    hist = (state.get("history") or [])[-95:]
    hist.append({"at": now, "mode": mode, "queries": len(batch_q), "results": sum(per_q.values()), "new": len(new_items), "failed": failed})
    state["history"] = hist
    write_json(STATE, state)
    print(f"flat {today} run {runs + 1}: mode {mode}, batch {len(batch_q)}/{len(queries)} queries from cursor {cursor}, "
          f"{sum(per_q.values())} results, {len(ids)} unique, {failed} failed searches, {len(new_items)} new queued, "
          f"queue {len(q['items'])} ({q['indic_items']} indic), rejects {drop}")
    if ok_searches == 0:
        raise SystemExit("all searches failed (YouTube throttling?)")
    return new_items


def _flat_ids(today):
    """Queue ids in priority order (Indic first), then recent flat snapshots."""
    out = [c["id"] for c in _rank((read_json(QUEUE, {}) or {}).get("items", []))]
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
        flat = [i for i in _flat_ids(today) if i not in seen]   # GitHub queue (priority order) + flat snapshots
        stats["flat_ids_waiting"] = len(flat)
        lim = int(pipe.get("queue_enrich_per_run") or 0)
        if lim:
            flat = flat[:lim]      # enrich the highest-priority waiting ids first; the rest stay queued for later runs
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
    for c in found:   # Indian-language titles first (main path), then transliterated/Indic-query finds, then score
        c["indic_priority"] = indic_priority(c.get("title"), c.get("query") if isinstance(c.get("query"), str) else "")
    found.sort(key=lambda c: (-c["indic_priority"],
                              -story_rank_bonus(c.get("title"), c.get("channel"), c.get("query") if isinstance(c.get("query"), str) else ""),
                              -c["pre_score"]))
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
