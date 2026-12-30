"""Multi-language captions (SRT) and localized metadata (titles/descriptions) for Felt Stories.

Provides viewers with selectable subtitle/caption tracks and localized YouTube titles & descriptions
across Indian and global languages, generated offline with NLLB-200 (CTranslate2 int8) — no paid API
keys and no external rate limits.

Notes on YouTube Data API v3:
- Captions: uploaded via POST /upload/youtube/v3/captions?uploadType=multipart&part=snippet (400 quota
  units each; requires OAuth scope https://www.googleapis.com/auth/youtube.force-ssl or youtubepartner).
  Tracks are capped (default MAX_CAPTION_TRACKS=15 => 6,000 units/day) to stay safely under the 10,000
  daily quota alongside discovery, video upload, localizations, and thumbnails.
- Localizations: uploaded via PUT /youtube/v3/videos?part=snippet,localizations (50 quota units; works
  with standard youtube / youtube.upload scopes). Every localized description preserves the CC BY
  attribution, original video URL, licence link, and AI-dub / synthetic-media disclosure.
- Multi-language AUDIO tracks: YouTube Data API v3 does NOT currently provide an endpoint to upload
  dubbed multi-language audio tracks (that feature is YouTube Studio-only and eligibility-gated).
"""
import json, os, re, urllib.error, urllib.parse, urllib.request, uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODEL_DIR = ROOT / "models" / "nllb-200-distilled-600M-ct2-int8"
HF_MODEL_REPO = "JustFrederik/nllb-200-distilled-600M-ct2-int8"
MAX_CAPTION_TRACKS = 15  # 15 * 400 = 6,000 quota units/day (safely under 10,000/day cap)

# Supported languages: code -> (NLLB code, display name, required Unicode script range or None for Latin)
LANGUAGES = {
    "en": ("eng_Latn", "English", None),
    # 9 priority Indian languages
    "hi": ("hin_Deva", "Hindi", (0x0900, 0x097F)),
    "ta": ("tam_Taml", "Tamil", (0x0B80, 0x0BFF)),
    "te": ("tel_Telu", "Telugu", (0x0C00, 0x0C7F)),
    "kn": ("kan_Knda", "Kannada", (0x0C80, 0x0CFF)),
    "ml": ("mal_Mlym", "Malayalam", (0x0D00, 0x0D7F)),
    "mr": ("mar_Deva", "Marathi", (0x0900, 0x097F)),
    "bn": ("ben_Beng", "Bengali", (0x0980, 0x09FF)),
    "gu": ("guj_Gujr", "Gujarati", (0x0A80, 0x0AFF)),
    "pa": ("pan_Guru", "Punjabi", (0x0A00, 0x0A7F)),
    # 5 global languages
    "es": ("spa_Latn", "Spanish", None),
    "pt": ("por_Latn", "Portuguese", None),
    "id": ("ind_Latn", "Indonesian", None),
    "ar": ("arb_Arab", "Arabic", (0x0600, 0x06FF)),
    "fr": ("fra_Latn", "French", None),
    # Extra Indian/regional source languages if encountered as source_language
    "ur": ("urd_Arab", "Urdu", (0x0600, 0x06FF)),
    "or": ("ory_Orya", "Odia", (0x0B00, 0x0B7F)),
    "as": ("asm_Beng", "Assamese", (0x0980, 0x09FF)),
    "ne": ("npi_Deva", "Nepali", (0x0900, 0x097F)),
}

PRIORITY_TARGETS = [
    "hi", "ta", "te", "kn", "ml", "mr", "bn", "gu", "pa",
    "es", "pt", "id", "ar", "fr",
]

_TAG_LEAK_RE = re.compile(r"\b[a-z]{3}_[A-Z][a-z]{3}\b")
_REPEAT_WORD_RE = re.compile(r"(\S+)(?:\s+\1){4,}", re.UNICODE | re.IGNORECASE)
_URL_RE = re.compile(r"https?://\S+")


