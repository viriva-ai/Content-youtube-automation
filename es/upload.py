"""YouTube upload. OFF BY DEFAULT and PRIVATE ONLY.

All three locks must be open before a single byte is sent:
  1. config/schedule.yaml -> upload.enabled: true          (committed change, visible in git history)
  2. environment UPLOAD_ENABLED=true                        (GitHub repo variable, Settings > Variables)
  3. secrets YT_CLIENT_ID, YT_CLIENT_SECRET, YT_REFRESH_TOKEN (OAuth, scope youtube.upload)
privacyStatus is forced to "private" whatever the metadata says; making a video public stays a manual
step in YouTube Studio after a human watches it there.
"""
import json, os, pathlib, urllib.parse, urllib.request
from .common import load_yaml

SECRETS = ("YT_CLIENT_ID", "YT_CLIENT_SECRET", "YT_REFRESH_TOKEN")


def status(cfg=None, env=None):
    cfg = cfg or load_yaml("schedule.yaml")["upload"]
    env = os.environ if env is None else env
    why = []
    if cfg.get("enabled") is not True:
        why.append("config/schedule.yaml upload.enabled is not true")
    if env.get("UPLOAD_ENABLED") != "true":
        why.append("UPLOAD_ENABLED repo variable is not 'true'")
    miss = [s for s in SECRETS if not env.get(s)]
    if miss:
        why.append("missing secrets: " + ", ".join(miss))
    if cfg.get("privacy", "private") != "private":
        why.append("privacy must be 'private' (public posting is manual)")
    return not why, why


def _token():
    body = urllib.parse.urlencode({"client_id": os.environ["YT_CLIENT_ID"], "client_secret": os.environ["YT_CLIENT_SECRET"],
                                   "refresh_token": os.environ["YT_REFRESH_TOKEN"], "grant_type": "refresh_token"}).encode()
    with urllib.request.urlopen("https://oauth2.googleapis.com/token", data=body, timeout=60) as r:
        return json.loads(r.read())["access_token"]


def body_for(meta):
    return {"snippet": {"title": meta["title"][:100], "description": meta["description"][:4900],
                        "tags": meta.get("tags", []), "categoryId": meta.get("categoryId", "22"),
                        "defaultLanguage": "en", "defaultAudioLanguage": "en"},
            "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": True, "license": "youtube"}}


def upload(video, meta, dry_run=True):
    ok, why = status()
    body = body_for(meta)
    if dry_run or not ok:
        print("[dry-run] would upload", video, "as PRIVATE:", body["snippet"]["title"], "| blocked by:", "; ".join(why) or "dry-run flag")
        return None
    assert body["status"]["privacyStatus"] == "private"
    data = pathlib.Path(video).read_bytes()
    tok = _token()
    init = urllib.request.Request(
        "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
        data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json; charset=UTF-8",
                 "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(len(data))})
    with urllib.request.urlopen(init, timeout=60) as r:
        loc = r.headers["Location"]
    put = urllib.request.Request(loc, data=data, method="PUT", headers={"Authorization": "Bearer " + tok, "Content-Type": "video/mp4"})
    with urllib.request.urlopen(put, timeout=900) as r:
        res = json.loads(r.read())
    print("uploaded PRIVATE", res.get("id"))
    return res.get("id")
