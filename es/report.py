"""Weekly performance + policy report from public data (no OAuth needed). Retention needs the Analytics API."""
import datetime as dt, json, os, subprocess
from .common import ROOT, read_json, write_json
from .policy import classify
from .common import load_yaml


def channel_shorts(handle, runner=subprocess.run):
    from .ytdlp import cmd as _yt
    r = runner(_yt("--flat-playlist", "-J", f"https://www.youtube.com/{handle}/shorts"),
               capture_output=True, text=True, timeout=180)
    if r.returncode != 0 or not r.stdout.strip():
        return None
    d = json.loads(r.stdout)
    return [{"id": e["id"], "title": e.get("title"), "views": e.get("view_count") or 0} for e in d.get("entries") or []]


def policy_audit():
    sources = load_yaml("sources.yaml")
    issues = []
    for f in sorted((ROOT / "review" / "approved").glob("*.json")):
        rec = read_json(f)
        tier, why = classify(rec, sources)
        if tier == "X":
            issues.append({"id": f.stem, "issue": why})
        if rec.get("voice", {}).get("type") in ("ai_stock", "ai_clone_other") and not rec.get("metadata", {}).get("ai_disclosure"):
            issues.append({"id": f.stem, "issue": "synthetic voice without AI disclosure"})
    return issues


def run(handle=None, runner=subprocess.run, today=None):
    handle = handle or os.environ.get("CHANNEL_HANDLE") or (load_yaml("niche.yaml").get("channel_handle"))
    today = today or dt.date.today()
    year, week, _ = today.isocalendar()
    shorts = channel_shorts(handle, runner) if handle else None
    rep = {"generated": today.isoformat(), "channel": handle,
           "shorts": len(shorts) if shorts is not None else None,
           "total_views": sum(s["views"] for s in shorts) if shorts else None,
           "top": sorted(shorts, key=lambda s: -s["views"])[:5] if shorts else [],
           "queue": {k: len(list((ROOT / "review" / k).glob("*.json"))) for k in ("pending", "approved", "rejected")},
           "policy_issues": policy_audit(),
           "retention": "needs YouTube Analytics API (YT_OAUTH secret); not configured"}
    prev = read_json(ROOT / "reports" / "latest.json")
    if prev and prev.get("total_views") is not None and rep["total_views"] is not None:
        rep["views_delta_week"] = rep["total_views"] - prev["total_views"]
    write_json(ROOT / "reports" / f"weekly-{year}-W{week:02d}.json", rep)
    write_json(ROOT / "reports" / "latest.json", rep)
    print(json.dumps({k: rep[k] for k in ("channel", "shorts", "total_views", "queue")}))
    return rep