def target_languages(source_language=None, include_english=True, max_tracks=MAX_CAPTION_TRACKS):
    """Return ordered list of language codes, prioritizing English, source language, Indian, then global."""
    out = []
    if include_english:
        out.append("en")
    src = (source_language or "").strip().lower().split("-")[0]
    if src and src in LANGUAGES and src not in out:
        out.append(src)
    for code in PRIORITY_TARGETS:
        if code not in out:
            out.append(code)
    return out[:max_tracks] if max_tracks else out


def format_srt_time(seconds):
    ms = max(0, int(round(float(seconds) * 1000)))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_srt(cues):
    """Build valid SRT text from [(start_s, end_s, text), ...]."""
    blocks = []
    prev_end = 0.0
    for idx, (t0, t1, text) in enumerate(cues, 1):
        txt = " ".join((text or "").split()).strip()
        if not txt:
            continue
        start = max(prev_end, float(t0))
        end = max(start + 0.1, float(t1))
        prev_end = start
        blocks.append(f"{idx}\n{format_srt_time(start)} --> {format_srt_time(end)}\n{txt}\n")
    return "\n".join(blocks)


SENTENCE_END = re.compile(r"[.?!\u0964\u0965][\"')\]]*$")


def group_sentence_cues(cues, max_dur=7.0, max_chars=90, max_gap=1.2):
    """Merge on-screen caption chunks (2-4 words each) into sentence-level subtitle cues.

    Word chunks translate badly on their own ("This is our" / "wish,"), so subtitle tracks use whole sentences:
    chunks are joined until the text ends a sentence, the next chunk starts after a pause, or the cue would
    exceed max_dur / max_chars. Timing spans from the first chunk start to the last chunk end."""
    out = []
    cur = None
    for t0, t1, txt in cues:
        if cur is not None:
            gap = t0 - cur[1]
            if (not SENTENCE_END.search(cur[2]) and gap <= max_gap and (t1 - cur[0]) <= max_dur
                    and len(cur[2]) + 1 + len(txt) <= max_chars):
                cur = (cur[0], t1, (cur[2] + " " + txt).strip())
                continue
            out.append(cur)
        cur = (t0, t1, txt)
    if cur is not None:
        out.append(cur)
    return out


def extract_cues(project_dir):
    """Extract timed English caption cues [(t0, t1, text), ...] from a rendered project.
    Prefers out/overlays.json (exact final timeline including intro/closing commentary); falls back to tts/timeline.json."""
    P = Path(project_dir)
    ov_path = P / "out" / "overlays.json"
    if ov_path.exists():
        ov = json.loads(ov_path.read_text())
        caps = ov.get("captions") or []
        cues = []
        for c in caps:
            if isinstance(c, (list, tuple)) and len(c) >= 3:
                txt = " ".join(str(c[2]).split()).strip()
                if txt and float(c[1]) > float(c[0]):
                    cues.append((float(c[0]), float(c[1]), txt))
        if cues:
            return group_sentence_cues(cues)
    tl_path = P / "tts" / "timeline.json"
    if tl_path.exists():
        tl = json.loads(tl_path.read_text())
        cues = []
        for o in tl:
            txt = " ".join(str(o.get("text", "")).split()).strip()
            t0, t1 = float(o.get("t0", 0)), float(o.get("t1", 0))
            if txt and t1 > t0:
                cues.append((t0, t1, txt))
        if cues:
            return cues
    return []


def script_ratio(text, script_range):
    """Fraction of alphabetic characters in text belonging to script_range (lo, hi)."""
    if not script_range:
        return 1.0
    lo, hi = script_range
    alpha = [ch for ch in text if ch.isalpha()]
    if not alpha:
        return 0.0
    in_script = sum(1 for ch in alpha if lo <= ord(ch) <= hi)
    return in_script / len(alpha)


