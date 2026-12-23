"""Source handoff: the box (or any machine where YouTube allows the download) fetches the CC BY source,
re-checks its licence from the full video page, and parks it in a DRAFT GitHub release.

Why a draft release: YouTube blocks per-video downloads from GitHub runners ("Sign in to confirm you're not
a bot"), and we do NOT work around that with cookies. The repo is public, so source video must never be
committed and must not go into a public artifact either. Draft releases and their assets are only visible
to accounts with write access to the repo (and to the workflow's GITHUB_TOKEN), so the runner can fetch the
file while the public cannot. Tag: handoff-<video id>. Assets: <video id>.mp4 (+ the project's AI insert
images, which are also kept out of git while the repo is public).
"""
import json, pathlib, subprocess, sys
from .common import ROOT, load_yaml, read_json
from . import rights, ytdlp

TAG = "handoff-{vid}"


def find_item(item_id, root=ROOT):
    for sub in ("approved", "pending"):
        p = root / "review" / sub / f"{item_id}.json"
        if p.exists():
            return p, read_json(p)
    raise SystemExit(f"{item_id}: not in review/approved or review/pending")


def verify_license(url, runner=subprocess.run):
    """Full yt-dlp info (description, licence, height) -> automated rights screen. Refuses a failing source."""
    r = runner(ytdlp.cmd("-J", "--no-playlist", url), capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        ytdlp.note_result(r.stderr, False)
        raise SystemExit("could not read the source page: " + (r.stderr or "")[-300:])
    info = json.loads(r.stdout)
    c = rights.from_ytdlp(info)
    res = rights.check(c, load_yaml("sources.yaml"), load_yaml("niche.yaml"))
    lic = (info.get("license") or "").casefold()
    if "creative commons" not in lic:
        res["ok"] = False; res["reasons"].append(f"licence on the video page is {info.get('license')!r}, not Creative Commons")
    return c, res


def run(item_id, images=True, skip_download=False, runner=subprocess.run, root=ROOT):
    path, rec = find_item(item_id, root)
    vid, url = rec["id"], rec["url"]
    c, res = verify_license(url, runner)
    print(("PASS " if res["ok"] else "REJECT ") + f"{vid} | {c['channel']} | {c.get('height')}p | {c.get('license')} | "
          + "; ".join(res["reasons"] or res["flags"]))
    if not res["ok"]:
        raise SystemExit("rights screen failed on the full video page: not handing off")
    src = root / "sources" / f"{vid}.mp4"
    if not src.exists() and not skip_download:
        src.parent.mkdir(exist_ok=True)
        runner(ytdlp.cmd("-f", "bv*[height<=1080]+ba/b[height<=1080]", "--merge-output-format", "mp4",
                "-o", str(src), url), check=True, timeout=1800)
    files = [src.resolve()]
    proj = rec.get("project")
    if images and proj:
        cfg = read_json(root / proj / "config.json", {}) or {}
        for n, *_ in cfg.get("inserts", []):
            f = root / proj / "images" / n
            if f.exists():
                files.append(f)
            else:
                print("note: insert image not made yet:", f)
    tag = TAG.format(vid=vid)
    have = runner(["gh", "release", "view", tag, "--json", "isDraft", "-q", ".isDraft"], capture_output=True, text=True)
    if have.returncode != 0:
        runner(["gh", "release", "create", tag, "--draft", "--title", f"source handoff {vid} (private draft, never publish)",
                "--notes", f"CC BY source {url} for item {item_id}. Draft = not public. Do not publish this release."],
               check=True)
    elif have.stdout.strip() != "true":
        raise SystemExit(f"{tag} exists and is NOT a draft (public). Refusing to upload source video to it.")
    runner(["gh", "release", "upload", tag, "--clobber", *map(str, files)], check=True)
    print(f"handed off {len(files)} file(s) to draft release {tag}:", ", ".join(f.name for f in files))
    return tag
