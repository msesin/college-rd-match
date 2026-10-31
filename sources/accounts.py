"""Student accounts: usernames, sign-up eligibility, one-time sign-up links, and the public demo login. No AI.

The public demo: one fictional sample student, with the password published in README.md. `create_sample_students`
gives this student (and only this one) a login; `create_sample_students --demo-only` resets it every RESET_MINUTES
from cron on the server: the application goes back to "not submitted", and everyone using the demo is logged out
(setting the password again ends every open demo session). Since anyone can use it, the demo account:
- never counts in other students' numbers ("UGS students applying"; no sample student does; students.py);
- cannot upload or delete files;
- never sends anything to the AI: it shows the saved AI results of its sample student (`run_matching --sample`);
- sees only DEMO_COLLEGES (well-known colleges, not the organisation's whole list).
"""

import hashlib
import os
import re
import unicodedata

from django.contrib.auth.models import User
from django.core import signing

from sources.students import decrypt, email_fingerprint, normalise_email


# ---------------------------------------------------------------- sign-up

TOKEN_SALT = "ugs-student-signup"
TOKEN_MAX_AGE = 48 * 3600  # sign-up links work for 48 hours

# Ukrainian official transliteration (Cabinet of Ministers, 2010), simplified to lower case.
UK = {
    "а": "a", "б": "b", "в": "v", "г": "h", "ґ": "g", "д": "d", "е": "e", "є": "ie", "ж": "zh", "з": "z",
    "и": "y", "і": "i", "ї": "i", "й": "i", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p",
    "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh",
    "щ": "shch", "ь": "", "ю": "iu", "я": "ia", "'": "", "’": "",
    # Russian letters sometimes found in records
    "ё": "e", "ы": "y", "э": "e", "ъ": "",
}


def latin(text):
    text = "".join(UK.get(ch, ch) for ch in (text or "").lower())
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z]", "", text)


def make_username(first_name, last_name):
    """First letter of the first name + last name: McKayla Collins -> mcollins (mcollins2 if taken)."""
    base = (latin(first_name)[:1] + latin(last_name)) or "student"
    username, n = base, 1
    while User.objects.filter(username=username).exists():
        n += 1
        username = f"{base}{n}"
    return username


def split_name(full_name):
    parts = (full_name or "").split()
    if len(parts) < 2:
        return "", ""
    return parts[0], parts[-1]


def allowed_domains():
    return [d.strip().lower().lstrip("@") for d in os.environ.get("STUDENT_EMAIL_DOMAINS", "").split(",") if d.strip()]


def tester_emails():
    """Addresses outside STUDENT_EMAIL_DOMAINS that may still sign up, for testing (STUDENT_TESTER_EMAILS in .env,
    comma-separated). Their accounts are students with the cohort "tester": they never count in other students'
    numbers ("UGS students applying")."""
    return {normalise_email(e) for e in os.environ.get("STUDENT_TESTER_EMAILS", "").split(",") if e.strip()}


def is_tester(email):
    return normalise_email(email) in tester_emails()


def starts_over(email, student):
    """A tester's link always makes a fresh account: their tester account (cohort "tester") is deleted when the link
    is used, and they sign up again from the start. A student loaded by staff with a tester's address is never
    deleted (their link resets the password, as for anyone)."""
    return bool(student and student.cohort == "tester" and is_tester(email))


def find_student(email):
    """The Student whose stored email matches, else None."""
    from colleges.models import StudentIdentity

    identity = StudentIdentity.objects.filter(email_hash=email_fingerprint(email)).select_related("student").first()
    return identity.student if identity else None


def domain_allowed(email):
    """With STUDENT_EMAIL_DOMAINS set, only addresses in those domains may sign up (exact domain, no subdomains),
    and the tester addresses (STUDENT_TESTER_EMAILS)."""
    domains = allowed_domains()
    return not domains or normalise_email(email).rsplit("@", 1)[-1] in domains or is_tester(email)


def eligible(email):
    """(student or None, allowed). With STUDENT_EMAIL_DOMAINS set: any address in those domains, and only those
    (a loaded student is linked to their record). Without it: only students whose email UGS has loaded."""
    email = normalise_email(email)
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email) or not domain_allowed(email):
        return None, False
    student = find_student(email)
    if student:
        return student, True
    return None, bool(allowed_domains()) or is_tester(email)


def _password_state(student):
    """Changes when the student's password changes, so a used link stops working."""
    user = getattr(student, "user", None) if student else None
    return hashlib.sha256((user.password if user else "new").encode()).hexdigest()[:12]


def make_token(email, student):
    return signing.dumps({"e": normalise_email(email), "p": _password_state(student)}, salt=TOKEN_SALT)


def read_token(token):
    """(email, student) for a valid, unused, unexpired link; raises signing.BadSignature otherwise."""
    data = signing.loads(token, salt=TOKEN_SALT, max_age=TOKEN_MAX_AGE)
    student = find_student(data["e"])
    if data["p"] != _password_state(student):
        raise signing.BadSignature("link already used")
    return data["e"], student


def stored_name(student):
    identity = getattr(student, "identity", None)
    return decrypt(identity.name_encrypted) if identity else ""


# ---------------------------------------------------------------- the public demo

DEMO_USERNAME = "demo"
DEMO_PASSWORD = "ugs-demo-2026"
RESET_MINUTES = 10   # cron: */10 * * * *  (docs/deploy.md)
DEMO_STUDENT = "Solomiya Solomiya"   # the fictional sample student behind the login
# IPEDS UNITID: the 8 Ivy League colleges and 7 other well-known ones. Colleges missing from the database are skipped;
# if none of them is there, the demo sees every college.
DEMO_COLLEGES = {
    217156: "Brown", 190150: "Columbia", 190415: "Cornell", 182670: "Dartmouth", 166027: "Harvard",
    215062: "Penn", 186131: "Princeton", 130794: "Yale", 198419: "Duke", 166683: "MIT", 243744: "Stanford",
    144050: "UChicago", 110404: "Caltech", 147767: "Northwestern", 162928: "Johns Hopkins",
}


def is_demo(student):
    user = getattr(student, "user", None)
    return bool(user and user.username == DEMO_USERNAME)


def demo_college_ids():
    """The demo colleges that are in the database (empty if none is)."""
    from colleges.models import College

    return set(College.objects.filter(unitid__in=DEMO_COLLEGES).values_list("unitid", flat=True))


def visible_college_ids(student):
    """The colleges this student may see and choose: None = all of them; the demo sees only DEMO_COLLEGES."""
    if not is_demo(student):
        return None
    return demo_college_ids() or None
