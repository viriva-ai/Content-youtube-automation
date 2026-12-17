# Human quality gate

Drafts land in `review/pending/<id>.json`. Nothing gets voiced, packaged or uploaded unless the item is
moved to `review/approved/` with ALL of these set by a human:

| field | meaning |
|---|---|
| `approved: true` | the reviewer watched the source moment and likes the story |
| `reviewer` | name of the person who approved |
| `license_verified: true` | opened the source page and confirmed the licence/permission yourself |
| `facts_checked: true` | the hook/setup/takeaway say nothing the source does not support |
| `ai_disclosure_decided: true` | voice type set (`own`, `own_clone`, `ai_stock`); AI voice means tick "altered or synthetic" |
| `script.hook` | final narration written or edited by the reviewer |

`python -m es gate <id>` checks this; the voice workflow refuses anything that fails. Rejected items go to `review/rejected/` (keep them: they stop re-drafting).


## Added for the v1-style pipeline

| field | meaning |
|---|---|
| `no_minors_confirmed: true` | you watched the clip window: no children shown prominently |
| `frames_checked: true` | no burned-in subtitles / lower-thirds inside the crop, faces big enough, no third-party b-roll |
| `watched_final_render: true` | you watched the rendered MP4 **with sound** (dub, captions, inserts, credit) |
| `project` | `projects/<id>` - once set, the gate also needs `images/review.json` with `human_ok` on every image, insert timing inside v1 rules, and a dub timeline |

The automated rights screen (`rights.ok`) must also be true. `python -m es gate <id>` prints the first missing item.
