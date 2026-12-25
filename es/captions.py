"""Existing YouTube captions as a cheap transcript (before CPU Whisper).

Manual subtitles in an Indian language are preferred, then YouTube auto captions ("<lang>-orig"). English
captions are used only to detect an English source (which is never re-dubbed). The caption download is a
subtitle file request, not a media download. Returns the same shape as es.transcribe.transcribe:
{"language", "native", "en", "source": "youtube_captions"} or None (no usable captions -> caller runs Whisper).

YPP-safety / 429 fix (25 Dec 2026): only ONE subtitle track is requested per video (the single best track:
original language first, then English). The old second request for YouTube's English translation track fired
back-to-back subtitle downloads and often hit HTTP 429, which tripped the global cooldown in
data/yt_cooldown.json. The English text of the chosen window now comes from the local Whisper translation of
the window audio (es/draft.run_one), and a subtitle-endpoint HTTP 429 no longer starts the global cooldown
(a real bot check on any request still does).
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


def best_track(info, hint=None):
    """The ONE subtitle track to download: (lang_code_for_sub_langs, kind) or (None, None).

    Order: the hinted language (e.g. a known source language), the detected original language, the best
    Indian-language track (pick_tracks), then English. Manual subtitles beat auto captions for the same language."""
    subs = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}
    lang = (info.get("language") or "").split("-")[0].lower()
    cands = []
    for l in (hint, lang):
        l = (l or "").split("-")[0].lower()
        if l and l not in cands:
            cands.append(l)
    pl, pk, _ = pick_tracks(info)
    if pl and pl not in cands:
        cands.append(pl)
    if "en" not in cands:
        cands.append("en")
    for l in cands:
        if l in subs:
            return l, "manual"
        if f"{l}-orig" in auto:
            return f"{l}-orig", "auto"
        if l == "en" and "en" in auto and not lang:
            return "en", "auto"
    if pl:
        return (pl if pk == "manual" else f"{pl}-orig"), pk
    return None, None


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
    track, kind = best_track(info, c.get("language") or c.get("source_language"))
    if not track:
        return None
    lang = track.split("-")[0].lower()
    with tempfile.TemporaryDirectory() as d:
        args = ["--skip-download", "--sub-format", "json3", "--sub-langs", track, "-o", str(pathlib.Path(d) / "s"), url]
        args = (["--write-subs"] if kind == "manual" else ["--write-auto-subs"]) + args
        if runner is None:
            r2 = ytdlp.run(args, timeout=300, secondary_subtitle=True)
        else:
            r2 = runner(args, timeout=300)
        files = list(pathlib.Path(d).glob("*.json3"))
        if not files:
            print("captions: none downloaded", c.get("id"), (r2.stderr or "")[-200:])
            return None
        native = _json3_segments(files[0])
    # Exactly one subtitle download. English text: the track itself when it is English, otherwise left empty so
    # es/draft.run_one translates only the chosen window locally with Whisper (no second subtitle request).
    en = native if lang == "en" else []
    if len(native) < 8:
        return None
    return {"language": lang, "native": native, "en": en, "source": "youtube_captions", "caption_kind": kind,
            "subtitle_track": track, "translated_window": "captions" if en else None}
