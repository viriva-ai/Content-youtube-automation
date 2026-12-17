"""Transcribe + translate with faster-whisper (CPU, free on runners). Degrades if audio is unreachable."""
import pathlib, subprocess, tempfile


def fetch_audio(url, outdir):
    out = pathlib.Path(outdir) / "a.%(ext)s"
    r = subprocess.run(["yt-dlp", "-f", "bestaudio", "-x", "--audio-format", "mp3", "-o", str(out), url],
                       capture_output=True, text=True, timeout=600)
    files = list(pathlib.Path(outdir).glob("a.*"))
    if r.returncode != 0:
        print("yt-dlp audio failed:", url, (r.stderr or "").strip()[-300:])
    return files[0] if r.returncode == 0 and files else None


def load_audio(path, sr=16000):
    """Decode with the ffmpeg CLI to 16 kHz mono float32. Avoids faster-whisper's PyAV decoder, which breaks
    when pip pulls a newer 'av' than faster-whisper supports (seen on runners: av 19 vs faster-whisper 1.2.1)."""
    import numpy as np
    r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(sr),
                        "-f", "f32le", "-"], capture_output=True, check=True)
    return np.frombuffer(r.stdout, np.float32).copy()


def _segs(it, total, label):
    out, nxt = [], 120.0
    for s in it:
        out.append({"start": s.start, "end": s.end, "text": s.text.strip()})
        if s.end >= nxt:  # progress, so a slow run is distinguishable from a hung one in the Actions log
            print(f"  {label}: {s.end:.0f}/{total:.0f} s", flush=True); nxt += 120
    return out


def _model_size():
    """config/pipeline.yaml production.whisper_model (default medium: 'small' hallucinated on Hindi/Hinglish in tests)."""
    try:
        from .common import load_yaml
        return (load_yaml("pipeline.yaml").get("production") or {}).get("whisper_model", "medium")
    except Exception:
        return "medium"


def transcribe(audio_path, model_size=None, pick=None):
    """Native-language pass over the whole file. The English translation pass runs only over the window that
    pick(native) chooses (+/- 2 s); without pick it translates everything (2x the CPU time)."""
    import os
    from faster_whisper import WhisperModel
    model_size = model_size or _model_size()
    print(f"loading whisper {model_size} (first run downloads it from Hugging Face)", flush=True)
    m = WhisperModel(model_size, device="cpu", compute_type="int8")
    audio = load_audio(audio_path); total = len(audio) / 16000
    print(f"audio {total:.0f} s, model {model_size}, threads {os.cpu_count()}", flush=True)
    segs, info = m.transcribe(audio, vad_filter=True, condition_on_previous_text=False)
    native = _segs(segs, total, f"transcribe ({info.language})")
    en = native
    if info.language != "en":
        a, b, off = 0, len(audio), 0.0
        w = pick(native) if pick else None
        if w:
            off = max(0.0, w[0] - 2.0); a = int(off * 16000); b = min(len(audio), int((w[1] + 2.0) * 16000))
        tsegs, _ = m.transcribe(audio[a:b], task="translate", language=info.language, vad_filter=True, condition_on_previous_text=False, temperature=0.0)
        en = [{**s, "start": s["start"] + off, "end": s["end"] + off} for s in _segs(tsegs, (b - a) / 16000, "translate")]
    return {"language": info.language, "native": native, "en": en}


def for_candidate(c, model_size=None, pick=None):
    from .common import ROOT
    local = ROOT / "sources" / f"{c['id']}.mp4"
    if local.exists():  # handed-off source (see es/handoff.py); no YouTube download needed
        return transcribe(local, model_size, pick)
    with tempfile.TemporaryDirectory() as d:
        audio = fetch_audio(c["url"], d)
        if not audio:
            return None  # typical on GitHub runners: YouTube blocks per-video downloads
        return transcribe(audio, model_size, pick)
