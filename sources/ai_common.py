"""What every AI request of the matching shares (the fit engine, sources/ai_match_fit.py, and the small requests for
achievements and typed-in colleges): who may be sent, the application as the AI reads it, text helpers, the team's
top-10 rule, and the life of a run (a background thread, the pause while the AI keeps failing, runs cut off by a
restart). No request is made here.

Until decision 86 this was sources/ai_match.py, the first AI engine (decision 61: one request rated every college high,
medium or low). That engine is gone; its code is in the sibling folder ugs-rd-matching-v4 and in git (tag
before-decision-86). Its runs stay in the database (AIMatch.engine "ai_match") and no page shows them.

Privacy: only the fictional sample cohort is sent unless .env has ALLOW_STUDENT_DATA_TO_AI=1.
"""

import logging
import os
import re
import socket
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from colleges.models import AIMatch
from sources import claude, college_data
from sources.students import for_ai, norm_name

log = logging.getLogger(__name__)

N_CONSIDER = 20      # colleges in "Consider these"
N_ADMITTED_FIRST = 10  # the first places of Consider these are for colleges that admitted a UGS student (the team's rule)
RECENT_YEARS = 4       # ... in the last 4 years of UGS's results (2022-2025; decision 71)
COMMENT_WORDS = 100
OVERVIEW_WORDS = 150   # the overview is cut at its last full sentence within this
STALE_MINUTES = 10   # a run still "running" after this was interrupted (e.g. the site restarted)

# The overview's rules, with the first engine's SAT advice: the fit engine (ai_match_fit.OVERVIEW) takes the overview's
# part and puts its own SAT advice in place of this one. Kept word for word: the fit engine's prompt, and so every
# student's input hash, is built from them.
TEST_ADVICE = """UGS's advice on the SAT: with 1500 or higher, send it; with 1400-1499, send it only where the SAT is \
required and apply without it to test-optional colleges; below 1400 or with no score, apply without it to \
test-optional colleges, and if 1400 or higher seems out of reach, do not put more time into the SAT (never say \
whether the student can reach it: you do not know). With a Duolingo English Test score below 135: raise it to at \
least 135 before applying."""

OVERVIEW_RULES = """OVERVIEW, written once, 150 words or less, to the student ("you") in plain English: the general \
picture of the application (what makes it strong, what holds it back) and every piece of advice that applies to all \
colleges, such as the SAT and the Duolingo English Test. """ + TEST_ADVICE + """ This is the only place for general \
advice.

COMMENT, for each college, 100 words or less, to the student ("you") in plain English: why this college got its \
rating, specific to this college. If the rating comes from the fit, say what about this college fits you or does \
not (how strong it is in what you want to study, how its character fits yours); if it comes from something else \
(how your grades and activities compare with the students it admits, a test it requires, anything else), explain \
that. Do not repeat the overview or its general advice; mention a test only when something about it is particular \
to this college (for example: it requires the SAT, so send your 1410 here). Constructive and professional; no \
flattery. Never give the student's gender as a reason why they fit a college, or why their chances are better or \
worse (for example at a women's college): find another reason, from their grades, activities, interests or \
character."""


# The comments a request writes (the fit engine's comment requests; with the overview: ai_match_fit.COMMENT_SCHEMA).
COMMENT_SCHEMA = {
    "type": "object",
    "properties": {
        "comments": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "c... or o..., as given"},
                    "comment": {"type": "string", "description": "100 words or less, to the student"},
                },
                "required": ["id", "comment"],
            },
        },
    },
    "required": ["comments"],
}


# ---------------------------------------------------------------- who may be sent

def real_students_allowed():
    """.env lets real students' answers and transcripts go to the AI (ALLOW_STUDENT_DATA_TO_AI=1; the name used
    with Gemini, ALLOW_STUDENT_DATA_TO_GEMINI, still works)."""
    value = os.environ.get("ALLOW_STUDENT_DATA_TO_AI")
    return (value if value is not None else os.environ.get("ALLOW_STUDENT_DATA_TO_GEMINI")) == "1"


def allowed(student):
    return student.cohort == "sample" or real_students_allowed()


