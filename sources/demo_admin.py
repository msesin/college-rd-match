"""The two public demos (the student `demo` and the counselors' `demo-admin`): each visitor gets a private copy of the
demo's data, theirs for as long as they come back (decisions 77, 83, 89). No AI.

The demo's data is a small database, the template (data/demo_admin.sqlite3, alias "demo"). On a demo visitor's first
request (after logging in, after "Start over", or when their copy was cleared), `start_session` copies the template
into a file of its own (DEMO_SESSIONS_DIR/<created>-<random>.sqlite3), named in the visitor's session; for the student
demo it also copies in the demo student and its login. From then on StudentAreaMiddleware turns on `active(alias)` for
that visitor's requests, and DemoRouter sends every model of the colleges app to their copy. So a visitor can change
anything (college cells, columns, students' answers, their application, their college list) and nobody else sees it,
and nothing reaches the real site; only "Run again" (the AI) is refused. Logins and sessions stay in the real database.

There is no time limit (decision 89): "Start over" in the demo's banner (`restart`) deletes the copy, and the next page
starts from a fresh one. Each request marks the copy as used (its file's time); `cleanup()` (from cron, and before each
new copy) deletes copies unused for IDLE_DAYS, and logging out deletes the visitor's own. A visitor whose copy is gone
simply gets a fresh one. A copy also starts afresh when the site's database tables have changed since it was made (a
migration: SCHEMA). At most MAX_SESSIONS copies exist at once (anyone has the demo passwords, and each copy takes
about 4 MB): when they are all taken, the one unused the longest makes room, if nobody has used it for EVICT_MINUTES;
otherwise the visitor is told the demo is busy.

An open demo tab costs the server nothing while nobody clicks: no page of the demo asks the server anything by itself
(the student's colleges screen checks for new results every 15 seconds, but not in the demo, where none can come).

`rebuild()` (create_sample_students, from cron once a day and after each deploy) empties the template and copies into
it:
- the demo's five sample profiles (samples.profile_students), each with its newest run only;
- the colleges they need: the demo's 15, the profiles' lists and their extra suggestions (samples.demo_visible_ids),
  with their profiles, facts and majors; the AI's HubSpot fact-check is left out;
- for the 15: the history of their values (without who edited them) and how their vibes were written;
- UGS's results table, and made-up HubSpot notes (samples.DEMO_HUBSPOT_NOTES) instead of the real ones.
The column settings start from the defaults (colleges/columns.py). A rebuild never touches a visitor's copy.
"""

import contextlib
import functools
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from pathlib import Path

from django.apps import apps
from django.conf import settings
from django.db import connections, transaction
from django.db.models import Q
from django.utils import timezone

log = logging.getLogger(__name__)

DB = "demo"
IDLE_DAYS = 7         # a copy nobody has used for this long is deleted
MAX_SESSIONS = 300    # visitors' copies at once (about 4 MB each, 1.2 GB in all): logins cannot fill the disk
EVICT_MINUTES = 60    # when all are taken, the copy unused the longest makes room if unused for this long
SESSION_FILE = re.compile(r"(\d{10})-[0-9a-f]{16}\.sqlite3")
_state = threading.local()


def is_active():
    return bool(getattr(_state, "alias", None))


@contextlib.contextmanager
def active(alias=DB):
    """Within it, the colleges app's models read and write the demo database `alias`: a visitor's copy (one request
    of the demo; its connection is closed at the end), or the template."""
    _state.alias = alias
    try:
        yield
    finally:
        _state.alias = None
        if alias != DB:
            _close(alias)


class DemoRouter:
    """The demo database for the colleges app while `active()`; otherwise Django's default choice."""

    def _db(self, model):
        alias = getattr(_state, "alias", None)
        return alias if alias and model._meta.app_label == "colleges" else None

    def db_for_read(self, model, **hints):
        return self._db(model)

    def db_for_write(self, model, **hints):
        return self._db(model)


@contextlib.contextmanager
def _keep_dates():
    """Copy dates as they are: no auto_now / auto_now_add while copying (rebuild runs in a command, not the site)."""
    changed = [f for m in apps.get_app_config("colleges").get_models() for f in m._meta.concrete_fields
               if getattr(f, "auto_now", False) or getattr(f, "auto_now_add", False)]
    saved = [(f, f.auto_now, f.auto_now_add) for f in changed]
    for f in changed:
        f.auto_now = f.auto_now_add = False
    try:
        yield
    finally:
        for f, now, add in saved:
            f.auto_now, f.auto_now_add = now, add


