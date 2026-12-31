"""Shorts-first cadence + winning-Short gate for long videos (YPP safety, 25 Dec 2026).

Cadence (config/pipeline.yaml schedule, mirrored in config/schedule.yaml):
  - 1 Short per day, at the 20:30 IST slot.
  - Long videos are NOT produced or uploaded on a blind daily schedule. A long video is allowed only when at
    least one already-published Felt Stories Short has reached schedule.long_gate.min_views (default 1000)
    public views, read with the YouTube Data API (videos.list statistics, API key only).
  - If the stats cannot be read, the gate stays CLOSED (fail closed).

Used by the local (untracked) scripts ready_to_upload/run_slot.py, daily_engine.py and produce.py.
"""
import json, os, urllib.parse, urllib.request
from .common import ROOT, load_yaml, read_json

DEFAULT_MIN_VIEWS = 1000
UPLOADED = ROOT / "ready_to_upload" / "uploaded.json"


def schedule():
    return load_yaml("pipeline.yaml").get("schedule") or {}


def gate_config():
    g = dict(schedule().get("long_gate") or {})
    g.setdefault("enabled", True)
    g.setdefault("min_views", DEFAULT_MIN_VIEWS)
    return g


def published_short_ids(uploaded_path=None):
    up = read_json(uploaded_path or UPLOADED, {"uploads": []}) or {"uploads": []}
    ids = []
    for u in up.get("uploads", []):
        if u.get("video_id") and u.get("kind", "short") == "short" and u["video_id"] not in ids:
            ids.append(u["video_id"])
    return ids


def fetch_views(ids, api_key=None, timeout=30):
    """{video_id: view_count} from the public YouTube Data API. Raises on failure."""
    key = api_key or os.environ.get("YOUTUBE_API_KEY")
    if not key:
        raise RuntimeError("YOUTUBE_API_KEY not set")
    out = {}
    for i in range(0, len(ids), 50):
        q = urllib.parse.urlencode({"part": "statistics", "id": ",".join(ids[i:i + 50]), "key": key})
        with urllib.request.urlopen("https://www.googleapis.com/youtube/v3/videos?" + q, timeout=timeout) as r:
            data = json.loads(r.read())
        for it in data.get("items", []):
            out[it["id"]] = int((it.get("statistics") or {}).get("viewCount", 0))
    return out


def long_gate(uploaded_path=None, views=None, fetch=None):
    """{"open": bool, "reason": str, "views": {...}, "min_views": n, "winners": [ids]}.

    views: optional {id: count} (tests). fetch: optional callable(ids) -> {id: count}."""
    g = gate_config()
    min_views = int(g.get("min_views", DEFAULT_MIN_VIEWS))
    if not g.get("enabled", True):
        return {"open": True, "reason": "long_gate disabled in config", "views": {}, "min_views": min_views, "winners": []}
    ids = published_short_ids(uploaded_path)
    if not ids:
        return {"open": False, "reason": "no published Felt Stories Shorts yet", "views": {}, "min_views": min_views, "winners": []}
    try:
        stats = views if views is not None else (fetch or fetch_views)(ids)
    except Exception as e:
        return {"open": False, "reason": f"public view stats unavailable ({type(e).__name__}): gate stays closed",
                "views": {}, "min_views": min_views, "winners": []}
    winners = [i for i in ids if int(stats.get(i, 0)) >= min_views]
    best = max([int(stats.get(i, 0)) for i in ids] or [0])
    if winners:
        return {"open": True, "reason": f"winning Short {winners[0]} has >= {min_views} views", "views": stats,
                "min_views": min_views, "winners": winners}
    return {"open": False, "reason": f"no published Short has reached {min_views} views yet (best {best})",
            "views": stats, "min_views": min_views, "winners": []}


def short_queue_blocked(st):
    """True if a pending item must stay out of the SHORT production queue.

    A failed or staged Short stays out. A staged long video stays out.
    A long-video attempt that failed at frames or rights does NOT exclude the item when the Short
    itself was never tried (status missing) or is waiting for a retry. 31 Dec 2026.
    """
    st = st or {}
    if st.get("status") in ("failed", "staged"):
        return True
    if st.get("long_status") == "staged":
        return True
    return False
