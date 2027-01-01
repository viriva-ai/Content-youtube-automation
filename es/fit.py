"""Content-fit check (30 Dec 2026): is the selected window a specific person's real-life story?

Why: the Sadhguru lecture "Rules of Life and Death" (oma5aRQWyu8, a talk about longevity and stem cells) passed
every automated check and was staged with commentary and tags ("true story", "success story") that described it
as an emotional real-life story. Felt Stories is for struggle-to-success and family stories told by or about a
specific person.

Rules:
- Talks, lectures, sermons, spiritual discourses, motivational speeches, podcasts and news reports (detected from
  the source title + channel, English and Hindi/Indic words) are rejected UNLESS the selected window itself
  narrates a specific person's real-life event.
- Independently of the source type, the window's English dub text must narrate a specific person's real-life
  event: a person reference (I/my/he/she/mother/father/daughter/...) together with concrete life-event words
  (died, married, worked, studied, hospital, job, exam, born, lost, ...), and it must not be dominated by
  generic advice / philosophy (you should, we must, life is, God, rules of life, ...).
- "true story / success story / dream come true / real life story"-type tags are only allowed when this check
  confirms a real-life story (story_tags_ok).
This check does not change the frame, pitch, rights or dub-quality gates.
"""
import re

TALK_PATTERNS = [
    # English
    r"\blectures?\b", r"\bsermons?\b", r"\bspeech(es)?\b", r"\bpodcasts?\b", r"\bnews\b", r"\bdiscourse\b",
    r"\bmotivation(al)?\b", r"\bmotivational (speech|talk|video)\b", r"\btalks?\b", r"\bpravachan\b",
    r"\bsatsang\b", r"\bspiritual\b", r"\bwisdom\b", r"\bphilosophy\b", r"\bguruji\b", r"\bsadhguru\b",
    r"\bdebates?\b", r"\bwebinar\b", r"\bkeynote\b", r"\bguidance\b", r"\blife lessons?\b",
    r"\brules of (life|death)\b", r"\bjust do it\b",
    # Hindi / Indic (Devanagari)
    r"प्रवचन", r"सत्संग", r"भाषण", r"मोटिवेशन", r"प्रेरणादायक भाषण", r"समाचार", r"खबर", r"न्यूज", r"पॉडकास्ट",
    r"उपदेश", r"गुरुजी", r"सद्गुरु", r"आध्यात्म", r"जीवन और मृत्यु", r"संघर्ष को मित्र",
]
_TALK_RE = re.compile("|".join(TALK_PATTERNS), re.I)

PERSON_RE = re.compile(
    r"\b(i|me|my|mine|we|our|us|he|him|his|she|her|hers|they|their|mother|mom|mum|father|dad|parents?|"
    r"daughter|son|wife|husband|brother|sister|grandmother|grandfather|family|child|children|boy|girl)\b", re.I)
FIRST_PERSON_RE = re.compile(r"\b(i|me|my|mine|we|our|us)\b", re.I)
EVENT_RE = re.compile(
    r"\b(died|death|passed away|lost|died|married|marriage|wedding|born|birth|worked|working|job|labour|labor|"
    r"studied|study|studies|school|college|exam|exams|upsc|degree|graduat\w*|hospital|ill|sick|disease|cancer|"
    r"accident|poor|poverty|money|loan|debt|sold|earned|earn|salary|income|house|home|village|farm\w*|"
    r"left|went|came|started|built|opened|saved|raised|brought up|struggled|struggle|suffer\w*|hardship|"
    r"walked|pulled|drove|rickshaw|daily wage|migrant|widow\w*|orphan\w*|divorc\w*|abandon\w*|"
    r"won|selected|became|cleared|failed|cried|tears|hungry|food|eat|fed)\b", re.I)
ADVICE_RE = re.compile(
    r"\b(you should|we should|you must|we must|you need to|you have to|always remember|never forget|"
    r"life is|death is|god|soul|spiritual\w*|rules of|meaning of life|the truth is|remember that|"
    r"if you want|believe in yourself|stay positive|motivat\w*|success is|happiness is|do you know what)\b",
    re.I)

STORY_TAG_RE = re.compile(
    r"(true story|success story|dream come true|real life story|real story|heartbreaking true story|"
    r"real family story|proud moment|#realstory|#successstory)", re.I)


def source_kind(item):
    """'talk' if the source title/channel looks like a talk, lecture, sermon, motivational speech, podcast or
    news report, else 'story-source'."""
    text = " ".join(str((item or {}).get(k) or "") for k in ("title", "channel"))
    m = _TALK_RE.search(text)
    return ("talk", m.group(0)) if m else ("story-source", None)


