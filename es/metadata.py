"""Titles, description (with CC BY attribution), tags, hashtags and the AI-disclosure flag.

YPP safety (25 Dec 2026): upload titles and descriptions rotate across several natural editorial structures
(vary_title / description_variant) instead of one boilerplate template, never repeating the immediately
previous Short's structure. CC BY attribution and the synthetic-media disclosure are ALWAYS kept."""
from .common import llm, parse_json_block, render_prompt
from . import keywords

TAGS = ["#Shorts", "#TrueStory", "#Family", "#Inspiration"]
CC_BY = "https://creativecommons.org/licenses/by/3.0/"


def rule_titles(speaker, cats):
    s = speaker or "This person"
    t = []
    if "loss" in cats:
        t.append(f"{s} lost everything, then this happened")
    if "struggle" in cats and "turn" in cats:
        t.append(f"From nothing to this: {s}'s story")
    if "family" in cats:
        t.append(f"What {s}'s family gave up for this")
    t.append(f"The moment {s} still remembers")
    return [x[:55] for x in t]


def description(item, hook, hashtags, synthetic=True):
    lines = [hook, "",
             f"Original video: \"{item.get('title')}\" by {item.get('channel')}",
             f"{item.get('url')}",
             f"Licence: {item.get('tier_reason', 'Creative Commons BY')} ({CC_BY}). Changes: cut, English AI voice dub, "
             f"captions, AI illustrations and music added by us.",
             ""]
    if synthetic:
        lines.append("The English voice is AI-generated from a translation of the original speaker, and the "
                     "short illustrated inserts are AI-generated.")
    lines += ["", " ".join(hashtags)]
    return "\n".join(lines).strip()


def build(item):
    """Backward-compatible entry point for review items (no dub yet)."""
    w = item.get("window", {})
    speaker = item.get("speaker") or item.get("channel")
    got = parse_json_block(llm(render_prompt("titles.md", summary=w.get("text_en", "")[:800], speaker=speaker)))
    titles = [x[:55] for x in (got or {}).get("titles", [])] or rule_titles(speaker, w.get("cats", []))
    synthetic = item.get("voice", {}).get("type") in ("ai_stock", "ai_clone_other")
    desc = description(item, (item.get("script") or {}).get("setup", ""), TAGS, synthetic)
    desc = desc.replace("Original video:", "Original clip:")
    return {"titles": titles, "description": desc, "hashtags": TAGS,
            "ai_disclosure": bool(synthetic),
            "ai_disclosure_note": "Set containsSyntheticMedia / tick 'Altered or synthetic content'" if synthetic else
            "Own voice or own-voice clone: disclosure not required"}


def for_project(cfg, timeline, item, cats, lw=None):
    """Final upload metadata for a rendered project (English AI dub => synthetic disclosure on)."""
    text = " ".join(o["text"] for o in timeline)
    slots = cfg.get("title_slots") or {}
    ranked = keywords.titles(cats, slots, band=cfg.get("title"), lw=lw)
    tg, hs = keywords.tags(cats, text, lw=lw, band=cfg.get("title"))
    # 30 Dec 2026: "true story / success story / dream come true / real life story" tags only when the content-fit
    # check confirms the window is a specific person's real-life story (es/fit.py).
    from . import fit
    fit_lines = cfg.get("lines") or []
    fit_item = dict(item or {})
    fit_item.setdefault("title", (cfg.get("source_meta") or {}).get("title"))
    fit_item["channel"] = fit_item.get("channel") or (cfg.get("source_meta") or {}).get("channel")
    fit_ok = fit.check(fit_item, fit_lines)[0] if fit_lines else False
    tg = fit.filter_tags(tg, fit_ok)
    hs = fit.filter_tags(hs, fit_ok) or ["#Shorts"]
    tg = fit.filter_positive_tags(tg, fit_item, fit_lines)
    hs = fit.filter_positive_tags(hs, fit_item, fit_lines) or ["#Shorts"]
    hook = " ".join(cfg.get("title", [])).strip() or (ranked[0]["title"] if ranked else "")
    from . import style
    key = str((cfg.get("source_meta") or {}).get("id") or item.get("id") or hook)
    prev = style.previous_field(key, "metadata") or {}
    title, t_idx = vary_title(hook, key, prev.get("title_style"), suffix="")
    original = bool(cfg.get("original_voice"))
    inserts = bool(cfg.get("inserts"))
    # Original voice: no AI dub. Synthetic disclosure stays on when AI image inserts are used.
    synthetic = inserts if original else True
    desc, d_idx = description_variant(item, hook, hs, cfg.get("commentary"), key, prev.get("description_style"), synthetic,
                                      original_voice=original)
    meta = {"title": title, "title_options": ranked[:5], "tags": tg,
            "hashtags": hs, "description": desc, "categoryId": "22",
            "containsSyntheticMedia": bool(synthetic), "selfDeclaredMadeForKids": False, "privacyStatus": "private",
            "original_voice": original,
            "title_style": t_idx, "description_style": d_idx, "project_key": key}
    if cfg.get("commentary"):
        meta["commentary"] = cfg["commentary"]
    return meta


