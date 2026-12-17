"""HUMAN QUALITY GATE. Nothing is voiced, packaged or uploaded unless this passes."""
from .common import ROOT, read_json
from . import inserts

REQUIRED = ("approved", "reviewer", "license_verified", "facts_checked", "ai_disclosure_decided")
# extra human checks that apply once a project (dub + images + render) exists
PROJECT_REQUIRED = ("no_minors_confirmed", "frames_checked", "watched_final_render")


def check(item_id, base=None):
    base = base or ROOT
    rec = read_json(base / "review" / "approved" / f"{item_id}.json")
    if rec is None:
        return False, "not in review/approved/"
    missing = [k for k in REQUIRED if not rec.get(k)]
    if missing:
        return False, "missing/false: " + ", ".join(missing)
    if rec.get("tier") not in ("A", "B", "C"):
        return False, f"source tier {rec.get('tier')!r} not whitelisted"
    if not (rec.get("script") or {}).get("hook"):
        return False, "no approved script"
    if rec.get("rights") and not rec["rights"].get("ok", True):
        return False, "automated rights screen failed: " + "; ".join(rec["rights"].get("reasons", []))
    proj = rec.get("project")
    if proj:
        missing = [k for k in PROJECT_REQUIRED if not rec.get(k)]
        if missing:
            return False, "missing/false: " + ", ".join(missing)
        rv = read_json(base / proj / "images" / "review.json")
        if not rv or not rv.get("all_human_ok"):
            return False, "images/review.json not human-approved"
        if any(r.get("auto") == "fail" for r in rv.get("images", [])) and not rec.get("image_override_note"):
            return False, "an image failed the automatic checks (replace it or write image_override_note)"
        cfg = read_json(base / proj / "config.json") or {}
        tl = read_json(base / proj / "tts" / "timeline.json")
        if cfg.get("segs"):
            clip = sum(s[1] - s[0] for s in cfg["segs"])
            errs = inserts.check(cfg.get("inserts", []), clip)
            if errs:
                return False, "insert rules: " + "; ".join(errs)
        if not tl:
            return False, "no dub timeline"
        if (rec.get("render") or {}).get("preview"):
            return False, "render was a preview (unreviewed images); re-render without preview after image approval"
    return True, "ok"