def _copy(qs, using=DB, **changes):
    """Insert the rows of `qs` (read from the real database) into a demo database, with `changes` applied."""
    rows = list(qs)
    for row in rows:
        for k, v in changes.items():
            setattr(row, k, v)
    qs.model.objects.using(using).bulk_create(rows)
    return rows


# ---------------------------------------------------------------- one visitor's copy

def sessions_dir():
    return Path(settings.DEMO_SESSIONS_DIR)


def _alias(name):
    """The database alias of a visitor's copy. Its connection lives in this thread only (Django keeps connections per
    thread) and is never added to the site's database settings: nothing shared changes while other threads run."""
    alias = f"demo_{name.split('.')[0].replace('-', '_')}"
    if getattr(connections._connections, alias, None) is None:
        template = connections[DB]
        connections[alias] = type(template)({**template.settings_dict, "NAME": str(sessions_dir() / name)}, alias)
    return alias


def _close(alias):
    connection = getattr(connections._connections, alias, None)
    if connection is not None:
        connection.close()
        del connections[alias]


@functools.cache
def schema():
    """The newest migration of the colleges app in this code: a visitor's copy made before a migration starts afresh."""
    from django.db.migrations.loader import MigrationLoader

    graph = MigrationLoader(None, ignore_no_migrations=True).graph
    return ",".join(sorted(name for _, name in graph.leaf_nodes("colleges")))


def _copies():
    """The visitors' copies, unused the longest first."""
    paths = [p for p in sessions_dir().glob("*.sqlite3") if SESSION_FILE.fullmatch(p.name)] \
        if sessions_dir().exists() else []
    return sorted(paths, key=_last_used)


def _last_used(path):
    try:
        return path.stat().st_mtime
    except FileNotFoundError:
        return 0


def _delete(path):
    _close(f"demo_{path.stem.replace('-', '_')}")
    path.unlink(missing_ok=True)


def start_session(request, user):
    """A private copy of the demo's data for this demo visitor, named in their session (any old one is deleted). For
    the student demo, the demo student (with its login) is copied in from the real database. False when the demo is
    full (MAX_SESSIONS copies, all used within EVICT_MINUTES)."""
    from django.contrib.auth.models import User

    from colleges.models import (AIMatch, ApplicantProfile, College, CollegeChoice, CollegeRating, Student, StudentFile,
                                 StudentIdentity)
    from sources import accounts

    end_session(request, keep_other=True)
    cleanup()
    copies = _copies()
    if len(copies) >= MAX_SESSIONS:
        if time.time() - _last_used(copies[0]) < EVICT_MINUTES * 60:
            log.error("The demo is full: %d visitors at once, so a demo visitor was turned away", MAX_SESSIONS)
            return False
        _delete(copies[0])   # its visitor, if they come back, gets a fresh copy
    name = f"{int(time.time())}-{secrets.token_hex(8)}.sqlite3"
    sessions_dir().mkdir(parents=True, exist_ok=True)
    template = connections[DB]
    template.ensure_connection()
    copy = sqlite3.connect(sessions_dir() / name)
    try:
        template.connection.backup(copy)
    finally:
        copy.close()
    alias = _alias(name)
    if user.username == accounts.DEMO_USERNAME:
        student = Student.objects.filter(user=user).first()
        if student:
            colleges = set(College.objects.using(alias).values_list("unitid", flat=True))
            with transaction.atomic(using=alias):
                _copy(User.objects.filter(pk=user.pk), using=alias)
                _copy(Student.objects.filter(pk=student.pk), using=alias)
                for model in (StudentIdentity, ApplicantProfile, StudentFile):
                    _copy(model.objects.filter(student=student), using=alias)
                _copy(CollegeChoice.objects.filter(Q(college=None) | Q(college__in=colleges), student=student),
                      using=alias)
                run = student.ai_matches.filter(status="done").order_by("-created_at", "-id").first()
                if run:   # its own saved results, for when no sample profile is chosen
                    _copy(AIMatch.objects.filter(pk=run.pk), using=alias)
                    _copy(CollegeRating.objects.filter(Q(college=None) | Q(college__in=colleges), match=run),
                          using=alias)
    _close(alias)
    request.session["demo_db"], request.session["demo_schema"] = name, schema()
    return True


def session_alias(request):
    """The alias of this visitor's copy, marked as used now; None when they have none yet, it was cleared, or it was
    made before the last migration."""
    name = request.session.get("demo_db") or ""
    if not SESSION_FILE.fullmatch(name) or request.session.get("demo_schema") != schema():
        return None
    path = sessions_dir() / name
    try:
        os.utime(path)   # used now: cleanup() keeps it
    except FileNotFoundError:
        return None
    return _alias(name)


