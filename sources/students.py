"""Students' privacy: what the AI may see (for_ai), contact details scrubbed from free text, names and emails
encrypted, and how many students are applying where.

Encryption: Fernet (AES with an integrity check) from the `cryptography` package. The key lives only in .env as
STUDENT_DATA_KEY. Without the key, the stored values are unreadable, so a copy of the database or a backup does not
reveal names. Lose the key and the names are gone for good: keep a copy of it in a password manager.
Generate a key:  python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
"""

import os
import re

from cryptography.fernet import Fernet, InvalidToken


# ---------------------------------------------------------------- what the AI may see

# Cohorts that never count in other students' numbers: the fictional samples (the public demo included), testers and
# the beta testers (every account before decision 80).
NOT_COUNTED = ("sample", "tester", "beta")


def for_ai(student):
    """What a model may see about a student: every answer of the application form except the name and contacts.

    Never includes StudentIdentity (names, emails). Free text is scrubbed of emails and phone numbers as a second
    line of defence.
    """
    def text(v):
        return "" if v is None else str(v)

    return {
        "gender": student.get_gender_display() if student.gender else "",
        "school_name": scrub_contacts(student.school_name),
        "curriculum": student.get_curriculum_display() if student.curriculum else "",
        "det_score": text(student.det_score), "sat_score": text(student.sat_score),
        "subject_grades": student.subject_grades or {}, "subject_grades_prev": student.subject_grades_prev or {},
        "gpa": text(student.gpa), "gpa_weighted": text(student.gpa_weighted),
        "gpa_weighted_scale": text(student.gpa_weighted_scale), "gpa_note": scrub_contacts(student.gpa_note),
        "class_top_pct": text(student.class_top_pct),
        "transcript_note": scrub_contacts(student.transcript_note),
        "majors": [m for m in (student.major_1, student.major_2, student.major_3) if m],
        "academic_note": scrub_contacts(student.academic_note), "activities": scrub_contacts(student.activities),
        "work_experience": scrub_contacts(student.work_experience),
        "self_summary": scrub_contacts(student.self_summary),
    }


def norm_name(name):
    """A college name typed by a student, for comparing: lower case, single spaces, no punctuation."""
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (name or "").casefold().replace("&", "and"))).strip()


def _counted(choices, among):
    """CollegeChoice rows of the students who count: everyone but samples and testers, or only `among` (a Student
    queryset: the demo of the counselors' pages counts its fictional students)."""
    return choices.filter(student__in=among) if among is not None else choices.exclude(student__cohort__in=NOT_COUNTED)


def applying_counts(among=None):
    """(by college: {unitid: n}, by typed name: {norm_name: n}): how many students are applying to each college, i.e.
    have it on a locked-in list ("Lock in your choices"). Fictional sample students (the public demo included) and
    testers never count."""
    from colleges.models import CollegeChoice

    by_college, by_name = {}, {}
    rows = _counted(CollegeChoice.objects.filter(student__choices_locked_at__isnull=False), among
                    ).values_list("college_id", "other_name")
    for college_id, other_name in rows:
        if college_id:
            by_college[college_id] = by_college.get(college_id, 0) + 1
        else:
            key = norm_name(other_name)
            by_name[key] = by_name.get(key, 0) + 1
    return by_college, by_name


def listed_counts(among=None):
    """{unitid: n}: how many submitted students have the college on their list, locked in or not (for counselors).
    Samples and testers never count."""
    from django.db.models import Count

    from colleges.models import CollegeChoice

    rows = (_counted(CollegeChoice.objects.filter(student__submitted_at__isnull=False, college__isnull=False), among)
            .values("college_id").annotate(n=Count("student", distinct=True)))
    return {r["college_id"]: r["n"] for r in rows}


def delete_student(student):
    """Remove a student completely: files on disk, login account, and every linked row."""
    import shutil

    from django.conf import settings

    base = settings.STUDENT_FILES_DIR.resolve()
    folder = (base / student.code).resolve()
    # a student of the counselors' demo (its own database) shares its files with the real sample student: keep them
    if student._state.db == "default" and base in folder.parents and folder.is_dir():
        shutil.rmtree(folder)
    user = student.user
    student.delete()  # identity, choices, files, AI matches go with it
    if user is not None and not user.is_staff:
        user.delete()


# The types a student's file is served as: those the portal accepts (views_portal.ALLOWED_UPLOADS).
FILE_TYPES = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
              ".webp": "image/webp", ".heic": "image/heic", ".heif": "image/heif"}


def file_response(f):
    """A student's file (StudentFile `f`), only from inside data/students/, served as a photo or a PDF. Any other kind
    of file is only a download, never a page of this site, which could run a script with the viewer's login (decision
    92). The type comes from the stored file's name, which the upload checked, not from what the browser said."""
    from django.conf import settings
    from django.http import FileResponse, Http404

    base = settings.STUDENT_FILES_DIR.resolve()
    path = (base / f.file_path).resolve()
    if base not in path.parents or not path.is_file():
        raise Http404
    name = f.original_name or path.name
    kind = FILE_TYPES.get(path.suffix.lower())
    if kind is None:
        return FileResponse(open(path, "rb"), as_attachment=True, filename=name,
                            content_type="application/octet-stream")
    return FileResponse(open(path, "rb"), filename=name, content_type=kind)


# ---------------------------------------------------------------- contact details out of free text

EMAIL_PHONE_PATTERNS = [
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    re.compile(r"(?<!\d)\+?\d[\d\s().-]{7,}\d(?!\d)"),
]


def scrub_contacts(text):
    """Replace email addresses and phone numbers (9+ digits) in free text."""
    if not text:
        return text
    text = EMAIL_PHONE_PATTERNS[0].sub("[email removed]", text)
    return EMAIL_PHONE_PATTERNS[1].sub(
        lambda m: "[phone removed]" if sum(c.isdigit() for c in m.group(0)) >= 9 else m.group(0), text)


# ---------------------------------------------------------------- names and emails, encrypted

class MissingKey(Exception):
    pass


def _fernet():
    key = os.environ.get("STUDENT_DATA_KEY")
    if not key:
        raise MissingKey("STUDENT_DATA_KEY is not set in .env")
    return Fernet(key.encode())


def encrypt(text):
    if not text:
        return ""
    return _fernet().encrypt(text.encode()).decode()


def decrypt(token):
    """Plain text, or a placeholder when the key is missing or wrong (never raises in views)."""
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except (MissingKey, InvalidToken):
        return "[encrypted]"


def normalise_email(email):
    return (email or "").strip().lower()


def email_fingerprint(email):
    """Keyed hash of an email, so a student can be found at sign-up without decrypting every record.

    Without STUDENT_DATA_KEY the fingerprint cannot be recomputed or reversed.
    """
    import hashlib
    import hmac

    key = os.environ.get("STUDENT_DATA_KEY")
    if not key:
        raise MissingKey("STUDENT_DATA_KEY is not set in .env")
    return hmac.new(key.encode(), normalise_email(email).encode(), hashlib.sha256).hexdigest()