def check_translation_line(en_text, tr_text, lang):
    """Sanity-check one translated line. Returns (ok: bool, reason: str)."""
    tr = " ".join((tr_text or "").split()).strip()
    en = " ".join((en_text or "").split()).strip()
    if not tr:
        return False, "empty translation"
    if "\ufffd" in tr or "<unk>" in tr or _TAG_LEAK_RE.search(tr):
        return False, "garbled token or tag leak"
    if _REPEAT_WORD_RE.search(tr):
        return False, "repeated-word loop"
    if lang == "en":
        return True, ""
    info = LANGUAGES.get(lang)
    if not info:
        return False, f"unsupported language {lang}"
    _, _, script_range = info
    # Non-Latin scripts must actually be written in their target script (excluding URLs/ASCII tags)
    clean_tr = _URL_RE.sub("", tr)
    clean_tr = re.sub(r"#[A-Za-z0-9_]+", "", clean_tr).strip()
    if script_range:
        if tr.casefold() == en.casefold():
            return False, "untranslated (identical to English)"
        ratio = script_ratio(clean_tr, script_range)
        if ratio < 0.55:
            return False, f"wrong script ratio {ratio:.2f} for {lang}"
    # Length sanity (allow short phrases to expand/contract a bit)
    if len(en) >= 15:
        r = len(tr) / max(1, len(en))
        if r < 0.25 or r > 4.5:
            return False, f"length ratio {r:.2f} out of range"
    return True, ""


def check_translated_cues(en_cues, tr_texts, lang):
    """Validate an entire subtitle track. Returns (ok: bool, reason: str)."""
    if len(tr_texts) != len(en_cues) or not en_cues:
        return False, "cue count mismatch"
    for idx, ((t0, t1, en_t), tr_t) in enumerate(zip(en_cues, tr_texts)):
        if t1 <= t0:
            return False, f"bad cue timing at {idx}"
        ok, why = check_translation_line(en_t, tr_t, lang)
        if not ok:
            return False, f"cue {idx}: {why}"
    return True, ""


class NLLBTranslator:
    """Offline NLLB-200 CTranslate2 int8 translator (CPU, fast, zero API keys)."""

    def __init__(self, model_dir=None, device="cpu", inter_threads=2, intra_threads=4):
        self.model_dir = Path(model_dir or os.environ.get("FELT_NLLB_MODEL_DIR") or DEFAULT_MODEL_DIR)
        self.device = device
        self.inter_threads = inter_threads
        self.intra_threads = intra_threads
        self._tok = None
        self._tr = None

    def _ensure_loaded(self):
        if self._tr is not None:
            return
        if not (self.model_dir / "model.bin").exists():
            from huggingface_hub import snapshot_download
            snapshot_download(
                repo_id=HF_MODEL_REPO,
                local_dir=str(self.model_dir),
                allow_patterns=[
                    "model.bin", "config.json", "shared_vocabulary.txt",
                    "tokenizer.json", "tokenizer_config.json", "special_tokens_map.json",
                ],
            )
        import ctranslate2
        from tokenizers import Tokenizer
        self._tok = Tokenizer.from_file(str(self.model_dir / "tokenizer.json"))
        # int8 / int8_float32 decoding is non-deterministic and often garbled on this CPU (AMX/AVX-512 VNNI
        # int8 kernels, observed 30 Dec 2026); float32 is stable and fast enough for a few dozen short lines.
        self._tr = ctranslate2.Translator(
            str(self.model_dir),
            compute_type=os.environ.get("FELT_NLLB_COMPUTE", "float32"),
            device=self.device,
            inter_threads=self.inter_threads,
            intra_threads=self.intra_threads,
        )

    def translate_batch(self, texts, target_lang, source_lang="en"):
        if target_lang == source_lang:
            return list(texts)
        info = LANGUAGES.get(target_lang)
        src_info = LANGUAGES.get(source_lang, ("eng_Latn", "English", None))
        if not info:
            raise ValueError(f"Unsupported target language: {target_lang}")
        self._ensure_loaded()
        src_nllb = src_info[0]
        tgt_nllb = info[0]
        src_batches = []
        non_empty_idx = []
        for i, txt in enumerate(texts):
            t = " ".join((txt or "").split()).strip()
            if not t:
                continue
            enc = self._tok.encode(t, add_special_tokens=False)
            src_batches.append([src_nllb] + enc.tokens + ["</s>"])
            non_empty_idx.append(i)
        out = [""] * len(texts)
        if not src_batches:
            return out
        results = self._tr.translate_batch(
            src_batches,
            target_prefix=[[tgt_nllb]] * len(src_batches),
            max_decoding_length=256,
            beam_size=2,
            no_repeat_ngram_size=3,
        )
        for idx, res in zip(non_empty_idx, results):
            toks = res.hypotheses[0] if res.hypotheses else []
            if toks and toks[0] == tgt_nllb:
                toks = toks[1:]
            ids = [self._tok.token_to_id(tok) for tok in toks]
            ids = [i for i in ids if i is not None]
            out[idx] = self._tok.decode(ids, skip_special_tokens=True).strip()
        return out