# ---- editorial variety (YPP safety) ------------------------------------------------------------
TITLE_STRUCTURES = [
    "{hook}",
    "{hook} | A Felt Story",
    "True story: {hook_lc}",
    "{hook} - a true story",
    "The story: {hook_lc}",
    "{hook} | Real life story",
]
DESC_STRUCTURES = ["story_first", "credit_first", "felt_note", "question_lead"]
ATTRIB_MARK = "creativecommons.org/licenses/by/"
DISCLOSURE = ("The English voice is AI-generated from a translation of the original speaker, and the "
              "short illustrated inserts are AI-generated.")
DISCLOSURE_INSERTS = "The short illustrated inserts are AI-generated. The speaker's original voice is kept."


def _hook_lc(hook):
    return hook if len(hook) > 1 and hook[1].isupper() else hook[:1].lower() + hook[1:]


def vary_title(hook, project_key="", previous_style=None, suffix=" #Shorts", limit=100):
    """(title, structure_index): rotate title structures; never the previous Short's structure."""
    from . import style
    hook = (hook or "").strip().rstrip(".")
    n = len(TITLE_STRUCTURES)
    start = style._hash(str(project_key) + "|title") % n
    idx = start
    for k in range(n):
        j = (start + k) % n
        if j != previous_style:
            idx = j
            break
    t = TITLE_STRUCTURES[idx].format(hook=hook, hook_lc=_hook_lc(hook))
    room = limit - len(suffix)
    if len(t) > room:
        t, idx = hook[:room].rstrip(), 0
    return t + suffix, idx


def description_variant(item, hook, hashtags, commentary=None, project_key="", previous_style=None, synthetic=True, original_voice=False):
    """(description, structure_index). Every variant keeps the CC BY attribution block and the disclosure."""
    from . import style
    n = len(DESC_STRUCTURES)
    start = style._hash(str(project_key) + "|desc") % n
    idx = start
    for k in range(n):
        j = (start + k) % n
        if j != previous_style:
            idx = j
            break
    kind = DESC_STRUCTURES[idx]
    hook = (hook or "").strip()
    com = commentary or {}
    credit = [f'Original video: "{item.get("title")}" by {item.get("channel")}',
              f"{item.get('url')}",
              f"Licence: {item.get('tier_reason', 'Creative Commons BY')} ({CC_BY}). Changes: cut, "
              + ("original voice kept, English subtitles, " if original_voice else "English AI voice dub, captions, ")
              + "AI illustrations and music added by us."]
    note = ("Felt Stories shares real, openly licensed stories in the speaker's own voice, with English subtitles and a short reflection of our own."
            if original_voice else
            "Felt Stories retells real, openly licensed stories with an English narration and a short reflection of our own.")
    if kind == "story_first":
        lines = [hook, ""] + credit
    elif kind == "credit_first":
        lines = credit + ["", hook]
    elif kind == "felt_note":
        lines = [hook, "", note, ""] + credit
    else:
        lines = [f"What would you have done? {hook}".strip(), ""] + credit
    if com.get("closing"):
        lines += ["", "Our closing thought: " + com["closing"]]
    lines.append("")
    if synthetic:
        lines.append(DISCLOSURE_INSERTS if original_voice else DISCLOSURE)
    lines += ["", " ".join(hashtags)]
    desc = "\n".join(lines).strip()
    assert ATTRIB_MARK in desc and (not synthetic or (DISCLOSURE_INSERTS if original_voice else DISCLOSURE) in desc)
    return desc, idx


def repeats_previous(meta, previous):
    """Anti-repetition check: True when title, title structure or description structure equals the previous video's."""
    if not previous:
        return False
    same_title = (meta.get("title") or "").strip().casefold() == (previous.get("title") or "").strip().casefold()
    return bool(same_title or (meta.get("title_style") is not None and meta.get("title_style") == previous.get("title_style"))
                or (meta.get("description_style") is not None and meta.get("description_style") == previous.get("description_style")))
