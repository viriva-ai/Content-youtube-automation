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

## 12. Multi-language subtitles and localized metadata (`es/localize.py`)

Added 30 Dec 2026 to make each Felt Stories upload genuinely accessible across Indian and global languages:

- **Timed subtitle/caption tracks (SRT):** Generated from the final rendered English timeline (`out/overlays.json`,
  including intro hook, English dub, and closing takeaway) using offline NLLB-200 (`ctranslate2` int8, no paid APIs).
  Prioritizes English, the source's original language, 9 Indian languages (`hi, ta, te, kn, ml, mr, bn, gu, pa`),
  and 5 global languages (`es, pt, id, ar, fr`).
- **Quality gate:** Every language is sanity-checked before saving (target Unicode script ratio >= 55% for non-Latin
  scripts, length ratio bounds, no `<unk>` / tag leaks / repeated-word loops, exact cue count and monotonic timing).
  Any failing language is dropped rather than uploaded as junk.
- **Localized titles & descriptions (`localizations`):** Applied via `videos.update` (`part=snippet,localizations`,
  50 quota units) with `snippet.defaultLanguage="en"` and `snippet.defaultAudioLanguage="en"`. Every localized
  description preserves the original video URL, CC BY licence link, attribution, and AI-dub / synthetic-media
  disclosure verbatim/translated, avoiding misleading or keyword-stuffed metadata.
- **Quota & non-fatal upload:** `captions.insert` costs 400 quota units per track and requires the
  `https://www.googleapis.com/auth/youtube.force-ssl` (or `youtubepartner`) OAuth scope. Tracks are capped at
  `MAX_CAPTION_TRACKS=15` (6,000 units/day, safely under the 10,000 daily quota). All caption and localization
  upload calls are non-fatal so a video upload never fails if a caption call errors or lacks scope.
- **Multi-language AUDIO tracks:** YouTube Data API v3 does **not** expose an endpoint to upload dubbed
  multi-language audio tracks (the feature is YouTube Studio-only and eligibility-gated to a subset of creators
  with Advanced Features). Felt Stories does not fake multi-audio via API.

## 13. YPP alignment audit checklist (audited 30 Dec 2026)

Audited against official YouTube Help policies (`answer/1311392`, `answer/14328491`, `answer/72851`, `answer/2801973`):

| Policy area | Current YouTube rule | Pipeline status | Gap / action needed |
|---|---|---|---|
| **Inauthentic content** (renamed from "repetitious content", 15 Jul 2025) | Mass-produced, generic, repetitive, or templated content is ineligible for YPP. | **Aligned:** 6 non-repeating visual themes, rotating CC0 piano tracks, rotating intro/closing commentary, 6 title & 4 description structures, 1 Short/day cadence. | **Gap:** The 3 older live Shorts from 17 Dec 2026 still use the old template (review before YPP application). |
| **Reused content & Creative Commons** | Borrowed footage (including CC BY) must be significantly transformed with original editorial/commentary value; CC BY requires attribution and list of changes. | **Aligned:** Non-English Indian stories are translated, English-dubbed, paired with original intro/closing commentary, custom AI illustrations (2.0-2.6 s, <=27%), captions, and full CC BY attribution + change list. | **Gap:** Human YPP reviewers still judge transformation holistically; human-voiced or deeper story-specific commentary strengthens borderline cases over purely templated hooks. |
| **Altered or synthetic content disclosure** (`answer/14328491`) | Realistic AI-generated/altered audio or visuals must be disclosed; disclosure is not a free pass to break other policies. | **Aligned:** `containsSyntheticMedia: true` set on every upload + explicit AI voice & illustration disclosure in English and every localized description. | None. |
| **Shorts YPP eligibility thresholds** (`answer/72851`) | 1,000 subscribers + **10M valid public Shorts views in 90 days** (or 4,000 public watch hours in 12 months, excluding Shorts Feed hours), 2-Step Verification, Advanced Features, active AdSense, no active Community Guidelines strikes. Updated YPP terms take effect 1 Feb 2027 (accept in Studio by 31 Jan 2027). | **Aligned (cadence):** Shorts-first 1/day + winning-Short Long gate (>=1,000 views). | **Gap:** Channel is early-stage (3 live Shorts, max 241 views); must build subs/views organically, ensure 2-Step Verification & Advanced Features are active, and accept updated YPP terms in Studio before 31 Jan 2027 if monetizing. |
| **Spam, misleading & translated metadata** (`answer/2801973`) | No misleading titles/thumbnails, keyword stuffing, or junk/spam translations. | **Aligned:** Real-footage caption-free thumbnails, honest story-derived hooks, strict script/length/garble checks on all localized titles/descriptions, CC BY + AI disclosure in every language. | **Gap:** Current OAuth token (`secrets/youtube_token.json`) has `youtube` + `youtube.upload` (sufficient for `localizations`), but needs a one-time re-login with `youtube.force-ssl` (now in `youtube_login.py`) for `captions.insert` to upload SRT tracks automatically. |
| **OAuth & Analytics operational gaps** | — | Local upload login is `LOGIN_OK`; public stats learning works. | **Gaps:** (1) Google OAuth app is likely in Testing mode (7-day refresh-token expiry — publish to Production in Cloud Console). (2) YouTube Analytics API is still disabled on Google project `165192673385`. (3) Related channels (HypeCuts, GTA) share YPP policy risk. |