_DEFAULT_TRANSLATOR = None


def _get_translator():
    global _DEFAULT_TRANSLATOR
    if _DEFAULT_TRANSLATOR is None:
        _DEFAULT_TRANSLATOR = NLLBTranslator()
    return _DEFAULT_TRANSLATOR


def normalize_description(desc):
    """Turn literal backslash-n sequences (a description_variant bug until 30 Dec 2026) into real line breaks."""
    return (desc or "").replace("\\n", "\n")


def attribution_block(en_desc):
    """English CC BY attribution + AI disclosure lines, kept verbatim in every localized description so the
    credit, licence link and disclosure are never lost or garbled by machine translation."""
    keep = []
    for line in normalize_description(en_desc).splitlines():
        t = line.strip()
        if (t.startswith("Original video:") or t.startswith("Original clip:") or _URL_RE.fullmatch(t)
                or t.startswith("Licence:") or t.startswith("License:")
                or t.startswith("The English voice is AI-generated")):
            keep.append(t)
    return keep


def translate_description(desc, lang, translate_fn):
    """Translate a description paragraph-by-paragraph while preserving URLs, CC BY licence link, and hashtags."""
    if lang == "en":
        return desc[:4900]
    lines = normalize_description(desc).splitlines()
    to_translate = []
    slots = []
    for line in lines:
        s = line.strip()
        if not s:
            slots.append(("raw", ""))
        elif re.fullmatch(r"https?://\S+", s) or re.fullmatch(r"(?:#\S+\s*)+", s):
            slots.append(("raw", s))
        else:
            # Extract inline URLs so the translator cannot mangle them
            urls = _URL_RE.findall(s)
            clean = _URL_RE.sub("", s).replace("()", "").strip()
            clean = re.sub(r"\s{2,}", " ", clean)
            slots.append(("tr", len(to_translate), urls))
            to_translate.append(clean)
    translated = translate_fn(to_translate, lang) if to_translate else []
    out_lines = []
    for item in slots:
        if item[0] == "raw":
            out_lines.append(item[1])
        else:
            _, idx, urls = item
            tr_line = translated[idx].strip() if idx < len(translated) else ""
            if urls:
                tr_line = f"{tr_line} ({' '.join(urls)})" if tr_line else " ".join(urls)
            out_lines.append(tr_line)
    block = attribution_block(desc)
    if block:
        out_lines += ["", "---"] + block
    result = "\n".join(out_lines).strip()
    return result[:4900]


def split_shorts_tag(title):
    t = (title or "").strip()
    m = re.search(r"\s*#shorts\s*$", t, re.I)
    if m:
        return t[:m.start()].strip(), True
    return t, False


_TITLE_JUNK_RE = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\u266a-\u266f\u2605\u2606*_|~^<>{}\[\]\\]")


def clean_title(t):
    """Drop bidi control marks and stray symbols (e.g. a music note) that NLLB sometimes emits."""
    t = _TITLE_JUNK_RE.sub(" ", t or "")
    t = re.sub(r"\s{2,}", " ", t).strip(" -:.")
    return t.strip()


def check_localized_metadata(en_title, en_desc, loc_title, loc_desc, lang):
    """Verify localized title and description meet length, script, CC BY attribution, and AI-disclosure rules."""
    ok_t, why_t = check_translation_line(en_title, loc_title, lang)
    if not ok_t:
        return False, f"title: {why_t}"
    if len(loc_title) > 100:
        return False, "title exceeds 100 chars"
    if not loc_desc or len(loc_desc) > 4900:
        return False, "description empty or too long"
    # Every localized description must retain original URL(s) and CC BY licence URL present in the English description
    for url in _URL_RE.findall(en_desc or ""):
        if url not in loc_desc:
            return False, f"missing required URL {url}"
    # Script check on the non-URL / non-hashtag body of the description
    body = _URL_RE.sub("", loc_desc.split("\n---\n", 1)[0])   # translated part only; verbatim English credit block follows
    body = re.sub(r"#[A-Za-z0-9_]+", "", body).strip()
    info = LANGUAGES.get(lang)
    if info and info[2]:
        ratio = script_ratio(body, info[2])
        if ratio < 0.45:
            return False, f"description script ratio {ratio:.2f} too low for {lang}"
    return True, ""


