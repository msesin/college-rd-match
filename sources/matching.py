"""The matching, as the site, the background runs and run_matching reach it: the fit engine (sources/ai_match_fit.py,
decisions 73-75: checks in code, the AI rates the fit out of 10).

The first AI engine (decision 61, "ai_match": the AI rated every college high, medium or low) was removed by decision
86. Its runs stay in the database (AIMatch.engine "ai_match"); no page shows them, and they are never run again.

A run cut off by a restart or reload of the site (decision 78): each run records the process running it, and every web
server process looks every WATCH_SECONDS for runs whose process has stopped and starts them again, so the student
gets the results a little later instead of an error.
"""

import logging
import os
import socket

from django.db.models import F
from django.utils import timezone

from colleges.models import AIMatch
from sources import accounts, ai_common, ai_match_fit

log = logging.getLogger(__name__)

MAX_RESUMES = 2       # a run cut off more often than this fails (the student then has "Try again")
WATCH_SECONDS = 30

N_CONSIDER = ai_common.N_CONSIDER
allowed, available, key, overview = ai_common.allowed, ai_common.available, ai_common.key, ai_common.overview
ENGINE = ai_match_fit.ENGINE


def start(student, reason, force=False):
    return ai_match_fit.start(student, reason, force=force)


def _stopped(worker):
    """True when the process that was running a match (host:pid) is gone from this server. False while it runs, and
    for a run it cannot check: another server's, or one from before processes were recorded (worker empty)."""
    host, _, pid = worker.rpartition(":")
    if host != socket.gethostname() or not pid.isdigit() or os.name == "nt":
        return False
    try:
        os.kill(int(pid), 0)   # signal 0 sends nothing: it only asks whether the process exists
    except ProcessLookupError:
        return True
    except PermissionError:
        return False
    return False


def resume_interrupted():
    """Start again, in this process, every run whose process stopped mid-run (the site restarted or reloaded).
    Returns the runs started again."""
    resumed = []
    for match in AIMatch.objects.filter(status="pending").exclude(worker="").select_related("student"):
        if not _stopped(match.worker):
            continue
        claim = AIMatch.objects.filter(pk=match.pk, status="pending", worker=match.worker)   # one process wins
        failed = {"status": "failed", "finished_at": timezone.now()}
        if match.engine != ENGINE:
            claim.update(**failed, error="interrupted by a restart; the first AI engine is gone (decision 86)")
        elif match.student.ai_matches.filter(pk__gt=match.pk).exists():
            claim.update(**failed, error="interrupted by a restart; a newer run replaced it")
        elif match.resumed >= MAX_RESUMES:
            claim.update(**failed, error=f"interrupted by {match.resumed + 1} restarts")
        elif claim.update(worker=ai_common.this_process(), resumed=F("resumed") + 1):
            log.warning("Starting run %s for %s again: a restart cut it off", match.pk, match.student.code)
            match.ratings.all().delete()   # what it saved before it stopped
            ai_common.background(ai_match_fit.run, match.pk)
            resumed.append(match)
    return resumed


def watch_interrupted(every=WATCH_SECONDS):
    """In a web server process (config/wsgi.py): resume_interrupted now and every `every` seconds (a reload stops the
    old processes a little after the new ones have started)."""
    import threading
    import time

    from django.db import connection

    def loop():
        while True:
            try:
                resume_interrupted()
            except Exception:
                log.exception("Could not check for runs cut off by a restart")
            finally:
                connection.close()
            time.sleep(every)

    threading.Thread(target=loop, daemon=True, name="resume-interrupted").start()


def state(student):
    """(the run the student sees: their newest finished fit run, or None; their newest fit run if it is newer and
    still running or failed, or None). Runs of the first engine are never shown (Mykhailo, 2026-10-31)."""
    student = accounts.results_student(student)   # the demo filled with a sample profile: that profile's runs
    ai_common._expire_stale(student)
    runs = student.ai_matches.filter(engine=ENGINE).order_by("-created_at", "-id")
    shown = runs.filter(status="done").first()
    newest = runs.first()
    return shown, (newest if newest and newest != shown and newest.status != "done" else None)


def recommendations(match, chosen, visible=None):
    return ai_match_fit.recommendations(match, chosen, visible)


def label(rating):
    """The label of a rating as the student sees it: "Not advised" for a college that failed a check, nothing
    otherwise (the fit itself is shown)."""
    return ai_match_fit.label(rating)
