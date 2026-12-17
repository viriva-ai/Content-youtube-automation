"""Source whitelist / blocklist decisions. Pure functions, unit-tested."""
import pathlib
from .common import ROOT


def _norm(s):
    return (s or "").casefold().strip()


def _term(t, text):
    """Whole-word match for ASCII terms ('song' must not hit 'strong'), substring for other scripts."""
    import re
    t = _norm(t)
    if not t:
        return False
    if t.isascii():
        if re.search(r"(?<![\w#])" + re.escape(t) + r"(?!\w)", text) or (t.startswith("#") and t in text):
            return True
        return any(t in h for h in re.findall(r"#(\w+)", text)) if len(t) >= 5 and " " not in t else False
    return t in text


def classify(candidate, sources):
    """Return (tier, reason). tier in {'A','B','C','X'}; X means never use."""
    owner = _norm(candidate.get("channel"))
    title = _norm(candidate.get("title"))
    blocked = sources.get("blocked", {})
    for o in blocked.get("owners", []):
        if _norm(o) and _norm(o) in owner:
            return "X", f"blocked owner: {o}"
    for t in blocked.get("title_terms", []):
        if _term(t, title):
            return "X", f"blocked title term: {t}"
    for t in blocked.get("channel_terms", []):
        if _term(t, owner):
            return "X", f"blocked channel type: {t}"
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