def generate_for_project(project_dir, title, description, out_dir, *,
                         source_language=None, languages=None, translate_fn=None,
                         max_tracks=MAX_CAPTION_TRACKS):
    """Generate validated SRT caption files and localized titles/descriptions for a staged video.

    Returns {
      "captions": {lang: {"file": str, "name": str, "cues": int}},
      "localizations": {lang: {"title": str, "description": str}},
      "dropped": {lang: reason},
      "languages_ready": [lang, ...],
      "multi_audio_supported_by_api": False,
    }
    """
    cues = extract_cues(project_dir)
    if not cues:
        return {"captions": {}, "localizations": {}, "dropped": {"all": "no English cues found"},
                "languages_ready": [], "multi_audio_supported_by_api": False}

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tr_fn = translate_fn or (lambda texts, lang: _get_translator().translate_batch(texts, lang, "en"))
    langs = languages or target_languages(source_language=source_language, include_english=True, max_tracks=max_tracks)
    en_texts = [c[2] for c in cues]

    captions = {}
    localizations = {}
    dropped = {}

    for lang in langs:
        if lang not in LANGUAGES:
            dropped[lang] = "unsupported language"
            continue
        _, display_name, _ = LANGUAGES[lang]
        try:
            if lang == "en":
                tr_cues = list(en_texts)
            else:
                tr_cues = tr_fn(en_texts, lang)
        except Exception as e:
            dropped[lang] = f"translate_error: {type(e).__name__}: {e}"[:160]
            continue

        ok_c, why_c = check_translated_cues(cues, tr_cues, lang)
        if not ok_c:
            dropped[lang] = f"captions: {why_c}"
            continue

        srt_text = build_srt([(t0, t1, txt) for (t0, t1, _), txt in zip(cues, tr_cues)])
        srt_path = out_dir / f"{lang}.srt"
        srt_path.write_text(srt_text, encoding="utf-8")
        captions[lang] = {"file": str(srt_path), "name": display_name, "cues": len(tr_cues)}

        # Localized title & description (skip "en" in localizations map since snippet.defaultLanguage="en")
        if lang != "en":
            try:
                base_title, shorts_tag = split_shorts_tag(title)
                loc_title = clean_title((tr_fn([base_title], lang)[0] or "").strip())
                if shorts_tag:
                    loc_title = f"{loc_title} #Shorts"
                if len(loc_title) > 100:
                    loc_title = loc_title[:97].rsplit(" ", 1)[0].rstrip(" ,;:-") + "..."
                loc_desc = translate_description(description, lang, tr_fn)
                ok_m, why_m = check_localized_metadata(title, description, loc_title, loc_desc, lang)
                if ok_m:
                    localizations[lang] = {"title": loc_title[:100], "description": loc_desc[:4900]}
                else:
                    dropped[f"{lang}_meta"] = why_m
            except Exception as e:
                dropped[f"{lang}_meta"] = f"meta_error: {type(e).__name__}: {e}"[:160]

    for old in out_dir.glob("*.srt"):
        if old.stem not in captions:
            old.unlink()   # never leave a stale/failed track that could be uploaded by mistake
    result = {
        "captions": captions,
        "localizations": localizations,
        "dropped": dropped,
        "languages_ready": list(captions.keys()),
        "multi_audio_supported_by_api": False,
    }
    (out_dir / "localization_summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


def set_localizations(video_id, meta, localizations, token, opener=None):
    """Apply localized titles & descriptions via YouTube Data API videos.update (part=snippet,localizations).
    Non-fatal: returns {ok, count, error}."""
    if not localizations:
        return {"ok": True, "count": 0}
    body = {
        "id": video_id,
        "snippet": {
            "title": meta["title"][:100],
            "description": meta["description"][:4900],
            "tags": meta.get("tags", []),
            "categoryId": str(meta.get("categoryId", "22")),
            "defaultLanguage": "en",
            "defaultAudioLanguage": "en",
        },
        "localizations": localizations,
    }
    req = urllib.request.Request(
        "https://www.googleapis.com/youtube/v3/videos?part=snippet,localizations",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        method="PUT",
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json; charset=UTF-8",
        },
    )
    fn = opener or urllib.request.urlopen
    try:
        with fn(req, timeout=60) as r:
            r.read()
        return {"ok": True, "count": len(localizations), "languages": sorted(localizations.keys())}
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="ignore")[:250]
        except Exception:
            pass
        return {"ok": False, "status": e.code, "error": detail}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:200]}