def available(student):
    """The AI can evaluate this student now: a Claude key, a student who may be sent, and not a demo (the demos show
    saved results and never ask the AI: decision 88; sources/demo_admin.py)."""
    from sources import accounts, demo_admin

    return claude.enabled() and allowed(student) and not accounts.is_demo(student) and not demo_admin.is_active()


# ---------------------------------------------------------------- the application, as the AI reads it

def _tagsafe(text):
    """The student's text cannot open or close the <student> tags."""
    return (text or "").replace("<", "‹").replace(">", "›")


def _one_line(text):
    return re.sub(r"\s+", " ", text or "").strip()


def recent_admits(admits):
    """UGS students admitted in the last RECENT_YEARS years of UGS's results (the years of the imported sheet; without
    one, the latest years in `admits`)."""
    admits = admits or {}
    stored = college_data.stored_table()
    years = [str(y) for y in (stored or {}).get("years") or []] or sorted(admits)
    return sum(admits.get(y, 0) for y in years[-RECENT_YEARS:])


def _grades(grades):
    from sources.transcripts import grade_text, subject_text

    return "; ".join(f"{_tagsafe(subject_text(s, g))}: {grade_text(g)}" for s, g in (grades or {}).items()) or "not given"


def _rank(top_pct):
    if top_pct in ("", None):
        return "not ranked / not given"
    pct = float(top_pct)
    return "not in the top 50%" if pct >= 100 else f"top {pct:g}% of the class"


def application_text(student):
    """The student's answers as the AI reads them (no name, no contacts, no college list)."""
    p = for_ai(student)
    gpa = p["gpa"] or "not given"
    weighted = (f"{p['gpa_weighted']} out of {p['gpa_weighted_scale'] or '?'}" if p["gpa_weighted"] else "not given")
    majors = ", ".join(f"{i}. {_tagsafe(m)}" for i, m in enumerate(p["majors"], start=1)) or "not given"
    rows = [
        ("Gender", p["gender"] or "not given"),
        ("School and city", _tagsafe(p["school_name"]) or "not given"),
        ("School system", p["curriculum"] or "not given"),
        ("Duolingo English Test", p["det_score"] or "not taken"),
        ("SAT", p["sat_score"] or "not taken"),
        ("Grades by subject, latest school year (S1/S2 = semesters, T1-T3 = trimesters, Q1-Q4 = quarters, Y = year "
         "grade; the course's level, if given, in parentheses)", _grades(p["subject_grades"])),
        ("Grades by subject, the year before", _grades(p["subject_grades_prev"])),
        ("Unweighted GPA (4.0 scale)", gpa),
        ("Weighted GPA or the school's own GPA", weighted),
        ("Average grade and grading scale as on the transcript", _tagsafe(p["gpa_note"]) or "not given"),
        ("Class rank", _rank(p["class_top_pct"])),
        ("Anything else about the grades", _tagsafe(p["transcript_note"]) or "nothing"),
        ("Majors they want, in order", majors),
        ("Awards, olympiads, competitions and research", _tagsafe(p["academic_note"]) or "none given"),
        ("Activities and volunteering", _tagsafe(p["activities"]) or "none given"),
        ("Work experience", _tagsafe(p["work_experience"]) or "none"),
        ("How they describe themselves", _tagsafe(p["self_summary"]) or "not given"),
    ]
    return "\n".join(f"{label}: {value}" for label, value in rows)


def limit_words(text, n=COMMENT_WORDS):
    """At most n words: cut at the last full sentence that fits, or at n words with an ellipsis."""
    text = _one_line(text)
    words = text.split(" ")
    if len(words) <= n:
        return text
    cut = " ".join(words[:n])
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[:end + 1] if end > len(cut) // 2 else cut.rstrip(",;:") + "…"


# ---------------------------------------------------------------- Consider these: the team's top-10 rule

def top_ten_rule(ranked, admitted):
    """The team's rule on a ranking (most likely first): the first N_ADMITTED_FIRST places are for colleges that
    admitted a UGS student in the last RECENT_YEARS years (admitted(item) > 0). A college without one that would be
    among them keeps its rating and moves just after those places (11th, 12th... in its order). Returns the new
    order and the colleges moved."""
    first, moved, rest = [], [], list(ranked)
    while rest and len(first) < N_ADMITTED_FIRST:
        item = rest.pop(0)
        (first if admitted(item) else moved).append(item)
    return first + moved + rest, moved


