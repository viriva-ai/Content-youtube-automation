"""Titles, description (with CC BY attribution), tags, hashtags and the AI-disclosure flag."""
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
    hook = " ".join(cfg.get("title", []))
    return {"title": ranked[0]["title"] if ranked else hook, "title_options": ranked[:5], "tags": tg,
            "hashtags": hs, "description": description(item, hook, hs, True), "categoryId": "22",
            "containsSyntheticMedia": True, "selfDeclaredMadeForKids": False, "privacyStatus": "private"}
