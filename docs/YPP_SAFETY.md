# Felt Stories: YPP safety (monetization readiness)

Channel: Felt Stories (@feltstories4u). This document describes the changes made on 25 Dec 2026 so the channel
looks and behaves like an original, edited series rather than reused or mass-produced content, which is what
YouTube's Partner Program review checks ("reused content" and "inauthentic content" policies).

## 1. Visual, music and motion variety (`es/render.py`, `es/style.py`)

Six editorial themes: `rose_editorial` (the original pink/purple look), `amber_dusk`, `teal_night`,
`indigo_ink`, `maroon_paper`, `forest_ember`. Each theme has its own palette for the empty top band, its own
caption plate styling (rounded, rectangular or pill plate, optional thin accent rule), a subtle vignette,
optional slight panel inset, and a different insert motion (slow zoom in, zoom out, or pan).

The approved look stays the same in every theme: saturated warm grade, bold white centred captions at
`y=980` with a dark outline on a soft dark plate, and the top 300 px band kept free of text because YouTube
Shorts closed captions sit there.

Each theme is paired with the rotating CC0 piano tracks in `assets/music/` (see `assets/music/LICENCE.txt`).
The theme and track for each Short are stored in `data/style_rotation.json` (runtime state, gitignored).
A new Short never gets the previous Short's theme or track, and re-rendering the same project keeps its
choice. A project can still force a look with `"theme"` or a track with `"music"` in `config.json`.

## 2. Original commentary (`es/commentary.py`)

Every Short gets one short spoken Felt Stories intro sentence before the story and one short closing
takeaway after it. Both are synthesised with the local Kokoro voice (same slower 0.92-0.96x pacing) and shown
as centred captions. The intro plays over a held first frame placed before the story, so the dub stays in
sync with the footage. The closing plays during the held ending.

Commentary is faithful to the story: it only reuses the video's own hook (written from the source title or an
explicit transcript fact) and never adds names, numbers or events. The sentence structures rotate and never
repeat the previous Short's commentary. Long commentary captions wrap onto up to 3 lines so they are not cut
off at the frame edges.

## 3. Varied titles and descriptions (`es/metadata.py`)

Upload titles rotate across structures such as `{hook}`, `{hook} | A Felt Story`, `True story: {hook}`,
`{hook} - a true story`, `The story: {hook}` and `{hook} | Real life story`. Descriptions rotate across four
structures (story first, credit first, a short Felt Stories note, a question lead).

Every description ALWAYS keeps the CC BY attribution (original video title, channel, URL, licence link and the
list of changes) and the synthetic-media disclosure. Uploads keep `containsSyntheticMedia: true`.

Anti-repetition: `data/style_rotation.json` remembers the previous Short's theme, track, title, title
structure, description structure and commentary. The next Short avoids repeating each of them, and
`metadata.repeats_previous()` checks a candidate against the previous video.

## 4. Caption-free Shorts thumbnails

`es/render.py` writes `out/thumbnail_clean.jpg`: a real-footage frame from `out/base.mp4` (graded footage
before overlays) with the theme band, hook title and credit, but no centred caption. The local staging step
(`ready_to_upload/produce.py`) uses it for Shorts thumbnails and looks for a face on the caption-free base
video.

## 5. Shorts-first cadence and the winning-Short long gate (`es/cadence.py`)

- 1 Short per day, at the **20:30 IST** slot. The 11:30 Short slot and the 17:30 long slot are retired
  (`config/pipeline.yaml` schedule, mirrored in `config/schedule.yaml`).
- Long videos are no longer produced or uploaded on a blind daily schedule. A long video is allowed only when
  at least one already-published Felt Stories Short (from `ready_to_upload/uploaded.json`) has **>= 1000
  public views**, read with the YouTube Data API (`videos.list`, `part=statistics`, API key only).
- If the stats cannot be read, the gate stays closed.
- When the gate is open, a staged long video may go out in the 20:30 slot only if no Short is ready, at most
  1 long per day.
- `config/schedule.yaml` keeps `upload.enabled: false`; the GitHub `upload.yml` lock stays closed.

The local scripts that enforce this (`ready_to_upload/run_slot.py`, `daily_engine.py`, `produce.py`) are
untracked and stay on the box only. The design lives here and in the tracked config.

## 6. Subtitle HTTP 429 fix (`es/captions.py`, `es/ytdlp.py`)

Caption lookup now requests only ONE subtitle track per video: the hinted or original language first, then
the best Indian-language track, then English. The old second request for YouTube's English translation track
often hit HTTP 429. The English text of the chosen window now comes from the local Whisper translation.

A subtitle-endpoint HTTP 429 no longer starts the global cooldown in `data/yt_cooldown.json`. Real bot checks
("Sign in to confirm you're not a bot") on any request, and HTTP 429 on the main video/metadata request,
still start the cooldown. No cookies are ever used.

## 7. Login-expiry alert (`ready_to_upload/daily_engine.py`, local)

The engine reads `ready_to_upload/login_status.json` on every slot. When its status is `relogin_needed`, the
last line is `ENGINE relogin_needed | <link>` instead of a silent `ENGINE quiet`, so the owner gets the
re-login link even when nothing was ready to upload.

## 8. Copyright Match Tool caution

Before applying to YPP, use YouTube Studio's copyright checks and, once available, the Copyright Match Tool
to find re-uploads of Felt Stories videos and claims on them. Do not file copyright removals against the
original CC BY creators: Felt Stories uses their work under CC BY with attribution. Only act on copies of
Felt Stories' own edited videos, and check each match by hand first.

## 9. Related-channel policy risk

YouTube can apply monetization decisions across related channels of the same owner. A copyright strike,
reused-content decision or spam finding on HypeCuts (@HypeCuts-j4v) or the GTA channel can affect Felt
Stories' YPP review, and the other way round. Keep the channels separate in content and workflow, and review
the other channels for copyright and reused-content problems before applying with Felt Stories.

## 10. Never delete a demonetized channel

If YPP is rejected or monetization is removed, do NOT delete the channel. Fix the issues (originality,
variety, rights, disclosures), keep publishing policy-safe videos, wait the required 90 days (or 30 days
after a first rejection, as stated in the rejection notice), and reapply.

## 11. Older live Shorts

The three Shorts published on 17 Dec 2026 use the older template. They are left untouched. Review them by
hand before applying for monetization.
