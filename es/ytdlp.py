"""One place for every yt-dlp call (Felt Stories).

- JavaScript runtime: yt-dlp only enables deno by default. The box has node, so every call passes
  --js-runtimes node explicitly (yt-dlp.conf is only read from the current directory / home, so it is not
  relied on).
- Challenge solver (EJS): the pip install of yt-dlp does not ship the yt-dlp-ejs solver scripts. When the
  yt-dlp-ejs package is missing, allow the official solver download (--remote-components ejs:github).
- Bot checks / HTTP 429: detected here and recorded in data/yt_cooldown.json with exponential backoff
  (30 min, 60, 120, ... max 6 h). While the cooldown is active, callers skip new YouTube requests instead of
  hammering YouTube and burning candidates. No cookies or browser sessions are ever used.
- Bounded downloads & clean timeouts: every subprocess runs in its own process group so child ffmpeg
  processes are killed cleanly on timeout. A timeout returns returncode 124 and NEVER trips the bot-check
  cooldown, allowing callers to fall back or move on to the next candidate.
"""
import importlib.util, json, os, re, shutil, signal, subprocess, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COOLDOWN = ROOT / "data" / "yt_cooldown.json"
BASE_COOLDOWN_S = 30 * 60
MAX_COOLDOWN_S = 6 * 3600
TIMEOUT_RC = 124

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
    args = [str(a) for a in args]
    # A bare YouTube id can start with a hyphen; keep it after the end-of-options marker.
    if len(args) > 0 and "--" not in args:
        last = args[-1]
        if len(last) == 11 and re.fullmatch(r"-[A-Za-z0-9_-]{10}", last) and len(args) > 1:
            prev = args[-2]
            if not prev.startswith("-") or prev in ("--no-playlist", "--skip-download", "--force-keyframes-at-cuts") or prev in ("-J", "-x"):
                args[-1:] = ["--", last]
    return ["yt-dlp", *js_args(), *args]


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


def _run_bounded(argv, timeout=600, **kw):
    """Run argv in its own process group so timeouts kill child processes (like ffmpeg) cleanly.
    Returns CompletedProcess with returncode=TIMEOUT_RC (124) on timeout instead of raising."""
    popen_kw = {k: v for k, v in kw.items() if k not in ("capture_output", "check")}
    popen_kw.setdefault("stdout", subprocess.PIPE)
    popen_kw.setdefault("stderr", subprocess.PIPE)
    popen_kw.setdefault("text", True)
    popen_kw["start_new_session"] = True
    proc = subprocess.Popen(argv, **popen_kw)
    try:
        out, err = proc.communicate(timeout=timeout)
        return subprocess.CompletedProcess(argv, proc.returncode, out, err)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            out, err = proc.communicate(timeout=5)
        except Exception:
            out, err = "", ""
        msg = ((err or "") + f"\ncommand timed out after {timeout}s").strip()
        return subprocess.CompletedProcess(argv, TIMEOUT_RC, out or "", msg)


def run(args, timeout=600, secondary_subtitle=False, **kw):
    """subprocess wrapper: adds JS runtime args, kills process group on timeout, records bot checks.
    During cooldown returns a failed CompletedProcess without contacting YouTube.
    A timeout returns returncode=124 and does NOT trip the bot-check cooldown."""
    left = cooldown_left()
    if left > 0 and not os.environ.get("FELT_YT_IGNORE_COOLDOWN"):
        return subprocess.CompletedProcess(cmd(*args), 9, "", f"youtube cooldown active ({int(left)} s left after a bot check / 429)")
    r = _run_bounded(cmd(*args), timeout=timeout, **kw)
    if r.returncode != TIMEOUT_RC:
        note_result((r.stderr or "") + (r.stdout if isinstance(r.stdout, str) else ""), r.returncode == 0,
                    secondary_subtitle=secondary_subtitle)
    return r


def _cleanup_partials(path):
    p = Path(path)
    p.unlink(missing_ok=True)
    if p.parent.exists():
        prefix = p.name + "."
        for f in p.parent.iterdir():
            if f.name.startswith(prefix) and (f.suffix in (".part", ".ytdl") or ".part-" in f.name):
                f.unlink(missing_ok=True)


def download_section(url, t0, t1, dst, *, section_timeout=180, full_timeout=300, cut_timeout=180,
                     runner=None, ffmpeg_runner=None):
    """Fast, bounded window download (720-1080p) with fallback to full download + local ffmpeg cut.

    1. Tries yt-dlp --download-sections with a short bounded timeout (default 180 s).
    2. On failure or timeout (without tripping bot-check cooldown), falls back to downloading the full
       <=1080p file with a bounded timeout and cutting locally with ffmpeg.
    3. Cleans up partial files on any failure so the caller can immediately move to the next candidate.
    Returns (ok: bool, method: str, err: str).
    """
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    run_yt = runner or run
    run_ff = ffmpeg_runner or (lambda argv, timeout: _run_bounded(argv, timeout=timeout))

    r = run_yt([
        "-f", "bv*[height<=1080][height>=720][protocol^=https]+ba/b[height<=1080][height>=720]",
        "--download-sections", f"*{t0:.2f}-{t1:.2f}", "--force-keyframes-at-cuts",
        "--merge-output-format", "mp4", "-o", str(dst), url,
    ], timeout=section_timeout)
    if r.returncode == 0 and dst.exists() and dst.stat().st_size > 10_000:
        return True, "section", ""

    _cleanup_partials(dst)
    err1 = (r.stderr or "").strip()
    if (cooldown_left() > 0 and not os.environ.get("FELT_YT_IGNORE_COOLDOWN")) or is_bot_block(err1):
        return False, "cooldown", err1[-300:]

    # Fallback: bounded full <=1080p download + fast local ffmpeg cut.
    full = dst.with_name(f"{dst.stem}.full.mp4")
    if full.exists() and full.stat().st_size > 100_000:
        r2 = subprocess.CompletedProcess([], 0, "", "")
    else:
        _cleanup_partials(full)
        r2 = run_yt([
            "-f", "bv*[height<=1080][height>=720]+ba/b[height<=1080][height>=720]/b",
            "--merge-output-format", "mp4", "-o", str(full), url,
        ], timeout=full_timeout)
    if r2.returncode != 0 or not full.exists() or full.stat().st_size <= 10_000:
        _cleanup_partials(full)
        err2 = (r2.stderr or "").strip()
        return False, "fallback_download", (f"{err1} | {err2}").strip()[-300:]

    cut = run_ff([
        "ffmpeg", "-nostdin", "-y", "-v", "error",
        "-ss", f"{t0:.2f}", "-to", f"{t1:.2f}", "-i", str(full),
        "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", str(dst),
    ], timeout=cut_timeout)
    _cleanup_partials(full)
    if cut.returncode == 0 and dst.exists() and dst.stat().st_size > 10_000:
        return True, "fallback_cut", ""
    _cleanup_partials(dst)
    return False, "fallback_cut", (cut.stderr or "").strip()[-300:]
