"""Felt Stories editorial style rotation (YPP safety: no two consecutive videos look or sound the same).

Six cohesive visual themes for Shorts. Each theme changes the (empty) top band palette, the caption plate
styling, a subtle vignette / framing accent and the insert motion, while keeping the approved look: saturated
warm grade, bold white centred captions at y=980 with a dark outline on a soft dark plate, and the top 300 px
band free of any text (YouTube Shorts CC sits there).

Theme + CC0 piano track are chosen so a new Short never repeats the theme or the track of the previous Short.
The choice is remembered per project in data/style_rotation.json (runtime state, gitignored), so re-rendering
the same project keeps its look. FELT_STYLE_STATE can point the state file elsewhere (tests, previews).
"""
import hashlib, json, os, pathlib
from .common import ROOT

STATE = ROOT / "data" / "style_rotation.json"

THEMES = [
    # band: gradient colours of the empty top 300 px. plate: caption plate RGBA. plate_shape: rounded | rect | pill.
    # accent: thin rule under the caption plate / hairline under the top band (None = none). vignette: edge darkening.
    # panel_inset: px the speaker panel is narrowed on each side (subtle framing). zoom: insert slow-zoom amount.
    # motion: in | out | pan (insert motion).
    {"id": "rose_editorial", "band": ((255, 79, 154), (122, 47, 247)), "plate": (0, 0, 0, 120), "plate_shape": "rounded",
     "accent": None, "vignette": 0.16, "panel_inset": 0, "zoom": 0.08, "motion": "in", "title_stroke": (60, 0, 90)},
    {"id": "amber_dusk", "band": ((242, 153, 54), (176, 62, 48)), "plate": (38, 18, 6, 140), "plate_shape": "rect",
     "accent": (255, 190, 92, 210), "vignette": 0.24, "panel_inset": 0, "zoom": 0.06, "motion": "out", "title_stroke": (80, 35, 0)},
    {"id": "teal_night", "band": ((22, 138, 146), (18, 52, 96)), "plate": (4, 22, 28, 135), "plate_shape": "pill",
     "accent": None, "vignette": 0.20, "panel_inset": 18, "zoom": 0.07, "motion": "pan", "title_stroke": (0, 45, 55)},
    {"id": "indigo_ink", "band": ((63, 72, 204), (24, 24, 70)), "plate": (10, 10, 34, 130), "plate_shape": "rounded",
     "accent": (170, 176, 255, 200), "vignette": 0.22, "panel_inset": 0, "zoom": 0.09, "motion": "in", "title_stroke": (20, 20, 80)},
    {"id": "maroon_paper", "band": ((142, 32, 58), (62, 16, 34)), "plate": (30, 6, 12, 140), "plate_shape": "rect",
     "accent": (236, 214, 170, 210), "vignette": 0.26, "panel_inset": 12, "zoom": 0.06, "motion": "out", "title_stroke": (60, 8, 20)},
    {"id": "forest_ember", "band": ((46, 112, 78), (150, 84, 36)), "plate": (6, 24, 14, 135), "plate_shape": "pill",
     "accent": (240, 170, 90, 200), "vignette": 0.18, "panel_inset": 0, "zoom": 0.08, "motion": "pan", "title_stroke": (10, 45, 25)},
]
THEME_IDS = [t["id"] for t in THEMES]


def theme_by_id(tid):
    for t in THEMES:
        if t["id"] == tid:
            return t
    return THEMES[0]


def state_path():
    return pathlib.Path(os.environ.get("FELT_STYLE_STATE") or STATE)


def load_state():
    try:
        return json.loads(state_path().read_text(encoding="utf-8"))
    except Exception:
        return {"history": []}


def save_state(st):
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    st["history"] = st.get("history", [])[-60:]
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(p)


def _hash(key):
    return int(hashlib.sha1(str(key).encode()).hexdigest(), 16)


def _pick_other(options, key, previous):
    """Deterministic choice from options, never equal to `previous` when an alternative exists."""
    opts = [o for o in options if o != previous] or list(options)
    return opts[_hash(key) % len(opts)] if opts else None


def previous_entry(st, project_key, kind="short"):
    for e in reversed(st.get("history", [])):
        if e.get("project") != project_key and e.get("kind", "short") == kind:
            return e
    return None


def choose(project_key, tracks, forced_theme=None, forced_track=None, kind="short", persist=True):
    """Return {"theme": id, "track": name or None} for this project.

    Same project -> same choice (stored). New project -> theme != previous Short's theme and track != previous
    Short's track. persist=False (previews) reads state but never writes it."""
    st = load_state()
    for e in st.get("history", []):
        if e.get("project") == project_key and e.get("kind", "short") == kind and not (forced_theme or forced_track):
            return {"theme": e.get("theme"), "track": e.get("track")}
    prev = previous_entry(st, project_key, kind) or {}
    theme = forced_theme if forced_theme in THEME_IDS else _pick_other(THEME_IDS, project_key + "|theme", prev.get("theme"))
    names = [pathlib.Path(t).name for t in tracks]
    if forced_track and any(forced_track in (n, pathlib.Path(n).stem) for n in names):
        track = next(n for n in names if forced_track in (n, pathlib.Path(n).stem))
    else:
        track = _pick_other(names, project_key + "|track", prev.get("track"))
    if persist:
        hist = [e for e in st.get("history", []) if not (e.get("project") == project_key and e.get("kind", "short") == kind)]
        hist.append({"project": project_key, "kind": kind, "theme": theme, "track": track})
        st["history"] = hist
        save_state(st)
    return {"theme": theme, "track": track}


def record(project_key, kind="short", **fields):
    """Attach metadata/commentary choices to this project's history entry (anti-repetition checks)."""
    st = load_state()
    for e in reversed(st.get("history", [])):
        if e.get("project") == project_key and e.get("kind", "short") == kind:
            e.update(fields)
            break
    else:
        st.setdefault("history", []).append({"project": project_key, "kind": kind, **fields})
    save_state(st)


def previous_field(project_key, field, kind="short"):
    e = previous_entry(load_state(), project_key, kind) or {}
    return e.get(field)
