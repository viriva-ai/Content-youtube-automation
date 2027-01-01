"""Turn candidates into review/pending items + a project skeleton (projects/<id>/config.json)."""
from .common import ROOT, llm, load_yaml, parse_json_block, read_json, render_prompt, write_json
from .score import best_windows, segment_scores, densest_window
from . import metadata, inserts

DEFAULT_VOICE = ["am_michael", 0.95]


def cached_audio(item_id, c):
    """Audio for the translation pass: local source video if handed off, else projects/<id>/audio.mp3 (downloaded once)."""
    import tempfile, shutil
    local = ROOT / "sources" / f"{item_id}.mp4"
    if local.exists():
        return local
    dest = ROOT / "projects" / item_id / "audio.mp3"
    if dest.exists():
        return dest
    from .transcribe import fetch_audio
    with tempfile.TemporaryDirectory() as d:
        a = fetch_audio(c["url"], d)
        if not a:
            return None
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(a, dest)
    return dest


def blank_script():
    return {"hook": "", "setup": "", "bridges": [], "takeaway": "", "check_flags": ["WRITE BY HAND: no LLM key"]}


def window_lines(en, start, end, pad=0.5):
    """English segments overlapping [start, end], clipped to the window (+pad). A segment that only partly
    overlaps is kept when at least half of it (or >= 1 s) lies inside."""
    out = []
    for s in en:
        a, b = float(s["start"]), float(s["end"])
        ov = min(b, end + pad) - max(a, start - pad)
        if ov <= 0:
            continue
        if ov < min(1.0, 0.5 * max(0.01, b - a)) and not (a >= start - pad and b <= end + pad):
            continue
        out.append([round(max(a, start - pad), 2), round(min(b, end + pad), 2), "s1", s["text"]])
    return out


def choose_window(transcript, niche):
    """Best emotional window: native-script lexicon, then the English translation, then (slightly relaxed,
    23 Dec 2026) a wider 24-68 s window, then the most speech-dense window of a story whose full transcript
    carries at least one emotion term. Returns the window dict or None."""
    if not transcript:
        return None
    lex = niche["lexicon"]
    lo, hi = niche.get("window_s", [30, 55])
    wins = best_windows(transcript["native"], lex, lo, hi, top=1) or best_windows(transcript["en"], lex, lo, hi, top=1)
    if wins:
        return {**wins[0], "how": "lexicon"}
    rlo, rhi = niche.get("window_s_relaxed", [24, 68])
    wins = best_windows(transcript["native"], lex, rlo, rhi, top=1) or best_windows(transcript["en"], lex, rlo, rhi, top=1)
    if wins:
        return {**wins[0], "how": "lexicon_relaxed_length"}
    whole_hits = segment_scores(transcript["en"], lex) + segment_scores(transcript["native"], lex)
    if sum(x["score"] for x in whole_hits) <= 0:
        return None
    w = densest_window(transcript["en"] or transcript["native"], lo, hi)
    return {**w, "how": "speech_density_fallback"} if w else None


def project_skeleton(c, transcript, w):
    """v1-style project config. Crop boxes are filled by 'python -m es prepare' (needs the video file)."""
    # Every English segment that overlaps the window (was: only segments fully inside it, so a translated
    # segment straddling a window edge was dropped and the project could end up with lines == []).
    lines = window_lines(transcript["en"], w["start"], w["end"])
    return {"src": f"../../sources/{c['id']}.mp4",
            "segs": [[round(w["start"], 2), round(w["end"], 2), None, None, None]],
            "voices": {"s1": DEFAULT_VOICE}, "lines": lines,
            "title": ["", ""], "title_slots": {}, "closing": "",
            "credit": f"Source: {c.get('channel')} (YouTube, CC BY) · original voice, English subtitles",
            "inserts": [], "image_prompts": {},
            "todo": ["check/clean the English lines (Whisper translation)", "set speakers + Kokoro voices",
                     "write the 2-line hook band and closing caption", "run prepare (crop), tts, plan-inserts, images"]}


def draft_item(c, transcript, niche):
    if transcript:
        w = choose_window(transcript, niche)
        if not w:
            return None, None
    else:
        w = {"start": None, "end": None, "score": c.get("pre_score", 0), "cats": [], "text": ""}
    if transcript:
        w["text_en"] = " ".join(s["text"] for s in transcript["en"] if s["start"] >= w["start"] - 1 and s["end"] <= w["end"] + 1)
    prompt = render_prompt("framing_script.md", license=c.get("tier_reason"), source_url=c["url"],
                           speaker=c.get("channel"), transcript_en=w.get("text_en", "(transcript pending)"))
    script = parse_json_block(llm(prompt)) or blank_script()
    item = {**c, "window": w, "script": script, "status": "pending_review",
            "voice": {"type": "ai_stock", "engine": "kokoro"}, "approved": False, "reviewer": None,
            "license_verified": False, "facts_checked": False, "ai_disclosure_decided": False,
            "no_minors_confirmed": False, "frames_checked": False, "watched_final_render": False,
            "needs_transcript": transcript is None}
    item["metadata"] = metadata.build(item)
    proj = project_skeleton(c, transcript, w) if transcript else None
    if proj:
        item["project"] = f"projects/{c['id']}"
    return item, proj


