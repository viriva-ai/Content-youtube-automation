"""Staggered upload slots (IST). Picks the oldest approved, gate-passing, rendered item for the slot."""
import datetime as dt, pathlib
from .common import IST, ROOT, load_yaml, read_json, write_json
from . import gate, upload


def current_slot(slots, now, window_min=75):
    for s in slots:
        h, m = map(int, s.split(":"))
        start = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if start <= now < start + dt.timedelta(minutes=window_min):
            return s
    return None


def due(root=ROOT):
    log = {u["item"] for u in (read_json(root / "data" / "uploads.json", {"uploads": []})["uploads"])}
    out = []
    for f in sorted((root / "review" / "approved").glob("*.json"), key=lambda p: p.stat().st_mtime):
        rec = read_json(f)
        if f.stem in log:
            continue
        ok, why = gate.check(f.stem, root)
        out.append((f.stem, rec, ok, why))
    return out


def run(dry_run=True, now=None, video_dir=None, root=ROOT):
    cfg = load_yaml("schedule.yaml", root)["upload"]
    now = (now or dt.datetime.now(IST)).astimezone(IST)
    slot = current_slot(cfg["slots_ist"], now, cfg.get("slot_window_min", 75))
    logd = read_json(root / "data" / "uploads.json", {"uploads": []})
    today = [u for u in logd["uploads"] if u["at"][:10] == now.date().isoformat()]
    print(f"now {now:%Y-%m-%d %H:%M} IST, slot {slot}, uploaded today {len(today)}/{cfg['max_per_day']}")
    if slot is None and not dry_run:
        print("not inside an upload slot"); return None
    if len(today) >= cfg["max_per_day"]:
        print("daily cap reached"); return None
    if today:
        last = dt.datetime.fromisoformat(max(u["at"] for u in today))
        if (now - last).total_seconds() < cfg.get("min_gap_minutes", 150) * 60:
            print("too soon after the previous upload"); return None
    items = due(root)
    for iid, rec, ok, why in items:
        print(("READY   " if ok else "BLOCKED ") + iid + ": " + why)
    ready = [(i, r) for i, r, ok, _ in items if ok]
    if not ready:
        print("nothing ready for this slot"); return None
    iid, rec = ready[0]
    vid = pathlib.Path(video_dir or (root / rec.get("project", f"projects/{iid}") / "out")) / "final.mp4"
    meta = rec.get("upload_metadata")
    if not meta or not vid.exists():
        print(f"{iid}: missing upload_metadata or rendered video at {vid}"); return None
    vid_id = upload.upload(vid, meta, dry_run=dry_run)
    if vid_id:
        logd["uploads"].append({"item": iid, "video_id": vid_id, "slot": slot, "at": now.isoformat(timespec="seconds"),
                                "title": meta["title"], "tags": meta.get("tags", []), "privacy": "private"})
        write_json(root / "data" / "uploads.json", logd)
    return vid_id


def next_ready(root=ROOT):
    """First approved item that passes the gate, with where its render artifact lives (for the workflow)."""
    for iid, rec, ok, _ in due(root):
        if ok and (rec.get("render", {}).get("release") or rec.get("render", {}).get("run_id")):
            return {"item": iid, "project": rec.get("project", f"projects/{iid}"), **rec["render"]}
    return None
