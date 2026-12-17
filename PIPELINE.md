# Felt Stories pipeline (box + GitHub Actions)

Channel: **Felt Stories @feltstories4u** (UCe-7PBcPtGx4Z6v1Jq-qD7w). Isolated from HypeCuts: nothing here reads
/workspace/hypeclips, HypeCuts credentials or the browser's YouTube Studio session. Secrets live in `secrets/`
(git-ignored) and env vars; never in GitHub. `ready_to_upload/` (engine scripts, videos, manifest) is git-ignored.

## Who does what
| Where | What | Command / file |
|---|---|---|
| GitHub Actions `discover.yml`, **every 15 min, 24/7** (`*/15 * * * *`) | one rotating batch of 24 queries (cursor in `data/candidates/discovery_state.json`) out of all ~267 queries, with one rotating CC search mode (relevance, upload date, 4-20 min, >20 min, deep 200) -> title screen -> append NEW ids to the persistent deduplicated queue `data/candidates/discovery_queue.json`; `flat-<date>.json` = ranked snapshot of the queue | `python -m es discover --flat` |
| (GitHub search conditions) | CC filter on every search; all queries (niche.yaml queries + pipeline.yaml queries/extra_queries/indic_queries); blocked owners, channel types and title terms (sources.yaml); min duration; off-niche words incl. news/politics/protest, motivational talks, generic podcasts/interviews without a personal story, natak/drama/skits, horror, fiction narration; Indian-language titles sorted first. Licence per video, HD, minors, re-upload and language are checked on the box (need the API / audio) | es/discover.flat_run |
| Box discovery extras | trusted CC community channels (`discovery.trusted_channels`, e.g. CCA - ChalChitra Abhiyaan) listed via API, + API enrichment of GitHub ids | es/discover.run |
| GitHub Actions `ci.yml` | unit tests on every push | `pytest` |
| GitHub Actions `analytics.yml` | public stats (needs repo secret YOUTUBE_API_KEY, not set) | `python -m es analytics` |
| GitHub `upload.yml` | **disabled** (needs UPLOAD_ENABLED var + YT secrets; never enable: no YouTube login on GitHub) | - |
| Box, routine 11:30 / 17:30 / 20:30 IST | upload one checked item for the slot, start the worker | `ready_to_upload/daily_engine.py` |
| Box worker (background) | prep once a day, produce Short, catch-up upload, produce long, catch-up upload | `daily_engine.py --worker` |

## Daily loop
Routine prompt: `ready_to_upload/ROUTINE_PROMPT.txt` (must be pasted into routine "Felt Stories daily uploads" by hand).

1. `run_slot.py --live` uploads one staged item of the slot's kind (11:30 + 20:30 Short, 17:30 long) only if
   `automated_pass` is true AND every check listed under `checks:` in pipeline.yaml is true (or a human approved it).
   Caps: 2 Shorts + 1 long per day, >= 180 min apart, slot window 75 min.
2. Worker: `daily_prep.py --no-produce` once a day (fetches GitHub's persistent queue `discovery_queue.json` and flat file with `git show origin/main:...`, merges them into the local queue; `discover` enriches the top `queue_enrich_per_run` (300) waiting ids, Indic priority first, skipping ids in `data/seen.json`;
   falls back to a local flat search; API `videos.list` enrichment + full rights screen; drafts to review/pending;
   public analytics; login check) -> `produce.py` (Short) -> `run_slot.py --live` -> `produce.py --long` -> `run_slot.py --live`.
   Log: `ready_to_upload/worker.log`. Lock: `ready_to_upload/worker.lock`.

## Automatic checks (all must pass; nothing sets human approved/human_ok)
| Check | Where |
|---|---|
| rights: full video page is CC BY + es/rights.py screen (news, re-uploads, minors terms, HD, blocked owners) | es/handoff.verify_license, es/rights.py, config/sources.yaml |
| niche: personal story, not news/motivational talk/generic podcast/fiction narration | es/discover.off_niche, config/niche.yaml |
| thumbnail pre-screen: public thumbnail shows a real face (before any transcription) | produce.thumb_face_ok |
| frames: no burned-in subtitles, face big enough and visible | es/frames.analyze |
| head not cut: no head cut by the crop/frame (hair + chin allowance), no two-person vertical crop; auto reframe first | es/quality.head_check, es/frames.reframe |
| voice: median pitch clearly male (<150 Hz) or female (>175 Hz), else item rejected (no guessing) | es/quality.speaker_gender |
| hook: emotional story title (source title or explicit transcript fact), no fragments/format titles | es/quality.make_hook, hook_ok |
| inserts: 1.95-2.6 s each, <= 27 % of the clip, none in first/last 1.5 s | es/inserts.py |
| insert images: size, sharpness, head-in-frame, OCR lettering, bottom-right watermark, picture-in-frame border | es/images.validate, produce.picture_frame |
| layout: top pink band (0-300 px) empty on sampled frames, inserts end (y 1140) above the hook (y 1170) | produce.layout_check |
| thumbnail: real footage frame with one full large face, no insert, top band clean | produce.thumb_frame |
| duplicate: source and title never used/uploaded; protected ids never re-uploaded | produce.stage_item, run_slot.py |
| language: Whisper-detected source language must NOT be English (main path = Indian non-English speech translated to English); English sources are never re-dubbed; `source_language` is recorded on every item | produce (after transcription), stage_item |
| English dub lines: <= 8 % broken lines (dangling endings, ",.", fragments, garbled phrases); filler lines dropped | es/quality.english_ok, clean_lines |
| host/show intros: intro lines trimmed at window edges, inside the story -> fail; long: no-face logo slates/cutaways >= 1 s cut, none >= 2 s left | es/quality.clean_lines, produce.cut_slates, es/render_long.py |
| long title card: placed in the first region (top / low / left / right) that overlaps no detected face; overlap -> fail | es/render_long.py, stage_item |
| long tags/description: no "shorts" tags | stage_item |