def run(date, transcribe=False, limit=5):
    niche = load_yaml("niche.yaml")
    day = read_json(ROOT / "data" / "candidates" / f"{date}.json", {"candidates": []})
    made = tried = fetched = 0
    # limit = how many NEW pending drafts to write. Already-drafted items at the top of the ranked
    # list must not consume the limit, or later rights-passed candidates never reach review/pending.
    for c in day["candidates"]:
        if made >= limit:
            break
        if not (c.get("rights") or {}).get("ok", True):
            continue
        dest = ROOT / "review" / "pending" / f"{c['id']}.json"
        if (ROOT / "review" / "approved" / f"{c['id']}.json").exists() or (ROOT / "review" / "rejected" / f"{c['id']}.json").exists():
            continue
        if dest.exists():
            # A pending draft made without a transcript (the scheduled discover job) may be upgraded by a
            # --transcribe run. Human-edited fields are kept; approved/rejected items are never touched.
            old = read_json(dest, {})
            if not (transcribe and old.get("status") == "pending_review" and not old.get("project")
                    and not old.get("approved")):
                continue
        tr = None
        if transcribe:
            from .transcribe import for_candidate
            tried += 1
            tr = for_candidate(c)
            if tr is None:
                print("transcribe: audio download failed for", c["id"])
                if dest.exists():
                    continue
            else:
                fetched += 1
        item, proj = draft_item(c, tr, niche)
        if item:
            if dest.exists():
                old = read_json(dest, {})
                if (old.get("script") or {}).get("hook"):
                    item["script"] = old["script"]
            write_json(dest, item)
            if proj:
                write_json(ROOT / "projects" / c["id"] / "config.json", proj)
            made += 1
    if transcribe:
        print(f"transcribe: tried {tried}, audio fetched {fetched}")
    print(f"drafted {made} review items")
    return made


def run_one(item_id, transcribe=True):
    """(Re)draft ONE pending item, e.g. after its source was handed off (sources/<id>.mp4 on the runner)."""
    niche = load_yaml("niche.yaml")
    dest = ROOT / "review" / "pending" / f"{item_id}.json"
    old = read_json(dest)
    if old is None:
        raise SystemExit(f"{item_id}: not in review/pending (approved items are never re-drafted)")
    from .transcribe import for_candidate
    cache = ROOT / "projects" / item_id / "transcript.json"
    tr = read_json(cache) if transcribe else None
    if tr:
        print(f"{item_id}: using cached transcript ({tr.get('source', 'whisper')})")
    elif transcribe:
        # Cheap path first: existing YouTube captions (manual or auto) instead of CPU Whisper on the whole source.
        from . import captions
        tr = captions.for_candidate(old)
        if tr is None:
            tr = for_candidate(old, translate=False)   # native pass; the English translation of the chosen window follows below
        if tr is not None:
            write_json(cache, tr)
    if tr is None:
        from .ytdlp import cooldown_left
        if transcribe and cooldown_left() > 0:
            raise SystemExit(f"{item_id}: DOWNLOAD_BLOCKED no transcript (YouTube bot check / cooldown)")
        raise SystemExit(f"{item_id}: no transcript (source missing and download blocked)")
    if tr["language"] != "en" and not tr.get("translated_window"):
        w = choose_window(tr, niche)
        if w:
            from .transcribe import translate_window, transcribe_window
            audio = cached_audio(item_id, old)
            if not audio:
                from .ytdlp import cooldown_left
                why = "DOWNLOAD_BLOCKED " if cooldown_left() > 0 else ""
                raise SystemExit(f"{item_id}: {why}no English translation: audio for the chosen window could not be downloaded")
            if not tr.get("native_window"):
                try:
                    tr["native_window"] = transcribe_window(audio, tr["language"], (w["start"], w["end"]))
                except Exception as e:
                    print(f"{item_id}: transcribe_window skipped:", type(e).__name__, e)
            tr["en"] = translate_window(audio, tr["language"], (w["start"], w["end"]))
            tr["translated_window"] = [w["start"], w["end"]]
            write_json(cache, tr)
    print(f"transcribed {item_id}: language {tr['language']}, {len(tr['native'])} segments")
    keep = {k: old[k] for k in ("id", "title", "channel", "channel_id", "duration", "views", "url", "license",
                                 "query", "via", "tier", "tier_reason", "rights", "pre_score") if k in old}
    item, proj = draft_item(keep, tr, niche)
    if proj:
        proj["source_language"] = tr["language"]
    if not item:
        print(f"{item_id}: transcript has no emotional window inside {niche.get('window_s')} s; left as is")
        return 0
    if (old.get("script") or {}).get("hook"):
        item["script"] = old["script"]
    write_json(dest, item)
    write_json(ROOT / "projects" / old["id"] / "config.json", proj)
    print(f"{item_id}: window {item['window']['start']}-{item['window']['end']} s, project projects/{old['id']}")
    return 1