## 14. Original voice + English subtitles (1 Jan 2027)

Shorts no longer replace the speaker with an English AI dub.

- Non-English sources keep the speaker's real audio, lightly normalised, with the music bed ducked under speech.
- English subtitles are translated from the source-language transcript with the NLLB pipeline and burned in the caption-safe centre area. The top 300 px band stays empty.
- Subtitle lines still go through the faithfulness checks (names, numbers, key nouns, NLLB vs Whisper, back-translation). A bad line may be dropped, never rewritten, if the kept lines cover at least about 80% of the window and the story stays coherent.
- English-language sources are allowed. They are never re-dubbed. Their subtitles are the cleaned English transcript.
- The Felt Stories spoken intro hook and closing takeaway stay, and only when the commentary is faithful.
- Voice-gender detection is not required, because there is no TTS of the speaker. If gender is unsure, the title uses neutral wording.
- The synthetic-media disclosure stays when AI image inserts are used. The AI-dub disclosure is not used for this format.
- Content fit stays strict: a specific real person's real-life story, not talks, lectures, podcasts, news, TED-style speeches or brand content.
- Discovery no longer filters out English first-person story titles. News-bulletin down-ranking stays.
- CC BY attribution, minors rejection, framing checks, real-footage thumbnails, insert timing and localized caption/metadata files stay required.

### Visual age check on source frames and inserts (1 Jan 2027)
Source faces count when the face-detection score is at least 0.75 and the longer side is at least 48 px.
- Auto-reject: a confident face is predicted as 0-2, 4-6 or 8-12 in at least two sampled frames, or the child-bucket probability is at least 0.6 in any frame.
- Hand review: the only signal is 15-20, a single child-bucket frame below 0.6, or an uncertain profile. The manifest records minor_review_frames, and the Short continues through production. It is not a pass and cannot be selected until hand review confirms that each listed frame shows adults only. If that cannot be confirmed, hold the Short.
- Pass: no confident minor signal.
AI inserts remain strict: any minor flag means the insert is regenerated, and the Short is rejected after two tries. Every staged Short still needs a hand review for children in every frame and every insert.

### Close-up headroom (1 Jan 2027)
Cutting off only the hair or crown at the top of the source frame or crop is acceptable for a single-speaker close-up when YuNet landmarks show the eyebrows, eyes, nose, mouth and chin fully inside with a margin. Side cuts, cuts through the eyebrows or eyes, cuts through the mouth or chin, faces split by the crop, and two-person splits in a speaker crop are still rejected. The same check runs on the rendered layout. Detections without landmarks keep the stricter rule.
