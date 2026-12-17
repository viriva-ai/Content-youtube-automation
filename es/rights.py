"""Automated rights screen. A candidate must pass ALL of these before it is drafted.
Anything a computer cannot judge (who is really in the footage, burned-in captions on the clip we
actually use, ownership of b-roll) is left as a flag for the human gate - never silently passed."""
import re
from .policy import classify


def _has(term, text):
    t = _cf(term)
    if t.isascii():
        return re.search(r"\b" + re.escape(t) + r"\b", text) is not None
    return t in text


def _cf(s):
    return (s or "").casefold()


def from_ytdlp(info):
    """Normalise a yt-dlp info.json into the candidate shape used everywhere else."""
    lic = _cf(info.get("license"))
    return {"id": info.get("id"), "title": info.get("title"), "channel": info.get("channel") or info.get("uploader"),
            "channel_id": info.get("channel_id"), "duration": info.get("duration"),
            "views": info.get("view_count"), "url": info.get("webpage_url") or f"https://www.youtube.com/watch?v={info.get('id')}",
            "license": "creative_commons" if "creative commons" in lic else (lic or None),
            "height": info.get("height"), "description": (info.get("description") or "")[:3000],
            "definition": "hd" if (info.get("height") or 0) >= 720 else ("sd" if info.get("height") else None),
            "via": "yt-dlp"}


def check(c, sources, niche=None):
    rules = sources.get("rights", {})
    reasons, flags = [], []
    tier, why = classify(c, sources)
    if tier == "X":
        reasons.append(why)
    if c.get("made_for_kids"):
        reasons.append("made for kids")
    if c.get("definition") == "sd":
        reasons.append("not HD (below 720p)")
    if c.get("height") and c["height"] < rules.get("min_height", 720):
        reasons.append(f"low resolution ({c['height']}p)")
    mind = (niche or {}).get("min_duration_s", 0)
    if c.get("duration") and c["duration"] < mind:
        reasons.append(f"too short ({c['duration']}s)")
    text = _cf((c.get("title") or "") + " \n " + (c.get("description") or "")[:1500])
    for t in rules.get("minor_terms", []):
        if _has(t, text):
            reasons.append(f"possible minor on screen ('{t}')")
            break
    for t in rules.get("reupload_terms", []):
        if _has(t, text):
            reasons.append(f"looks like a re-upload / third-party footage ('{t}')")
            break
    if re.search(r"\b(news|tv|samachar|khabar)\b", _cf(c.get("channel"))) and c.get("tier") != "A" and tier != "A":
        # News channels mostly carry agency/TV/third-party footage and press-conference clips of other people.
        # Rejected by default; a news channel we trust goes into tiers.A with a permissions file.
        reasons.append("news channel (third-party footage risk; whitelist in tier A to allow)")
    if c.get("licensed_content"):
        flags.append("licensedContent=true (a Content ID partner claimed it) - confirm the uploader owns it")
    if c.get("via") != "frames":
        flags.append("frames not checked yet: burned-in subtitles, tiny faces, children in shot")
    return {"ok": not reasons, "tier": tier, "tier_reason": why, "reasons": reasons, "flags": flags}
