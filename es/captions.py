"""Existing YouTube captions as a cheap transcript (before CPU Whisper).

Manual subtitles in an Indian language are preferred, then YouTube auto captions ("<lang>-orig"). English
captions are used only to detect an English source (which is never re-dubbed). The caption download is a
subtitle file request, not a media download. Returns the same shape as es.transcribe.transcribe:
{"language", "native", "en", "source": "youtube_captions"} or None (no usable captions -> caller runs Whisper).
"""
import json, pathlib, tempfile

INDIC = ("hi", "ta", "te", "kn", "ml", "mr", "bn", "gu", "pa", "ur", "or", "as", "ne")


def _json3_segments(path):
    d = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    out = []
    for e in d.get("events") or []:
        segs = e.get("segs")
        if not segs:
            continue
        text = "".join(s.get("utf8", "") for s in segs).replace("\n", " ").strip()
        if not text:
            continue
        a = e.get("tStartMs", 0) / 1000.0
        b = a + e.get("dDurationMs", 0) / 1000.0
        out.append({"start": round(a, 2), "end": round(b, 2), "text": text})
    return out


def pick_tracks(info):
    """(native_lang, native_kind, english_available) from a yt-dlp info dict."""
    subs = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}
    lang = (info.get("language") or "").split("-")[0].lower()
    order = ([lang] if lang in INDIC else []) + [l for l in INDIC if l != lang]
    for l in order:
        if l in subs:
            return l, "manual", True
    for l in order:
        if f"{l}-orig" in auto:
            return l, "auto", True
    if lang and lang != "en":
        if lang in subs:
            return lang, "manual", True
        if f"{lang}-orig" in auto:
            return lang, "auto", True
    if lang == "en" or (not lang and ("en" in subs or "en-orig" in auto)):
        return "en", "manual" if "en" in subs else "auto", True
    return None, None, False


def for_candidate(c, runner=None):
    from . import ytdlp
    url = c["url"]
    r = (runner or ytdlp.run)(["-J", "--no-playlist", "--skip-download", url], timeout=300)
    if r.returncode != 0:
        return None
    try:
        info = json.loads(r.stdout)
    except Exception:
        return None
    lang, kind, _ = pick_tracks(info)
    if not lang:
        return None
    with tempfile.TemporaryDirectory() as d:
        track = lang if kind == "manual" else f"{lang}-orig"
        args = ["--skip-download", "--sub-format", "json3", "--sub-langs", track, "-o", str(pathlib.Path(d) / "s"), url]
        args = (["--write-subs"] if kind == "manual" else ["--write-auto-subs"]) + args
        r2 = (runner or ytdlp.run)(args, timeout=300)
        files = list(pathlib.Path(d).glob("*.json3"))
        if not files:
            print("captions: none downloaded", c.get("id"), (r2.stderr or "")[-200:])
            return None
        native = _json3_segments(files[0])
        en = native
        if lang != "en":
            en = []
            auto = info.get("automatic_captions") or {}
            if "en" in auto:   # YouTube's own English translation track of the native captions
                (runner or ytdlp.run)(["--skip-download", "--write-auto-subs", "--sub-format", "json3", "--sub-langs", "en",
                                      "-o", str(pathlib.Path(d) / "e"), url], timeout=300)
                ef = [f for f in pathlib.Path(d).glob("e*.json3")]
                if ef:
                    en = _json3_segments(ef[0])
    if len(native) < 8:
        return None
    return {"language": lang, "native": native, "en": en, "source": "youtube_captions", "caption_kind": kind,
            "translated_window": "captions" if en else None}