# ---------------------------------------------------------------- the life of a run

def _expire_stale(student):
    """Runs still "running" long after they started were interrupted (the site restarted): mark them failed."""
    cutoff = timezone.now() - timedelta(minutes=STALE_MINUTES)
    student.ai_matches.filter(status="pending", created_at__lt=cutoff).update(
        status="failed", error="interrupted (no answer within 10 minutes)", finished_at=timezone.now())


def this_process():
    """host:pid, saved on the runs this process starts (matching.resume_interrupted)."""
    return f"{socket.gethostname()}:{os.getpid()}"


# A guard on the AI's cost (decision 82; the numbers are Claude's proposals): when the AI keeps failing (no credit, a
# bug), runs that students and the site start are not sent, so nothing loops on paid requests. Counselors' "Run again"
# and run_matching always go, to check a fix.
PAUSE_AFTER_FAILURES = 5   # the last 5 runs that reached the AI (any student) all failed...
PAUSE_MINUTES = 30         # ...the newest less than 30 minutes ago: then one try every 30 minutes, until one works
PAUSED = "paused"          # how a run that was not sent starts its error
NEVER_PAUSED = ("staff", "command")
NOT_THE_AI = (PAUSED, "interrupted", "PermissionError")   # failures that say nothing about the AI


def paused():
    """Why new runs are not sent now, or "" when they are."""
    finished = AIMatch.objects.filter(status__in=("done", "failed"), finished_at__isnull=False)
    for prefix in NOT_THE_AI:
        finished = finished.exclude(status="failed", error__startswith=prefix)
    last = list(finished.order_by("-finished_at")[:PAUSE_AFTER_FAILURES].values_list("status", "finished_at", "error"))
    if len(last) < PAUSE_AFTER_FAILURES or any(status != "failed" for status, _, _ in last):
        return ""
    if timezone.now() - last[0][1] > timedelta(minutes=PAUSE_MINUTES):
        return ""   # half an hour without a try: let the next one go
    return (f"{PAUSED}: the last {PAUSE_AFTER_FAILURES} AI reviews failed (the newest: {last[0][2][:200]}), so new "
            f"ones wait (one try every {PAUSE_MINUTES} minutes)")


def background(run, pk, label="AI match"):
    """run(pk) in a background thread of this process, which the match records: if a restart stops the process
    mid-run, matching.resume_interrupted starts it again. Returns the finished match when settings.AI_MATCH_INLINE
    (tests: it runs right away), else None. While the AI keeps failing (paused()), a run the student or the site
    started is marked failed at once, without a request."""
    reason = AIMatch.objects.filter(pk=pk).values_list("reason", flat=True).first()
    why = "" if reason in NEVER_PAUSED else paused()
    if why:
        log.error("AI reviews paused: run %s was not sent. %s", pk, why)
        AIMatch.objects.filter(pk=pk).update(status="failed", error=why[:1000], finished_at=timezone.now())
        return AIMatch.objects.get(pk=pk) if getattr(settings, "AI_MATCH_INLINE", False) else None
    AIMatch.objects.filter(pk=pk).update(worker=this_process())
    if getattr(settings, "AI_MATCH_INLINE", False):
        return run(pk)
    import threading

    from django.db import connection

    def work():
        try:
            run(pk)
        except Exception as exc:   # run() keeps its own errors; this is what escapes it (e.g. the database)
            log.exception("%s crashed for run %s", label, pk)
            try:
                AIMatch.objects.filter(pk=pk, status="pending").update(
                    status="failed", error=f"{type(exc).__name__}: {exc}"[:1000], finished_at=timezone.now())
            except Exception:
                pass   # still "running": marked as interrupted after STALE_MINUTES
        finally:
            connection.close()

    threading.Thread(target=work, daemon=True).start()
    return None


# ---------------------------------------------------------------- what the pages show

def overview(match):
    """The AI's overview of the application for the student (written once: the general picture and the advice for every
    college), or "" for a run from before it was asked for."""
    return ((match.response or {}).get("overview") or "").strip() if match else ""


def key(item):
    """("c", unitid) for a college on UGS's list, ("o", normalised name) for one typed in: a CollegeChoice or a
    CollegeRating."""
    return ("c", item.college_id) if item.college_id else ("o", norm_name(item.other_name))