def upload_caption_track(video_id, lang, name, srt_path, token, is_draft=False, opener=None):
    """Upload one timed SRT track via YouTube Data API captions.insert (multipart/related).
    Non-fatal: returns {ok, language, id?, status?, error?}."""
    srt_bytes = Path(srt_path).read_bytes()
    meta_json = json.dumps({
        "snippet": {
            "videoId": video_id,
            "language": lang,
            "name": (name or lang)[:150],
            "isDraft": bool(is_draft),
        }
    }, ensure_ascii=False).encode("utf-8")
    boundary = "feltstories_" + uuid.uuid4().hex
    payload = (
        f"--{boundary}\r\n"
        f"Content-Type: application/json; charset=UTF-8\r\n\r\n"
    ).encode("utf-8") + meta_json + (
        f"\r\n--{boundary}\r\n"
        f"Content-Type: application/octet-stream\r\n\r\n"
    ).encode("utf-8") + srt_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

    req = urllib.request.Request(
        "https://www.googleapis.com/upload/youtube/v3/captions?uploadType=multipart&part=snippet",
        data=payload,
        method="POST",
        headers={
            "Authorization": "Bearer " + token,
            "Content-Type": f"multipart/related; boundary={boundary}",
            "Content-Length": str(len(payload)),
        },
    )
    fn = opener or urllib.request.urlopen
    try:
        with fn(req, timeout=90) as r:
            res = json.loads(r.read().decode("utf-8"))
        return {"ok": True, "language": lang, "id": res.get("id")}
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", errors="ignore")[:250]
        except Exception:
            pass
        return {"ok": False, "language": lang, "status": e.code, "error": detail}
    except Exception as e:
        return {"ok": False, "language": lang, "error": f"{type(e).__name__}: {e}"[:200]}


def upload_multilingual(video_id, meta, token, *, max_caption_tracks=MAX_CAPTION_TRACKS, opener=None):
    """Apply localized metadata and upload timed caption tracks after video upload. Strictly non-fatal."""
    summary = {"localizations": {"ok": True, "count": 0}, "captions_uploaded": [], "captions_failed": []}
    locs = meta.get("localizations") or {}
    if locs:
        summary["localizations"] = set_localizations(video_id, meta, locs, token, opener=opener)

    caps = meta.get("captions") or {}
    ordered = target_languages(
        source_language=meta.get("source_language"),
        include_english=True,
        max_tracks=max_caption_tracks,
    )
    # Include any extra generated tracks up to max_caption_tracks
    langs = [l for l in ordered if l in caps]
    for l in caps:
        if l not in langs and len(langs) < max_caption_tracks:
            langs.append(l)

    for lang in langs:
        info = caps[lang]
        srt_path = Path(info["file"])
        if not srt_path.exists():
            summary["captions_failed"].append({"language": lang, "error": "missing srt file"})
            continue
        r = upload_caption_track(video_id, lang, info.get("name", lang), srt_path, token, is_draft=False, opener=opener)
        if r.get("ok"):
            summary["captions_uploaded"].append(lang)
        else:
            summary["captions_failed"].append(r)
            # If OAuth token lacks youtube.force-ssl scope (403 insufficientPermissions), stop retrying further tracks
            if r.get("status") == 403 and "insufficient" in (r.get("error") or "").casefold():
                summary["scope_note"] = "Re-login with youtube.force-ssl scope needed for captions.insert"
                break
    return summary
