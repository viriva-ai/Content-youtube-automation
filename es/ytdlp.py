"""One place for every yt-dlp call (Felt Stories).

- JavaScript runtime: yt-dlp only enables deno by default. The box has node, so every call passes
  --js-runtimes node explicitly (yt-dlp.conf is only read from the current directory / home, so it is not
  relied on).
- Challenge solver (EJS): the pip install of yt-dlp does not ship the yt-dlp-ejs solver scripts. When the
  yt-dlp-ejs package is missing, allow the official solver download (--remote-components ejs:github).
- Bot checks / HTTP 429: detected here and recorded in data/yt_cooldown.json with exponential backoff
  (30 min, 60, 120, ... max 6 h). While the cooldown is active, callers skip new YouTube requests instead of
  hammering YouTube and burning candidates. No cookies or browser sessions are ever used.
"""
import importlib.util, json, os, shutil, subprocess, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COOLDOWN = ROOT / "data" / "yt_cooldown.json"
BASE_COOLDOWN_S = 30 * 60
MAX_COOLDOWN_S = 6 * 3600

BOT_MARKERS = ("sign in to confirm", "not a bot", "http error 429", "too many requests", "confirm you're not a bot",
               "confirm you\u2019re not a bot")


def js_args():
    args = []
    if shutil.which("node") or Path("/usr/local/bin/node").exists():
        args += ["--js-runtimes", "node:/usr/local/bin/node" if Path("/usr/local/bin/node").exists() else "node"]
    elif shutil.which("bun"):
        args += ["--js-runtimes", "bun"]
    if importlib.util.find_spec("yt_dlp_ejs") is None:
        args += ["--remote-components", "ejs:github"]
    return args


def cmd(*args):
    return ["yt-dlp", *js_args(), *map(str, args)]


def is_bot_block(text):
    t = (text or "").casefold()
    return any(m in t for m in BOT_MARKERS)


def _read():
    try:
        return json.loads(COOLDOWN.read_text())
    except Exception:
        return {}


def cooldown_left(now=None):
    """Seconds left of the YouTube bot-check cooldown (0 if none)."""
    now = time.time() if now is None else now
    return max(0.0, float(_read().get("until", 0)) - now)


RATE_MARKERS = ("http error 429", "too many requests")


def is_rate_limited(text):
    t = (text or "").casefold()
    return any(m in t for m in RATE_MARKERS)


def note_result(stderr_or_text, ok, secondary_subtitle=False):
    """Record a bot-check (extend cooldown) or a success (reset backoff). Returns True if it was a bot block.

    secondary_subtitle=True: the request was a subtitle-track download made after the video's main metadata
    request succeeded. A bare HTTP 429 there is subtitle-endpoint throttling, not a video bot block, so it does
    NOT start the global cooldown. A real bot-check message ("Sign in to confirm you're not a bot") still does.
    A secondary success never clears an existing cooldown."""
    st = _read()
    if ok:
        if st and not secondary_subtitle:
            COOLDOWN.unlink(missing_ok=True)
        return False
    if secondary_subtitle and is_rate_limited(stderr_or_text):
        rest = (stderr_or_text or "").casefold()
        for m in RATE_MARKERS:
            rest = rest.replace(m, "")
        if not is_bot_block(rest):   # plain subtitle 429, no bot-check message
            return False
    if not is_bot_block(stderr_or_text):
        return False
    n = int(st.get("strikes", 0)) + 1
    wait = min(MAX_COOLDOWN_S, BASE_COOLDOWN_S * 2 ** (n - 1))
    COOLDOWN.parent.mkdir(parents=True, exist_ok=True)
    COOLDOWN.write_text(json.dumps({"strikes": n, "until": time.time() + wait, "wait_s": wait,
                                    "last": time.strftime("%Y-%m-%dT%H:%M:%S%z")}, indent=1))
    return True


def run(args, timeout=600, secondary_subtitle=False, **kw):
    """subprocess.run wrapper: adds JS runtime args, records bot checks. During cooldown returns a failed
    CompletedProcess without contacting YouTube. secondary_subtitle=True marks a subtitle download (see note_result)."""
    left = cooldown_left()
    if left > 0 and not os.environ.get("FELT_YT_IGNORE_COOLDOWN"):
        return subprocess.CompletedProcess(cmd(*args), 9, "", f"youtube cooldown active ({int(left)} s left after a bot check / 429)")
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    r = subprocess.run(cmd(*args), timeout=timeout, **kw)
    note_result((r.stderr or "") + (r.stdout if isinstance(r.stdout, str) else ""), r.returncode == 0,
                secondary_subtitle=secondary_subtitle)
    return r