def end_session(request, keep_other=False):
    """Delete this visitor's copies (they logged out, logged in again, or pressed "Start over"): the one in use and,
    unless keep_other, the other demo's, kept by the role switch."""
    name = request.session.pop("demo_db", "")
    request.session.pop("demo_schema", None)
    request.session.pop("demo_expires", None)   # set before decision 89
    other = {} if keep_other else request.session.pop("demo_other", None) or {}
    for n in (name, other.get("db") or ""):
        if SESSION_FILE.fullmatch(n):
            _delete(sessions_dir() / n)


def switch(request, user):
    """The role switch in the demo's banner (decision 94): this visitor is logged in as the other demo (`user`). Each
    demo keeps its own copy, so switching back returns to where they were. The tour is offered the first time only."""
    from django.contrib.auth import login

    mine = {"db": request.session.get("demo_db"), "schema": request.session.get("demo_schema")}
    theirs = request.session.get("demo_other") or {}
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")   # a new session, the tour offered
    request.session["demo_other"] = mine
    if theirs.get("db"):   # been there before: their copy again (or a fresh one, if it was cleared meanwhile)
        request.session["demo_db"], request.session["demo_schema"] = theirs["db"], theirs.get("schema")
        request.session.pop("tour_offer", None)


def restart(request):
    """"Start over": this visitor's copy goes; their next page starts from a fresh copy of the demo."""
    _state.alias = None   # the request's copy is about to be deleted: nothing may open it again
    end_session(request)


def cleanup(idle_days=IDLE_DAYS):
    """Delete the copies nobody has used for `idle_days` (a visitor who left). Returns how many."""
    n, before = 0, time.time() - idle_days * 86400
    for path in _copies():
        if _last_used(path) < before:
            _delete(path)
            n += 1
    return n


def rebuild():
    """Empty the demo database and copy the demo's data into it. Returns a one-line summary."""
    from django.core.management import call_command

    from colleges.models import (AIAnswer, AIMatch, ApplicantProfile, College, CollegeChoice, CollegeFacts,
                                 CollegeProfile, CollegeProgram, CollegeRating, FieldHistory, SourceRecord, Student,
                                 StudentFile, StudentIdentity, TypedCollege)
    from sources import accounts, college_data, matching, samples
    from sources.students import norm_name

    call_command("migrate", database=DB, verbosity=0)
    profiles = samples.profile_students()
    runs = {st.pk: matching.state(st)[0] for st in profiles}
    shown = accounts.demo_college_ids()   # the colleges the demo's college pages show (those in the database)
    ids = set(shown)
    for st in profiles:
        ids |= samples.demo_visible_ids(st)
    typed = {norm_name(n) for n in CollegeChoice.objects.filter(student__in=profiles, college=None)
             .values_list("other_name", flat=True)}
    student_ids = [st.pk for st in profiles]
    run_ids = [r.pk for r in runs.values() if r]

    with transaction.atomic(using=DB), _keep_dates():
        for model in apps.get_app_config("colleges").get_models():
            model.objects.using(DB).all().delete()
        _copy(College.objects.filter(unitid__in=ids))
        _copy(CollegeProfile.objects.filter(college__in=ids), hubspot_feedback="")
        _copy(CollegeFacts.objects.filter(college__in=ids))
        _copy(CollegeProgram.objects.filter(college__in=ids))
        _copy(FieldHistory.objects.filter(college__in=shown).exclude(field="hubspot_feedback"), user="")
        _copy(AIAnswer.objects.filter(college__in=shown))
        _copy(SourceRecord.objects.filter(source="ugs", external_id=college_data.RECORD_ID))
        _copy(TypedCollege.objects.filter(name_key__in=typed))
        _copy(Student.objects.filter(pk__in=student_ids), user=None)
        for model in (StudentIdentity, ApplicantProfile, StudentFile, CollegeChoice):
            _copy(model.objects.filter(student__in=student_ids))
        _copy(AIMatch.objects.filter(pk__in=run_ids))
        _copy(CollegeRating.objects.filter(Q(college__isnull=True) | Q(college__in=ids), match__in=run_ids))
        now = timezone.now()
        SourceRecord.objects.using(DB).bulk_create(
            SourceRecord(source="hubspot", kind=f"hubspot_{kind}", external_id=f"demo-{unitid}-{i}", college_id=unitid,
                         title=f"{kind.capitalize()} {day}", raw_text=text, raw_json={"timestamp": day}, fetched_at=now,
                         updated_at=now)
            for unitid, notes in samples.DEMO_HUBSPOT_NOTES.items() if unitid in ids
            for i, (kind, day, text) in enumerate(notes))
    return (f"Demo of the counselors' pages rebuilt: {len(profiles)} students, {len(ids)} colleges "
            f"({len(shown & ids)} on its college pages)")
