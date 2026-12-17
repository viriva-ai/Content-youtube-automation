"""Voice the APPROVED narration with ElevenLabs (optional). Refuses anything that fails the gate."""
import json, os, urllib.request
from .common import ROOT, read_json
from . import gate


def narration_text(script):
    return " ".join([script.get("hook", ""), script.get("setup", ""), *script.get("bridges", []), script.get("takeaway", "")]).strip()


def run(item_id, dry_run=False):
    ok, why = gate.check(item_id)
    if not ok:
        raise SystemExit(f"GATE BLOCKED {item_id}: {why}")
    rec = read_json(ROOT / "review" / "approved" / f"{item_id}.json")
    text = narration_text(rec["script"])
    key, voice = os.environ.get("ELEVENLABS_API_KEY"), os.environ.get("ELEVENLABS_VOICE_ID")
    if dry_run or not key or not voice:
        print(f"[dry-run] would voice {item_id}: {len(text.split())} words")
        return None
    req = urllib.request.Request(f"https://api.elevenlabs.io/v1/text-to-speech/{voice}",
                                 data=json.dumps({"text": text, "model_id": "eleven_multilingual_v2"}).encode(),
                                 headers={"xi-api-key": key, "Content-Type": "application/json", "Accept": "audio/mpeg"})
    out = ROOT / "out_audio" / f"{item_id}.mp3"
    out.parent.mkdir(exist_ok=True)
    with urllib.request.urlopen(req, timeout=120) as r:
        out.write_bytes(r.read())
    print("voiced", out)
    return out
