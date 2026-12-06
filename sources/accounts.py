"""Student accounts: usernames, sign-up eligibility, one-time sign-up links, and the public demo login. No AI.

The public demo: one fictional sample student, with the password published in README.md. `create_sample_students`
gives this student (and only this one) a login. Each visitor who logs in with it gets their own copy of this student
and the demo's data (sources/demo_admin.py, decisions 83, 89): visitors never see each other's changes, and
the student in the real database stays as `create_sample_students --demo-only` left it. Since anyone can use it, the
demo account:
- never counts in other students' numbers ("UGS students applying"; no sample student does; students.py);
- cannot upload or delete files;
- never sends anything to the AI: it shows the saved AI results of its sample student (`run_matching --sample`);
- sees only DEMO_COLLEGES (well-known colleges, not the organisation's whole list).

The demo of the counselors' pages (decision 77): a staff login, DEMO_STAFF_USERNAME, also with a published password.
It sees the same pages as counselors, each visitor with their own copy of the demo's data
(sources/demo_admin.py): they can change anything there, and nothing reaches the real site or other visitors. It never
reaches the Django admin and never asks the AI.
"""

import hashlib
import logging
import os
import re
import time
import unicodedata

from django.contrib.auth.models import User
from django.core import signing

from sources.students import decrypt, email_fingerprint, normalise_email

log = logging.getLogger(__name__)

# ---------------------------------------------------------------- sign-up

TOKEN_SALT = "ugs-student-signup"
TOKEN_MAX_AGE = 48 * 3600  # sign-up links work for 48 hours

# Sign-up emails (decision 82; the numbers are Claude's proposals): a flood of requests must not send a flood of email
# from UGS's account (the student's inbox, the sending quota, and mail providers starting to treat it as spam).
EMAIL_GAP_SECONDS = 120          # one email per address every 2 minutes...
EMAILS_PER_ADDRESS_PER_DAY = 5   # ...and 5 in any 24 hours
EMAILS_PER_VISITOR_PER_HOUR = 20  # one visitor (IP address), whatever the addresses


def signup_email_allowed(email, ip):
    """True if a sign-up email to `email`, asked for from `ip`, may go now (and counts it). The counts live in the
    "throttle" cache (a file cache in data/, shared by the site's processes), keyed by a hash: never the address."""
    from django.core.cache import caches

    cache, now = caches["throttle"], time.time()
    address = f"signup-address-{email_fingerprint(email)}"
    visitor = f"signup-visitor-{hashlib.sha256((ip or '?').encode()).hexdigest()[:24]}"
    sent = [t for t in cache.get(address, []) if now - t < 24 * 3600]
    asked = [t for t in cache.get(visitor, []) if now - t < 3600]
    if sent and now - sent[-1] < EMAIL_GAP_SECONDS:
        return False   # a second click: the first email is on its way
    if len(sent) >= EMAILS_PER_ADDRESS_PER_DAY:
        log.error("Sign-up emails stopped for one address: %d sent in 24 hours", len(sent))
        return False
    if len(asked) >= EMAILS_PER_VISITOR_PER_HOUR:
        log.error("Sign-up emails stopped for one visitor: %d asked for in an hour", len(asked))
        return False
    cache.set(address, sent + [now], 24 * 3600)
    cache.set(visitor, asked + [now], 3600)
    return True


def client_ip(request):
    """The visitor's IP address. Behind the web server (the site listens on 127.0.0.1 only) it is the last entry of
    X-Forwarded-For: the one the web server wrote. Earlier entries come from the visitor and can be made up (Caddy
    drops them, nginx keeps them in front)."""
    ip = request.META.get("REMOTE_ADDR", "")
    if ip in ("127.0.0.1", "::1"):
        ip = request.META.get("HTTP_X_FORWARDED_FOR", ip).split(",")[-1].strip() or ip
    return ip



# ---------------------------------------------------------------- password guesses (decision 84)

# Wrong passwords at /login/ and /admin/login/ are counted in the "throttle" cache, by hashes. A limit per account
# alone would let anyone lock a student or a counselor out by guessing on purpose, so the account's limit is per
# visitor (IP address); many visitors guessing at one account only raise an alert. The numbers are Claude's proposals.
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_TRIES = 10                # wrong passwords for one account from one visitor in the window: then they wait
LOGIN_TRIES_PER_VISITOR = 50    # wrong passwords from one visitor, whatever the accounts
LOGIN_TRIES_ALERT = 30          # wrong passwords for one account from any visitors in the window: an alert


def _login_keys(request, username):
    name = hashlib.sha256((username or "").strip().lower().encode()).hexdigest()[:24]
    visitor = hashlib.sha256((client_ip(request) if request else "?").encode()).hexdigest()[:24]
    return f"login-{name}-{visitor}", f"login-visitor-{visitor}", f"login-account-{name}"


