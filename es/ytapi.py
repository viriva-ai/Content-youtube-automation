"""Read-only YouTube Data API v3 client using an API key (YOUTUBE_API_KEY). Cannot upload.

Quota (Google docs, checked Dec 2026): search.list and videos.insert each have their own bucket of
100 calls/day at 1 unit per call; videos.list, channels.list and playlistItems.list cost 1 unit each
from the shared 10,000 units/day pool.
"""
import json, os, re, urllib.parse, urllib.request

BASE = "https://www.googleapis.com/youtube/v3/"


def has_key():
    return bool(os.environ.get("YOUTUBE_API_KEY"))


def get(path, **params):
    params = {k: v for k, v in params.items() if v is not None}
    params["key"] = os.environ["YOUTUBE_API_KEY"]
    with urllib.request.urlopen(BASE + path + "?" + urllib.parse.urlencode(params), timeout=60) as r:
        return json.loads(r.read())


def search_cc(query, n=25, region="IN", lang=None, duration=None):
    """Video ids from a Creative-Commons-only search (videoLicense=creativeCommon)."""
    ids, token = [], None
    while len(ids) < n:
        d = get("search", part="snippet", q=query, type="video", videoLicense="creativeCommon",
                maxResults=min(50, n - len(ids)), regionCode=region, relevanceLanguage=lang,
                videoDuration=duration, pageToken=token)
        ids += [i["id"]["videoId"] for i in d.get("items", []) if i.get("id", {}).get("videoId")]
        token = d.get("nextPageToken")
        if not token:
            break
    return ids


def videos(ids):
    out = []
    for i in range(0, len(ids), 50):
        d = get("videos", part="snippet,contentDetails,status,statistics", id=",".join(ids[i:i + 50]))
        out += d.get("items", [])
    return out


def iso_seconds(s):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return None
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se


def normalize(v, query=None):
    sn, cd, st, stt = v.get("snippet", {}), v.get("contentDetails", {}), v.get("status", {}), v.get("statistics", {})
    return {"id": v["id"], "title": sn.get("title"), "channel": sn.get("channelTitle"),
            "channel_id": sn.get("channelId"), "duration": iso_seconds(cd.get("duration")),
            "views": int(stt.get("viewCount", 0) or 0), "likes": int(stt.get("likeCount", 0) or 0),
            "url": "https://www.youtube.com/watch?v=" + v["id"],
            "license": "creative_commons" if st.get("license") == "creativeCommon" else "youtube",
            "definition": cd.get("definition"), "made_for_kids": st.get("madeForKids"),
            "licensed_content": cd.get("licensedContent"), "published": sn.get("publishedAt"),
            "description": (sn.get("description") or "")[:3000], "tags": sn.get("tags") or [],
            "audio_language": sn.get("defaultAudioLanguage"), "query": query, "via": "api"}


def channel_videos(handle=None, channel_id=None, limit=200):
    """Public stats of a channel's uploads (works for our own channel or a benchmark)."""
    d = get("channels", part="contentDetails,snippet,statistics",
            forHandle=handle.lstrip("@") if handle else None, id=channel_id)
    if not d.get("items"):
        return None, []
    ch = d["items"][0]
    pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]
    ids, token = [], None
    while len(ids) < limit:
        p = get("playlistItems", part="contentDetails", playlistId=pl, maxResults=50, pageToken=token)
        ids += [i["contentDetails"]["videoId"] for i in p.get("items", [])]
        token = p.get("nextPageToken")
        if not token:
            break
    return ch, [normalize(v) for v in videos(ids[:limit])]
