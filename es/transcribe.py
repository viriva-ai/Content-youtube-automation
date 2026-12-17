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


def transcribe(audio_path, model_size="small"):
    from faster_whisper import WhisperModel
    m = WhisperModel(model_size, device="cpu", compute_type="int8")
    audio = load_audio(audio_path)
    print(f"audio {len(audio) / 16000:.0f} s", flush=True)
    segs, info = m.transcribe(audio, vad_filter=True)
    native = [{"start": s.start, "end": s.end, "text": s.text.strip()} for s in segs]
    en = native
    if info.language != "en":
        tsegs, _ = m.transcribe(audio, task="translate", vad_filter=True)
        en = [{"start": s.start, "end": s.end, "text": s.text.strip()} for s in tsegs]
    return {"language": info.language, "native": native, "en": en}


def for_candidate(c, model_size="small"):
    from .common import ROOT
    local = ROOT / "sources" / f"{c['id']}.mp4"
    if local.exists():  # handed-off source (see es/handoff.py); no YouTube download needed
        return transcribe(local, model_size)
    with tempfile.TemporaryDirectory() as d:
        audio = fetch_audio(c["url"], d)
        if not audio:
            return None  # typical on GitHub runners: YouTube blocks per-video downloads
        return transcribe(audio, model_size)
