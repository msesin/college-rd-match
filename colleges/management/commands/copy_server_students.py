"""Copy students' applications from a server backup into the local database, to run the matching on them locally.

Usage:
    python manage.py copy_server_students --from data/server/db-20261030-1842.sqlite3 --student S-ABC123 [--student ...]

What is copied: the application form's answers (grades, tests, majors, activities...) and the college list, under the
same student code. What is not: names, emails and logins (StudentIdentity and the account stay on the server),
uploaded files and the server's AI results. Safe to re-run: a student copied before is updated. The copies keep
their cohort, so they are real students: they are sent to the AI only with ALLOW_STUDENT_DATA_TO_AI=1. Reads the
backup read-only (a .sqlite3 file; gunzip a .gz first).
"""

import json
import sqlite3

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from colleges.models import College, CollegeChoice, Student

ANSWERS = ("cohort", "gender", "det_score", "sat_score", "gpa", "gpa_weighted", "gpa_weighted_scale", "gpa_note",
           "class_top_pct", "transcript_note", "subject_grades", "subject_grades_prev", "major_1", "major_2", "major_3",
           "curriculum", "school_name", "academic_note", "activities", "work_experience", "self_summary", "notes",
           "submitted_at", "choices_locked_at")
JSON_FIELDS = ("subject_grades", "subject_grades_prev")


class Command(BaseCommand):
    help = "Copy students' answers and college lists (no names, emails or logins) from a server backup"

    def add_arguments(self, parser):
        parser.add_argument("--from", dest="source", required=True, help="A server backup (.sqlite3)")
        parser.add_argument("--student", action="append", required=True, help="Student code (repeatable)")

    def handle(self, *args, **opts):
        try:
            db = sqlite3.connect(f"file:{opts['source']}?mode=ro", uri=True)
            db.row_factory = sqlite3.Row
            columns = {r["name"] for r in db.execute("pragma table_info(colleges_student)")}
        except sqlite3.Error as exc:
            raise CommandError(f"Cannot read {opts['source']}: {exc}")
        fields = [f for f in ANSWERS if f in columns]
        ours = set(College.objects.values_list("unitid", flat=True))
        for code in opts["student"]:
            row = db.execute(f"select id, {', '.join(fields)} from colleges_student where code = ?", (code,)).fetchone()
            if row is None:
                self.stderr.write(f"  !! {code}: not in the backup")
                continue
            values = {f: row[f] for f in fields}
            for f in JSON_FIELDS:
                values[f] = json.loads(values[f]) if isinstance(values[f], str) and values[f] else (values[f] or {})
            for f in ("submitted_at", "choices_locked_at"):   # stored in UTC, without the time zone
                t = parse_datetime(values[f]) if values[f] else None
                values[f] = timezone.make_aware(t, timezone.utc) if t and timezone.is_naive(t) else t
            values = {k: ("" if v is None and Student._meta.get_field(k).get_internal_type() in
                          ("CharField", "TextField") else v) for k, v in values.items()}
            choices = db.execute("select rank, college_id, other_name from colleges_collegechoice where student_id = ? "
                                 "order by rank", (row["id"],)).fetchall()
            with transaction.atomic():
                st = Student.objects.filter(code=code).first() or Student(code=code)
                for k, v in values.items():
                    setattr(st, k, v)
                st.attributes = {**(st.attributes or {}), "copied_from": opts["source"].rsplit("/", 1)[-1]}
                st.save()
                st.choices.all().delete()
                missing = [c["college_id"] for c in choices if c["college_id"] and c["college_id"] not in ours]
                CollegeChoice.objects.bulk_create(
                    CollegeChoice(student=st, rank=i, college_id=c["college_id"] if c["college_id"] in ours else None,
                                  other_name="" if c["college_id"] in ours else (c["other_name"] or f"college {c['college_id']}"))
                    for i, c in enumerate(choices, start=1))
            self.stdout.write(f"  {code}: copied ({len(choices)} colleges on the list"
                              + (f"; not on the local list: {missing}" if missing else "") + ")")
