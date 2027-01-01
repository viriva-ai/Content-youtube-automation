import argparse, datetime as dt, json, pathlib, sys
from .common import ROOT, load_yaml, read_json, write_json

p = argparse.ArgumentParser(prog="python -m es")
sub = p.add_subparsers(dest="cmd", required=True)
dv = sub.add_parser("discover"); dv.add_argument("--flat", action="store_true", help="GitHub Actions: yt-dlp CC search + title screen only (no key, no downloads)")
d = sub.add_parser("draft"); d.add_argument("--date", default=dt.date.today().isoformat()); d.add_argument("--transcribe", action="store_true"); d.add_argument("--limit", type=int, default=5); d.add_argument("--id", help="re-draft one pending item from its handed-off source")
rt = sub.add_parser("rights", help="rights screen for a yt-dlp info.json"); rt.add_argument("info_json", nargs="+")
fr = sub.add_parser("frames", help="tiny-face / burned-subtitle check"); fr.add_argument("video"); fr.add_argument("--start", type=float); fr.add_argument("--end", type=float); fr.add_argument("--crop", help="cx,cy,cw")
pr = sub.add_parser("prepare", help="fill crop boxes in a project from its source video"); pr.add_argument("project")
t = sub.add_parser("tts"); t.add_argument("project")
pi = sub.add_parser("plan-inserts"); pi.add_argument("project"); pi.add_argument("--n", type=int, default=5)
ci = sub.add_parser("check-inserts"); ci.add_argument("project")
im = sub.add_parser("images", help="prompts | generate | review"); im.add_argument("action", choices=["prompts", "generate", "review"]); im.add_argument("project")
rn = sub.add_parser("render"); rn.add_argument("project"); rn.add_argument("--preview", action="store_true", help="allow unreviewed images (private preview only)"); rn.add_argument("--auto-checked", action="store_true", help="daily engine: images must pass automatic checks (not human approval)")
rl_ = sub.add_parser("render-long", help="16:9 long video (automatic image checks)"); rl_.add_argument("project")
pk = sub.add_parser("package", help="build upload metadata (title/tags/description)"); pk.add_argument("project"); pk.add_argument("--item")
g = sub.add_parser("gate"); g.add_argument("item_id")
sc = sub.add_parser("schedule"); sc.add_argument("--live", action="store_true", help="really upload (still needs all three locks)"); sc.add_argument("--video-dir"); sc.add_argument("--next", action="store_true", help="print the next ready item as JSON")
an = sub.add_parser("analytics"); an.add_argument("--handle"); an.add_argument("--benchmark")
r = sub.add_parser("report"); r.add_argument("--handle")
ho = sub.add_parser("handoff", help="box side: verify licence, download source, park it in a private draft release"); ho.add_argument("item_id"); ho.add_argument("--no-images", action="store_true"); ho.add_argument("--skip-download", action="store_true")
from .cliargs import safe_args
a = p.parse_args(safe_args(sys.argv[1:]))

if a.cmd == "discover":
    from . import discover; discover.flat_run() if a.flat else discover.run()
elif a.cmd == "draft":
    from . import draft
    if a.id:
        draft.run_one(a.id)
    else:
        draft.run(a.date, a.transcribe, a.limit)
elif a.cmd == "rights":
    from . import rights
    S, N = load_yaml("sources.yaml"), load_yaml("niche.yaml")
    for f in a.info_json:
        c = rights.from_ytdlp(json.loads(pathlib.Path(f).read_text()))
        res = rights.check(c, S, N)
        print(("PASS " if res["ok"] else "REJECT ") + f"{c['id']} | {c['channel']} | {c['height']}p | {c['license']} | " + "; ".join(res["reasons"] or res["flags"]))
elif a.cmd == "frames":
    from . import frames
    print(json.dumps(frames.analyze(a.video, a.start, a.end, crop=[int(v) for v in a.crop.split(",")] if a.crop else None, rules=load_yaml("sources.yaml").get("rights", {})), indent=1))