## Formats
- **Short** (es/render.py): 1080x1920. Top pink band empty (YouTube CC), speaker panel y 300-1145, inserts
  y 540-1140, hook (2 lines) y 1170, spoken captions y 1460, credit y 1840. 30-55 s window, Kokoro English dub.
- **Long** (es/render_long.py): 1920x1080, 150-420 s story window, hook title card first 4.5 s (top),
  captions in the bottom band, credit bottom-right, 6 short painted inserts, Kokoro dub, real-footage thumbnail 1280x720.
  Project folder `projects/<id>-long/`, staged as `ready_to_upload/<id>-long.mp4`, `kind: long`.

## Where settings live
| Change | File |
|---|---|
| slot times, caps, gap, protected ids, required checks, Short limits, voices | `config/pipeline.yaml` (schedule, checks, production) |
| long video on/off, story length, source length, inserts | `config/pipeline.yaml` -> `long_video` |
| search queries (`queries`, `extra_queries`), API queries/day, flat results/query, drafts/day | `config/pipeline.yaml` -> `discovery` |
| base queries, story/off-niche words, emotion lexicon, Short window | `config/niche.yaml` |
| blocked owners/channels/title terms, rights rules, face/subtitle thresholds | `config/sources.yaml` |
| hook rules, head-check margins, pitch thresholds, OCR | `es/quality.py` |
| insert timing | `es/inserts.py` DEFAULT |
| layouts | `es/render.py` (Short), `es/render_long.py` (long) |
| GitHub schedule | `.github/workflows/discover.yml` |

If you change slot times in pipeline.yaml, change the routine's schedule to the same times.

## Commands
```
python3 ready_to_upload/daily_engine.py [--dry-run]       # routine entry
python3 ready_to_upload/daily_engine.py --worker          # full prep + produce + catch-up by hand
python3 ready_to_upload/daily_prep.py [--dry-run] [--no-produce]
python3 ready_to_upload/produce.py [--id <id>] [--status]  # Short
python3 ready_to_upload/produce.py --long [--id <id>]      # long video
python3 ready_to_upload/run_slot.py [--slot=11:30] [--live]
python3 ready_to_upload/youtube_login.py check | url | finish '<localhost address>'
.venv/bin/python -m es discover --flat                    # what GitHub runs
```
Exit codes: produce 0 staged/nothing, 11 images failed (retried next run), 20 item failed checks;
run_slot/login 3 = re-login needed; daily_prep 5 = review state changed (stop).

## Status files (ready_to_upload/)
`queue_status.json`, `last_slot_status.json`, `worker.log`, `engine_reported.json`, `login_status.json`,
`relogin_url.txt`, `uploaded.json`, `manifest.json`; per source `projects/<id>/production.json` (Short: status/stage/reason,
long: long_status/long_stage/long_reason).

## Known limits
- Custom thumbnails need channel phone verification (https://www.youtube.com/verify); until then thumbnails/set returns 403 and YouTube picks a frame.
- Private analytics (retention) needs the YouTube Analytics API on Google project 165192673385; only public stats today.
- search.list quota is small: the box runs `api_queries_per_run` (30) rotating queries; breadth comes from GitHub's flat search.
- Source priority: Indian-language audio (API defaultAudioLanguage hi/ta/te/kn/ml/mr/bn/gu/pa/ur or Indic-script title) first; likely-English sources last. Queries: `discovery.indic_queries`.
- Voice detection is pitch only (rough); ambiguous voices are rejected, not guessed. Hooks are rule-based: many sources are rejected for having no usable emotional title.
- Insert images come from a free no-key service (image.pollinations.ai, 886x665 with a watermark): the watermark strip is cropped, then OCR must find no text; failures are regenerated or the item waits.
- YouTube downloads use yt-dlp on the box (`yt-dlp.conf`); YouTube can rate-limit / bot-check the box.

## 24/7 discovery queue (18 Dec 2026)
- GitHub Actions cannot run more often than every 5 minutes, and scheduled runs are delayed/skipped under load, so
  discovery runs every 15 minutes (96 runs/day). 24 searches per run take ~1-2 min; `concurrency: discover` prevents overlap.
- Rotation: run N searches queries `[cursor, cursor+24)` and mode `N % 7`; the cursor advances only if YouTube answered.
  All queries x 7 modes = ~1,870 searches, a full cycle in about 78 runs (~20 h). Every mode keeps the CC filter
  (`sp=` checked: no overlap with unfiltered search). CC + view-count/rating sort gave almost nothing new; upload-date
  *filters* drop the CC flag, so they are not used.
- Queue item: `id, title, channel, duration, first_seen, query, mode, indic_priority` (2 = Indian-script title,
  1 = transliterated/Indic-query, 0 = other), `pre_score, status: pending`. `seen_ids` = every id ever looked at
  (kept or title-rejected) so nothing is re-queued. Bounds: `queue_max_items` 6000, `queue_max_age_days` 60.
- The box never writes back to the queue; it tracks processed ids locally in `data/seen.json`. Uploads stay regulated
  by the slots (11:30 Short, 17:30 long, 20:30 Short IST; max 2 Shorts + 1 long/day; >= 180 min gap).
