"""Turn candidates into review/pending items + a project skeleton (projects/<id>/config.json)."""
from .common import ROOT, llm, load_yaml, parse_json_block, read_json, render_prompt, write_json
from .score import best_windows
from . import metadata, inserts

DEFAULT_VOICE = ["am_michael", 0.95]


def blank_script():
    return {"hook": "", "setup": "", "bridges": [], "takeaway": "", "check_flags": ["WRITE BY HAND: no LLM key"]}


def project_skeleton(c, transcript, w):
    """v1-style project config. Crop boxes are filled by 'python -m es prepare' (needs the video file)."""
    lines = [[round(s["start"], 2), round(s["end"], 2), "s1", s["text"]] for s in transcript["en"]
             if s["start"] >= w["start"] - 0.5 and s["end"] <= w["end"] + 0.5]
    return {"src": f"../../sources/{c['id']}.mp4",
            "segs": [[round(w["start"], 2), round(w["end"], 2), None, None, None]],
            "voices": {"s1": DEFAULT_VOICE}, "lines": lines,
            "title": ["", ""], "title_slots": {}, "closing": "",
            "credit": f"Source: {c.get('channel')} (YouTube, CC BY) · English AI dub",
            "inserts": [], "image_prompts": {},
            "todo": ["check/clean the English lines (Whisper translation)", "set speakers + Kokoro voices",
                     "write the 2-line hook band and closing caption", "run prepare (crop), tts, plan-inserts, images"]}


def draft_item(c, transcript, niche):
    wins = best_windows(transcript["native"], niche["lexicon"], *niche.get("window_s", [30, 55]), top=1) if transcript else []
    if transcript and not wins:  # native-script lexicon missed (e.g. Hindi in Latin/Urdu script): score the full English translation
        wins = best_windows(transcript["en"], niche["lexicon"], *niche.get("window_s", [30, 55]), top=1)
    if transcript and not wins:
        return None, None
    w = wins[0] if wins else {"start": None, "end": None, "score": c.get("pre_score", 0), "cats": [], "text": ""}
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
    for c in day["candidates"][:limit]:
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
    def pick(native):
        w = best_windows(native, niche["lexicon"], *niche.get("window_s", [30, 55]), top=1)
        return (w[0]["start"], w[0]["end"]) if w else None
    tr = for_candidate(old, pick=pick) if transcribe else None
    if tr is None:
        raise SystemExit(f"{item_id}: no transcript (source missing and download blocked)")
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