elif a.cmd == "prepare":
    from . import frames
    P = pathlib.Path(a.project); cfg = read_json(P / "config.json")
    src = (P / cfg["src"]).resolve()
    rules = load_yaml("sources.yaml").get("rights", {})
    bad = []
    layout = "long" if cfg.get("format") == "long" else "short"
    for sg in cfg["segs"]:
        if layout == "long":
            sg[2:5] = [0, 0, 0]
            rep = frames.analyze(src, sg[0], sg[1], n=20, rules=rules, crop=None, layout="long")
        elif cfg.get("layout") == frames.WIDE_LAYOUT and sg[2] is not None:
            rep = frames.analyze_wide(src, sg[0], sg[1], rules=rules)
        elif sg[2] is None:
            sg[2:5], rep = frames.reframe(src, sg[0], sg[1], rules=rules)
            cfg["crop_auto"] = True
        else:
            rep = frames.analyze(src, sg[0], sg[1], rules=rules, crop=sg[2:5])
        if layout == "short" and not rep.get("ok", True) and frames.burned_text_only(rep):
            # 31 Dec 2026: burned-in text handling — (a) crop it out if head/face stay clear, else (b) cover <=22% band
            tb_res = frames.resolve_text_band(src, sg[0], sg[1], crop=sg[2:5] if cfg.get("layout") != frames.WIDE_LAYOUT else None,
                                              rules=rules, layout="long" if cfg.get("layout") == frames.WIDE_LAYOUT else "short")
            if tb_res["method"] == "crop_out":
                sg[2:5] = tb_res["crop"]
                cfg.pop("text_mask", None)
                rep = tb_res["report"]
                print("burned-in text resolved via crop_out:", sg[2:5])
            elif tb_res["method"] == "cover_band":
                cfg["text_mask"] = tb_res["text_mask"]
                rep = tb_res["report"]
                print("burned-in text resolved via cover_band:", cfg["text_mask"])
            else:
                rep = tb_res["report"]
        if layout == "short" and not rep.get("ok", True) and frames.wide_fallback_allowed(rep):
            # 31 Dec 2026: the speaker crop would cut a head / split two similar-size people -> show the full
            # source frame (scaled to 1080 wide) in the middle panel, and re-run the frame check on that layout.
            sg[2:5], rep_crop = sg[2:5], rep
            rep = frames.analyze_wide(src, sg[0], sg[1], rules=rules)
            rep["crop_layout_problems"] = rep_crop.get("reasons", [])
            if rep.get("ok"):
                cfg["layout"] = frames.WIDE_LAYOUT
                print("wide-frame fallback: speaker crop failed (" + "; ".join(rep_crop.get("reasons", []))
                      + "); full source frame passes the frame check")
            elif frames.burned_text_only(rep):
                tb_w = frames.resolve_text_band(src, sg[0], sg[1], crop=None, rules=rules, layout="long")
                if tb_w["method"] == "cover_band":
                    cfg["layout"] = frames.WIDE_LAYOUT
                    cfg["text_mask"] = tb_w["text_mask"]
                    rep = tb_w["report"]
                    print("wide-frame fallback + cover_band resolved burned-in text:", cfg["text_mask"])
                else:
                    print("wide-frame fallback rejected (uncoverable burned-in text): " + tb_w.get("reason", ""))
                    rep = rep_crop
                    if cfg.get("layout") == frames.WIDE_LAYOUT:
                        cfg.pop("layout", None)
            else:
                print("wide-frame fallback rejected: " + "; ".join(rep.get("reasons", [])))
                rep = rep_crop
                if cfg.get("layout") == frames.WIDE_LAYOUT:
                    cfg.pop("layout", None)
        rep.pop("_faces", None)
        print("frames", sg[:2], json.dumps(rep))
        if not rep.get("ok", True):
            bad.append(f"{sg[0]}-{sg[1]} s: " + "; ".join(rep.get("reasons", [])))
    cfg["frames_auto"] = {"ok": not bad, "problems": bad}
    write_json(P / "config.json", cfg); print("crop boxes:", [s[2:5] for s in cfg["segs"]])
    if bad:
        import os
        msg = "frame check failed (burned-in text / tiny faces / head cut off / no face in crop): " + " | ".join(bad)
        if os.environ.get("PREVIEW"):
            print("WARNING (preview render only):", msg)
        else:
            raise SystemExit(msg + ". Fix the crop in config.json or reject the source.")
