"""Columns of the Colleges dashboard and of the Students tab.

The dashboard registry defines what each column shows and which CollegeProfile fields a click on its cell edits.
Labels, descriptions, order and visibility can be changed from the dashboard header and are stored in ColumnSetting.
"""

from dataclasses import dataclass

from django.db import models

from colleges.models import ColumnSetting


@dataclass(frozen=True)
class Column:
    key: str
    label: str
    description: str
    fields: tuple = ()
    kind: str = "text"


COLUMNS = [
    Column("vibe", "College vibe",
           "What the college looks for in a student (100 words max): the AI compares it with each student's "
           "application. Written by Claude acting as the college's director of admissions "
           "(generate_college_answers); edit it here.",
           ("vibe",), "longtext"),
    Column("apib", "AP/IB/A-levels preference",
           "Whether the college favours IB/AP/A-levels schools over national-curriculum schools, and why. For "
           "counselors only: not sent to the AI that rates students.",
           ("apib_preference", "apib_rationale"), "choice"),
    Column("olympiad", "Olympiads & research",
           "Whether the college looks for academic stars (olympiads, research) or a strong all-round applicant such "
           "as a social activist would be competitive. For counselors only: not sent to the AI that rates students.",
           ("olympiad_preference", "olympiad_rationale"), "choice"),
    Column("hubspot", "HubSpot notes",
           "All HubSpot calls, notes and meetings about the college, newest first (scroll inside the cell). For "
           "counselors only.", (), "hubspot"),
    Column("hubspot_feedback", "HubSpot AI feedback",
           "Fact-check of the college's HubSpot notes by Claude: which claims agree with what is known about the "
           "college, which look wrong or outdated, and why. Empty when the college has no HubSpot notes. For "
           "counselors only.", ("hubspot_feedback",), "longtext"),
    Column("applying", "UGS students applying",
           "How many UGS students have locked in a list with this college (\"Lock in your choices\"), and how many "
           "more have it on their list without locking it in yet. Students see the first number.",
           (), "applying"),
]
BY_KEY = {c.key: c for c in COLUMNS}

CHOICE_ORDER = {
    "strong_preference": 3, "some_preference": 2, "no_preference": 1,
    "academic_excellence": 3, "balanced": 2, "holistic": 1,
}


def settings_by_key():
    """ColumnSetting rows for every column, created with defaults on first use."""
    existing = {s.key: s for s in ColumnSetting.objects.all()}
    for i, col in enumerate(COLUMNS):
        if col.key in existing:
            continue
        # A new column goes right after the column that precedes it in COLUMNS.
        prev = existing.get(COLUMNS[i - 1].key) if i else None
        position = prev.position + 1 if prev else i
        ColumnSetting.objects.filter(position__gte=position).update(position=models.F("position") + 1)
        for s in existing.values():
            if s.position >= position:
                s.position += 1
        existing[col.key] = ColumnSetting.objects.create(
            key=col.key, label=col.label, description=col.description, position=position)
    return existing


def save_order(keys):
    """Store a new column order (list of column keys, left to right)."""
    for position, key in enumerate(k for k in keys if k in BY_KEY):
        ColumnSetting.objects.filter(key=key).update(position=position)


def ordered_columns():
    """[(Column, ColumnSetting)] in display order."""
    settings = settings_by_key()
    return sorted(((c, settings[c.key]) for c in COLUMNS), key=lambda cs: (cs[1].position, cs[0].key))


# ---------------------------------------------------------------- students tab
# The application form's answers, in the form's order; a click on a cell edits its fields.

STUDENT_COLUMNS = {
    "gender": Column("gender", "Gender", "The student's gender. The AI does not match male students with women's "
                     "colleges.", ("gender",), "s_choice"),
    "school": Column("school", "School", "The school's name and city, and the system it follows (Ukrainian national, "
                     "US high school, IB, A-levels or another).",
                     ("school_name", "curriculum"), "s_school"),
    "tests": Column("tests", "DET / SAT", "Duolingo English Test and SAT scores (blank if not taken).",
                    ("det_score", "sat_score"), "s_tests"),
    "grades": Column("grades", "Grades",
                     "Grades by subject for the past 2 school years, on the school's own scale (by semester, trimester "
                     "or quarter, and the year grade; the course's level and grades in progress marked), the GPA, the "
                     "class rank and the student's note on their grades.",
                     ("subject_grades", "subject_grades_prev", "gpa", "gpa_weighted", "gpa_weighted_scale",
                      "gpa_note", "class_top_pct", "transcript_note"), "s_grades"),
    "majors": Column("majors", "Majors", "The student's intended majors, in order of preference.",
                     ("major_1", "major_2", "major_3"), "s_majors"),
    "awards": Column("awards", "Awards and olympiads", "Awards, olympiads, competitions and research.",
                     ("academic_note",), "s_text"),
    "activities": Column("activities", "Activities", "Extracurricular activities and volunteering.",
                         ("activities",), "s_text"),
    "work": Column("work", "Work experience", "Jobs, a family business, caring for family members.",
                   ("work_experience",), "s_text"),
    "vibe": Column("vibe", "Student vibe", "How the student describes themselves (300 words or less).",
                   ("self_summary",), "s_text"),
}


def student_columns():
    return list(STUDENT_COLUMNS.values())
