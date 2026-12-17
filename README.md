# Content-youtube-automation

Pipeline for emotional true-story YouTube Shorts in the approved **v1 style**: Creative-Commons source →
automated rights screen → human approval → English AI dub (Kokoro) → short AI inserts → captions/music →
titles, tags, hashtags → **private** upload on a 6-slot schedule (which is **OFF**).

> **Status: uploads are disabled.** Nothing in this repo can post to YouTube until all three locks
> are opened (see [Upload locks](#upload-locks)), and even then every video goes up as **private**.

## What runs where

| Workflow | Trigger (IST) | What it does | Writes |
|---|---|---|---|
| `ci` | every push / PR | unit tests (rights rules, insert timing vs v1/v2, gate, keyword limits, upload lock) | nothing |
| `discover` | daily **06:00** (cron `30 0 * * *`) | CC-only YouTube search (Data API, falls back to yt-dlp) → rights screen → top 5 drafts in `review/pending/`. Manual run can also try Whisper transcription + project skeletons | `data/candidates/`, `data/seen.json`, `review/pending/` |
| `analytics` | daily **00:00** (`30 18 * * *`) + Monday **09:00** report (`30 3 * * 1`) | public stats → `data/learned.json` (emotion-category + keyword weights used by titles/tags) | `data/learned.json`, `reports/` |
| `render` | manual only | one approved project → v1-style MP4 kept as a 14-day **workflow artifact** (never committed) + upload metadata | `projects/<id>/`, `review/approved/<id>.json` |
| `upload` | 07:30, 10:30, 13:30, 16:30, 19:30, 22:30 (`0 2,5,8,11,14,17 * * *` UTC, six cron lines) | **skipped** unless repo variable `UPLOAD_ENABLED=true`; then uploads the next gate-passing item as **private** | `data/uploads.json` |

GitHub cron can start several minutes late; a run counts for a slot for 75 minutes (`config/schedule.yaml`).
Max 6 uploads/day, at least 150 minutes apart.

## Flow and the human approval gate

1. **discover** keeps only candidates that pass `es/rights.py`: YouTube licence = Creative Commons,
   not on the blocklist (`config/sources.yaml`: labels, TV news, big podcasts, TED/TEDx), HD (≥720p),
   not made-for-kids, long enough, no child/minor terms, no re-upload signals ("copyright disclaimer",
   TV channel names, "compilation"). News channels and Content-ID-claimed videos get a flag for a human.
2. A human opens `review/pending/<id>.json`, watches the source, and if it is good moves it to
   `review/approved/` and sets: `approved`, `reviewer`, `license_verified`, `facts_checked`,
   `ai_disclosure_decided`, `no_minors_confirmed`, `frames_checked`, plus `script.hook`.
3. **Project** `projects/<id>/config.json` (same schema as v1/v3/v4): source segments + crop boxes,
   English lines, Kokoro voices, 2-line hook band, closing caption, credit line, inserts, image prompts.
   - `python -m es prepare` → frame check on the exact window (tiny faces, burned-in subtitles inside the
     crop) and an automatic face-centred crop (a starting point; check it).
   - `python -m es tts` → Kokoro English dub, fitted to each line's slot.
   - `python -m es plan-inserts` / `check-inserts` → v1 timing rules (below).
   - `python -m es images prompts|generate|review` → prompts, optional generation, automatic checks and
     `images/review.json` + `review_sheet.jpg`.
4. A human looks at the review sheet and sets `human_ok` (plus the per-image checklist) for every image.
5. **render** (Actions or the box) → artifact. A human watches it **with sound** and sets
   `watched_final_render: true`.
6. `python -m es gate <id>` must print PASS. Only then can the scheduler pick the item.

## v1 style rules enforced in code

- 1080x1920, pink→purple hook band (2 lines), speaker panel 1080x845 at y=300 over a blurred copy,
  captions at y=1400 (3-word chunks), credit line at y=1840, 2.5 s held ending with darken + closing caption,
  generated piano/pad music ducked under the voice, loudness -14 LUFS. (`es/render.py` is a 1:1 port of the
  v3/v4 builder; re-rendering video_3 with it gave a pixel-identical video.)
- AI inserts (`es/inserts.py`, measured from v1): each 1.9–2.7 s (target 2.4 s), at most 6, at most 27% of
  the clip, no continuous AI imagery over 5 s, none in the first 1.5 s or the last 1.5 s before the ending.
  v1 and video_3/4 pass; v2 (rejected for long holds) fails.
- Images (`es/images.py`): ≥1024x768 and 4:3, sharpness (Laplacian variance ≥60), exposure, every detected
  face plus hair room inside the frame **at the tightest point of the slow zoom**, text-like bands flagged.
  Hands/limbs, garbled lettering and "does it match the spoken line" are **human** checks in review.json.
  On the 25 existing images the head check failed exactly one (`img6_waiting.jpg` from v1).

## Titles, tags, feedback loop

- `es/keywords.py` ranks title options: the reviewer's hook band first, then patterns from
  `config/keywords.yaml` filled **only** with reviewer-written slots (nothing invented). Scored by learned
  category weights, power words and length (≤60 chars).
- Tags: acronyms said in the dub (UPSC, NET, JRF) + hook-band words + category tags + base tags, kept under
  YouTube's 500-character limit. Hashtags: `#Shorts` + 2 category tags + one acronym said at least twice.
- Description: hook, original title/channel/link, CC BY 3.0 licence link, list of changes, and an AI
  disclosure line. Upload body sets `containsSyntheticMedia: true` and `selfDeclaredMadeForKids: false`.
- `es/analytics.py`: views/day of Shorts older than 2 days → per-category and per-keyword medians vs the
  channel median, shrunk toward 1.0 for small samples, clipped to 0.7–1.5, keywords limited to our own
  vocabulary (so celebrity names from a benchmark cannot leak in). Learns from `benchmark_handle` until our
  own channel has 20 Shorts. Retention/CTR need the YouTube Analytics API (OAuth) — not set up.

## Secrets and variables (names only — set them in Settings → Secrets and variables → Actions)

| Name | Type | Needed for | Status |
|---|---|---|---|
| `YOUTUBE_API_KEY` | secret | discover, analytics (read-only public data) | **add it** |
| `YT_CLIENT_ID`, `YT_CLIENT_SECRET`, `YT_REFRESH_TOKEN` | secrets | upload (OAuth, scope `youtube.upload`) | not created |
| `UPLOAD_ENABLED` | variable | upload job runs only if `true` | **leave unset** |
| `CHANNEL_HANDLE` | variable | analytics on our own channel | set when the channel exists |
| `IMAGE_API_KEY` (+ optional `IMAGE_API_BASE`, `IMAGE_MODEL`) | secret | AI insert generation in Actions (paid, OpenAI-compatible) | optional |
| `LLM_API_KEY` | secret | optional script/title drafting | optional |

Never commit tokens, `client_secret*.json`, source videos or rendered MP4s (`.gitignore` blocks them).

## Upload locks

All must be open: (1) `config/schedule.yaml` `upload.enabled: true`, (2) repo variable `UPLOAD_ENABLED=true`,
(3) the three `YT_*` secrets. `privacy` must be `private` or the code refuses. Publishing stays a manual
step in YouTube Studio after a human watches the private upload there.

**Quota** (Google docs, checked Dec 2026): `videos.insert` and `search.list` each have their own default
bucket of 100 calls/day at 1 unit per call; everything else shares 10,000 units/day. Six uploads/day and
the daily discovery (7 searches + a few `videos.list` calls) fit the defaults.

## Policy reality check

- Staggering uploads does not make reused footage policy-safe. YouTube's monetisation rules on
  reused/inauthentic content still apply; the value we add (translation, dub, edit, illustrations, framing)
  has to be real and visible in every video. Monetisation is **not** guaranteed.
- CC BY requires attribution: on-screen credit + description block are generated for every video.
- Six a day of near-identical templates is the pattern YouTube flags as mass-produced. Start lower,
  watch the analytics, and keep each video's story distinct.

## Public repo warning

This repo is **public**. Anything committed — including Git LFS files — is public, and workflow artifacts
on public repos can be downloaded by any signed-in GitHub user. Make the repo **private** before storing
AI images, rendered videos or source media here; then remove the image lines from `.gitignore`.

## Blocked / not done yet

- **YouTube OAuth**: upload needs `YT_CLIENT_ID` / `YT_CLIENT_SECRET` / `YT_REFRESH_TOKEN` from a Google
  Cloud OAuth client the channel owner authorises. The API key cannot upload.
- **Image generation in Actions** needs a paid image API (`IMAGE_API_KEY`). Without it, generate images
  elsewhere from `images/prompts.json`, put them in `projects/<id>/images/`, run `images review`.
- **Source download on GitHub runners**: YouTube often blocks yt-dlp on datacenter IPs; transcription and
  render in Actions may fail. The box can run the same commands.
- Burned-in-subtitle and tiny-face checks are heuristics; a webcam-grid video (Pinkishe) still passes them,
  so `frames_checked` stays a human field.

## Run locally

```bash
pip install -r requirements.txt -r requirements-media.txt
python -m pytest -q
YOUTUBE_API_KEY=... python -m es discover          # rights-screened candidates
python -m es rights path/to/*.info.json            # screen yt-dlp metadata
python -m es frames video.mp4 --start 148 --end 320 --crop 600,0,1170
python -m es check-inserts projects/video_3
python -m es images review projects/video_3
python -m es package projects/video_3              # title/tags/description
python -m es render projects/video_3 --preview     # needs sources/<id>.mp4 + KOKORO_DIR
python -m es schedule                               # dry run: shows slot + what would upload
```


## Daily flow (as tested 17 Dec 2026)

YouTube blocks video downloads on GitHub runners ("Sign in to confirm you're not a bot"). We never get
around that with cookies. The source therefore goes through a **private draft release** instead:

1. **discover** (GitHub, daily 06:00 IST): CC-only search, rights screen, off-niche filter -> `review/pending/`.
2. A person picks a pending item. On the box: `python -m es handoff <item_id>`. This re-checks the licence on
   the full video page, downloads the source on the box, and uploads it to the draft release
   `handoff-<video id>`. Draft releases are visible only to accounts with write access, and the assets
   return 404 to the public. Source video is never committed.
3. **prepare** (GitHub, manual, item_id): pulls the source from the draft release, runs faster-whisper
   (about 18 min for a 24 min Hindi interview on a standard runner), picks the 30-55 s window, and commits
   `projects/<video id>/config.json`.
4. On the box: edit the lines and hook band, run tts and plan-inserts (2.4 s inserts, v1 rules), make the AI
   images (no paid image key on GitHub), run `images review`, and set `human_ok`. The approval is tied to
   each file's sha256. Then run `python -m es handoff <item_id> --skip-download` to add the images to the draft release.
5. A person moves the item to `review/approved/` with every gate field set.
6. **render** (GitHub, manual, item_id): source and images from the draft release, then frame check (stops
   on burned-in text or a missing face), Kokoro dub, render. The MP4 goes into the draft release
   `render-<item>`. It does not go into git or a public artifact.
7. A person watches the MP4 with sound and sets `watched_final_render`.
8. **upload**: stays OFF (three locks). Private uploads only. It also needs YouTube OAuth secrets.