elif a.cmd == "tts":
    from . import render; render.tts(a.project)
elif a.cmd in ("plan-inserts", "check-inserts"):
    from . import inserts, render
    P = pathlib.Path(a.project); cfg = read_json(P / "config.json")
    clip = sum(s[1] - s[0] for s in cfg["segs"])
    if a.cmd == "plan-inserts":
        tl = read_json(P / "tts" / "timeline.json")
        cfg["inserts"] = inserts.plan(tl, clip, [f"img{k + 1}.jpg" for k in range(a.n)])
        write_json(P / "config.json", cfg)
    errs = inserts.check(cfg["inserts"], clip)
    print("inserts", cfg["inserts"]); print("OK" if not errs else "FAIL: " + "; ".join(errs)); sys.exit(1 if errs else 0)
elif a.cmd == "images":
    from . import images
    P = pathlib.Path(a.project); cfg = read_json(P / "config.json"); tl = read_json(P / "tts" / "timeline.json")
    ps = images.prompts(cfg, tl)
    if a.action == "prompts":
        write_json(P / "images" / "prompts.json", ps); print(json.dumps(ps, indent=1, ensure_ascii=False))
    elif a.action == "generate":
        for x in ps:
            dest = P / "images" / x["image"]
            if dest.exists():
                continue
            if images.generate(x["prompt"] + " Avoid: " + x["negative"], dest) is None:
                print("IMAGE_API_KEY not set: generate", x["image"], "by hand from images/prompts.json"); break
            images.to_4x3(dest)
        images.review(P, tl)
    else:
        out = images.review(P, tl)
        for r_ in out["images"]:
            print(r_["image"], r_["auto"].upper(), r_.get("sharpness"), r_.get("faces"), "; ".join(r_.get("problems", []) + r_.get("notes", [])))
elif a.cmd == "render":
    from . import render; render.render(a.project, a.preview, a.auto_checked)
elif a.cmd == "render-long":
    from . import render_long; render_long.render_long(a.project)
elif a.cmd == "package":
    from . import metadata, keywords
    from .score import segment_scores
    P = pathlib.Path(a.project); cfg = read_json(P / "config.json"); tl = read_json(P / "tts" / "timeline.json")
    item = read_json(ROOT / "review" / "approved" / f"{a.item}.json") if a.item else cfg.get("source_meta", {})
    lex = load_yaml("niche.yaml")["lexicon"]
    cats = sorted({c for s in segment_scores([{"text": o["text"], "start": 0, "end": 0} for o in tl], lex) for c in s["cats"]})
    meta = metadata.for_project(cfg, tl, item, cats)
    meta["categories"] = cats
    write_json(P / "metadata.json", meta)
    if a.item:
        rec = read_json(ROOT / "review" / "approved" / f"{a.item}.json"); rec["upload_metadata"] = meta
        write_json(ROOT / "review" / "approved" / f"{a.item}.json", rec)
    print(json.dumps(meta, indent=1, ensure_ascii=False))
elif a.cmd == "gate":
    from . import gate
    ok, why = gate.check(a.item_id); print(("PASS " if ok else "BLOCKED ") + a.item_id + ": " + why); raise SystemExit(0 if ok else 1)
elif a.cmd == "schedule":
    from . import scheduler
    if a.next:
        print(json.dumps(scheduler.next_ready() or {}))
    else:
        scheduler.run(dry_run=not a.live, video_dir=a.video_dir)
elif a.cmd == "analytics":
    from . import analytics; analytics.run(a.handle, a.benchmark)
elif a.cmd == "report":
    from . import report; report.run(a.handle)
elif a.cmd == "handoff":
    from . import handoff; handoff.run(a.item_id, images=not a.no_images, skip_download=a.skip_download)