def window_narrates_event(lines):
    """(ok, details) - does the English dub text of the window narrate a specific person's real-life event?"""
    texts = [str(l[3]) if isinstance(l, (list, tuple)) and len(l) > 3 else str(l) for l in (lines or [])]
    n = len(texts)
    if n == 0:
        return False, {"reason": "no dub lines"}
    person_lines = sum(1 for t in texts if PERSON_RE.search(t))
    event_lines = sum(1 for t in texts if EVENT_RE.search(t) and PERSON_RE.search(t))
    advice_lines = sum(1 for t in texts if ADVICE_RE.search(t))
    first_person = sum(1 for t in texts if FIRST_PERSON_RE.search(t))
    d = {"lines": n, "person_lines": person_lines, "event_lines": event_lines, "advice_lines": advice_lines,
         "first_person_lines": first_person}
    if person_lines < max(2, round(0.3 * n)):
        d["reason"] = "window rarely refers to a specific person"
        return False, d
    if event_lines < max(2, round(0.2 * n)):
        d["reason"] = "window does not narrate concrete real-life events"
        return False, d
    if advice_lines >= max(2, round(0.3 * n)) and advice_lines >= event_lines:
        d["reason"] = "window is dominated by generic advice / philosophy"
        return False, d
    return True, d


def check(item, lines):
    """(ok, reason, details). item: review/source dict with title + channel; lines: window dub lines."""
    kind, marker = source_kind(item)
    ok_w, d = window_narrates_event(lines)
    d = dict(d, source_kind=kind, talk_marker=marker)
    if not ok_w:
        why = d.get("reason", "not a real-life story")
        if kind == "talk":
            why = f"talk/lecture/speech/podcast/news source ('{marker}') and " + why
        return False, "content fit: " + why, d
    return True, "", d


def story_tags_ok(item, lines):
    return check(item, lines)[0]


def filter_tags(tags, ok):
    """Drop 'true story / success story / dream come true / real life story'-type tags unless content fit passed."""
    if ok:
        return list(tags or [])
    return [t for t in (tags or []) if not STORY_TAG_RE.search(str(t))]


BIO_RE = re.compile(r"\b(biography|biopic|fame and fallout|sad story of|life story of)\b", re.I)
INTERVIEW_RE = re.compile(r"\b(interview|hallmark|home and family)\b", re.I)
BRAND_RE = re.compile(r"\b(hallmark|brand|sponsored|official trailer)\b", re.I)


def original_voice_reject(item, lines):
    """Extra content-fit rule for original-voice / English sources.

    Reject narrated celebrity biographies, interviews, and brand/corporate content.
    A window passes only if it is first-person or a specific person's narrated real-life story
    that is not a third-person celebrity biography.
    """
    title = " ".join(str((item or {}).get(k) or "") for k in ("title", "channel"))
    texts = [str(l[3]) for l in (lines or []) if isinstance(l, (list, tuple)) and len(l) > 3]
    blob = " ".join(texts)
    if INTERVIEW_RE.search(title) or BRAND_RE.search(title):
        return "content fit: interview or brand/corporate source"
    if BIO_RE.search(title):
        first = sum(1 for x in texts if FIRST_PERSON_RE.search(x))
        if first < max(1, len(texts) // 3):
            return "content fit: narrated celebrity biography, not the speaker's own story"
    # third-person narration about a named celebrity: many he/she lines, almost no I/my
    first = sum(1 for x in texts if FIRST_PERSON_RE.search(x))
    third = sum(1 for x in texts if re.search(r"(he|she|his|her)", x, re.I))
    if third >= 3 and first == 0 and re.search(r"(superstar|celebrity|singer|actor|famous)", title + " " + blob, re.I):
        return "content fit: narrated celebrity biography, not the speaker's own story"
    return None


TRAGEDY_RE = re.compile(r"\b(died|death|passed away|lost (his|her|their)|funeral|tragedy|killed)\b", re.I)
POSITIVE_TAG_RE = re.compile(r"success ?story|dream come true|proud moment", re.I)


def filter_positive_tags(tags, item, lines):
    """Drop success / dream-come-true tags when the story is a tragedy or loss."""
    blob = " ".join([str((item or {}).get("title") or "")] + [str(l[3]) for l in (lines or []) if isinstance(l, (list, tuple)) and len(l) > 3])
    if not TRAGEDY_RE.search(blob):
        return list(tags or [])
    return [t for t in (tags or []) if not POSITIVE_TAG_RE.search(str(t))]
