"""Source whitelist / blocklist decisions. Pure functions, unit-tested."""
import pathlib
from .common import ROOT


def _norm(s):
    return (s or "").casefold().strip()


def classify(candidate, sources):
    """Return (tier, reason). tier in {'A','B','C','X'}; X means never use."""
    owner = _norm(candidate.get("channel"))
    title = _norm(candidate.get("title"))
    blocked = sources.get("blocked", {})
    for o in blocked.get("owners", []):
        if _norm(o) and _norm(o) in owner:
            return "X", f"blocked owner: {o}"
    for t in blocked.get("title_terms", []):
        if _norm(t) in title:
            return "X", f"blocked title term: {t}"
    cid = candidate.get("channel_id")
    tiers = sources.get("tiers", {})
    if cid and cid in (tiers.get("A", {}).get("channels") or []):
        if (ROOT / "permissions" / f"{cid}.md").exists():
            return "A", "written permission on file"
        return "X", "tier A listed but permissions file missing"
    if cid and cid in (tiers.get("C", {}).get("channels") or []):
        return "C", "public-domain list"
    if _norm(candidate.get("license")) in ("creative_commons", "creative commons attribution license (reuse allowed)", "cc-by"):
        return "B", "Creative Commons BY"
    return "X", "no licence/permission evidence"