def _recent_tries(key):
    from django.core.cache import caches

    return [t for t in caches["throttle"].get(key, []) if time.time() - t < LOGIN_WINDOW_SECONDS]


def login_blocked(request, username):
    """True when this visitor has to wait before trying this account's password again."""
    pair, visitor, _ = _login_keys(request, username)
    return len(_recent_tries(pair)) >= LOGIN_TRIES or len(_recent_tries(visitor)) >= LOGIN_TRIES_PER_VISITOR


def login_failed(request, username):
    """Count a wrong password (not one refused while waiting, so trying again does not extend the wait)."""
    from django.core.cache import caches

    if login_blocked(request, username):
        return
    keys = _login_keys(request, username)
    for key in keys:
        caches["throttle"].set(key, _recent_tries(key) + [time.time()], LOGIN_WINDOW_SECONDS)
    if len(_recent_tries(keys[2])) == LOGIN_TRIES_ALERT:
        log.error("Password guessing: %d wrong passwords for one account in %d minutes", LOGIN_TRIES_ALERT,
                  LOGIN_WINDOW_SECONDS // 60)
    if len(_recent_tries(keys[1])) == LOGIN_TRIES_PER_VISITOR:
        log.error("Password guessing: %d wrong passwords from one visitor in %d minutes", LOGIN_TRIES_PER_VISITOR,
                  LOGIN_WINDOW_SECONDS // 60)


def login_succeeded(request, username):
    from django.core.cache import caches

    caches["throttle"].delete(_login_keys(request, username)[0])


class LoginLimit:
    """An authentication backend that checks no password: it stops the login (before Django's own backend looks at
    the password) while the visitor has to wait. Only `authenticate`, so sessions and permissions stay with Django's
    backend (settings.AUTHENTICATION_BACKENDS)."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        from django.core.exceptions import PermissionDenied

        if username and login_blocked(request, username):
            if request is not None:
                request.login_blocked = True   # the login page says why
            raise PermissionDenied
        return None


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
DEMO_STUDENT = "Solomiya Solomiya"   # the fictional sample student behind the login
# IPEDS UNITID: the 8 Ivy League colleges and 7 other well-known ones. Colleges missing from the database are skipped;
# if none of them is there, the demo sees every college.
DEMO_COLLEGES = {
    217156: "Brown", 190150: "Columbia", 190415: "Cornell", 182670: "Dartmouth", 166027: "Harvard",
    215062: "Penn", 186131: "Princeton", 130794: "Yale", 198419: "Duke", 166683: "MIT", 243744: "Stanford",
    144050: "UChicago", 110404: "Caltech", 147767: "Northwestern", 162928: "Johns Hopkins",
}


DEMO_STAFF_USERNAME = "demo-admin"
DEMO_STAFF_PASSWORD = "ugs-admin-demo-2026"


def is_demo(student):
    user = getattr(student, "user", None)
    return bool(user and user.username == DEMO_USERNAME)


def is_demo_login(user):
    """Either public demo (the student `demo` or the counselors' `demo-admin`): a private copy of the demo's data
    (sources/demo_admin.py, decisions 83, 89)."""
    return bool(user and user.is_authenticated and user.username in (DEMO_USERNAME, DEMO_STAFF_USERNAME))


def is_demo_staff(user):
    """The demo of the counselors' pages: read-only, fictional students, DEMO_COLLEGES only."""
    return bool(user and user.is_authenticated and user.username == DEMO_STAFF_USERNAME)


def demo_college_ids():
    """The demo colleges that are in the database (empty if none is)."""
    from colleges.models import College

    return set(College.objects.filter(unitid__in=DEMO_COLLEGES).values_list("unitid", flat=True))


def results_student(student):
    """Whose saved results a student sees: their own; for the public demo filled with another sample profile
    (sources/samples.py), that sample student's (the demo never asks the AI)."""
    key = is_demo(student) and (student.attributes or {}).get("demo_profile")
    if key:
        from colleges.models import Student

        source = Student.objects.filter(cohort="sample", attributes__demo_key=key).exclude(pk=student.pk).first()
        if source:
            return source
    return student


def visible_college_ids(student):
    """The colleges this student may see and choose: None = all of them; the demo sees DEMO_COLLEGES and, filled with
    a sample profile, the colleges on that profile's list and its best few suggestions beyond them (decisions 76-77)."""
    if not is_demo(student):
        return None
    ids = demo_college_ids()
    if not ids:
        return None
    source = results_student(student)
    if source != student:
        from sources import samples

        ids |= samples.demo_visible_ids(source)
    return ids
