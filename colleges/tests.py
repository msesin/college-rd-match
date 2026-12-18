"""End-to-end tests: sign-up, the application form, the AI matching (the model is replaced: no test calls the API),
the colleges screen, transcript autofill and the staff pages. Run: python manage.py test colleges"""

import contextlib
import os
import re
import time
import tempfile
from datetime import timedelta
from unittest import mock

from cryptography.fernet import Fernet
from django.contrib.auth.models import User
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from colleges.models import AIMatch, College, CollegeChoice, CollegeProfile, Student, StudentFile, StudentIdentity
from sources.students import email_fingerprint, encrypt

TMP = tempfile.mkdtemp()


class NeutralSettings:
    """Every test starts from neutral settings, whatever the laptop's .env says: no sign-up domain, real students'
    data not allowed to the AI, no Claude key, no Telegram alerts, and the fit engine's rules at their defaults (an
    empty folder, whatever the laptop's data/ holds). A test that needs any of them sets it itself. The demos have
    their own database (decisions 77, 83)."""

    databases = {"default", "demo"}

    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"STUDENT_EMAIL_DOMAINS": "", "STUDENT_TESTER_EMAILS": "",
                                               "ALLOW_STUDENT_DATA_TO_AI": "0", "CLAUDE_API_KEY": "", "CLAUDE_MODEL": "",
                                               "ALERT_BOT_TOKEN": "", "ALERT_CHAT_ID": ""})
        patcher.start()
        self.addCleanup(patcher.stop)
        from django.conf import settings

        rules = {} if settings.MATCHING_RULES_DIR != settings.DATA_DIR else {   # unless the test class sets its own
            "MATCHING_RULES_DIR": __import__("pathlib").Path(tempfile.mkdtemp())}
        engine = override_settings(**rules, DEMO_SESSIONS_DIR=tempfile.mkdtemp())
        engine.enable()
        self.addCleanup(engine.disable)
        from django.core.cache import caches
        caches["throttle"].clear()   # the sign-up email limits count per test
        super().setUp()


class TestCase(NeutralSettings, TestCase):
    pass


class TransactionTestCase(NeutralSettings, TransactionTestCase):
    """For the demos (decision 83): a visitor's copy of the demo's data is made from committed data only."""


# Passwords are generated for each test run: none is written in the repository (the demo's is in sources/accounts.py).
ADMIN_PASSWORD = "A1-" + __import__("secrets").token_urlsafe(16)
STUDENT_PASSWORD = "S1-" + __import__("secrets").token_urlsafe(16)
USAGE = {"input_tokens": 100, "output_tokens": 50, "cache_read_input_tokens": 0, "cache_creation_input_tokens": 0,
         "seconds": 1.0}


def fake_match(comment="A good fit for you.", calls=None, **kw):
    """A stand-in for the model in all of the fit engine's requests (colleges/test_ai_match_fit.fake_fit), with every
    comment reading "<comment> (<id>)"."""
    from colleges.test_ai_match_fit import fake_fit

    inner = fake_fit(calls=calls, **kw)

    def call(*args, **kwargs):
        answer, usage, model = inner(*args, **kwargs)
        if "comments" in answer:
            answer = {**answer, "comments": [{**c, "comment": f"{comment} ({c['id']})"} for c in answer["comments"]]}
        return answer, usage, model
    return call


@contextlib.contextmanager
def ai_on(call, allow="1"):
    """The AI is on (a fake key; the model replaced by `call`), and real students may be sent when allow is "1"."""
    with mock.patch.dict(os.environ, {"CLAUDE_API_KEY": "test-key", "ALLOW_STUDENT_DATA_TO_AI": allow}), \
            mock.patch("sources.claude.make_client"), \
            mock.patch("sources.claude.call", side_effect=call) as patched:
        yield patched


def make_colleges(n=20, base=100000):
    """n colleges with a vibe; UGS admitted a student to two in every three (i % 3 != 0)."""
    out = []
    for i in range(n):
        c = College.objects.create(unitid=base + i, name=f"College {i:02d}", list_name=f"C{i}", city="X", state="MA")
        CollegeProfile.objects.create(college=c, vibe=f"Looks for curious student number {i}.",
                                      ugs_admits={"2024": 0 if i % 3 == 0 else 1, "2025": 0})
        out.append(c)
    return out


def portal_settings():
    return override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}},
                             STUDENT_FILES_DIR=__import__("pathlib").Path(TMP), ALLOWED_HOSTS=["testserver"],
                             AI_MATCH_INLINE=True, COUNSELING_EMAIL="")


class PortalSetup:
    """Colleges, an admin and two students; helpers to sign up and fill in the form."""

    @classmethod
    def setUpClass(cls):
        os.environ["STUDENT_DATA_KEY"] = Fernet.generate_key().decode()
        super().setUpClass()

    def setUp(self):
        super().setUp()
        from colleges.test_ai_match_fit import add_facts

        self.colleges = make_colleges()
        add_facts(self.colleges)   # the fit engine checks them (college 7 offers only Music)
        self.admin = User.objects.create_user("admin1", password=ADMIN_PASSWORD, is_staff=True)
        self.student = self._student("McKayla Collins", "mckayla@example.com", gender="female", det_score=135)
        self.other = self._student("Ivan Petrenko", "ivan@example.com", gender="male")

    def _student(self, name, email, **fields):
        st = Student.objects.create(**fields)
        StudentIdentity.objects.create(student=st, name_encrypted=encrypt(name), email_encrypted=encrypt(email),
                                       email_hash=email_fingerprint(email))
        return st

    def _signup(self, email, password=STUDENT_PASSWORD):
        mail.outbox.clear()
        self.client.post("/register/", {"email": email})
        if not mail.outbox:
            return None
        link = re.search(r"http://testserver(/register/[^\s]+/)", mail.outbox[0].body).group(1)
        r = self.client.get(link)
        self.assertEqual(r.status_code, 200)
        r = self.client.post(link, {"password1": password, "password2": password})
        self.assertEqual(r.status_code, 302)
        return link

    def _complete_form(self, colleges, others=(), upload=True):
        data = {"action": "submit", "gender": "female", "school_name": "Lyceum No. 1, Kyiv", "det_score": "135",
                "sat_score": "1450", "major_1": "Economics", "curriculum": "no", "self_summary": "Curious and kind.",
                "academic_note": "Regional olympiad.", "activities": "Debate club.", "work_experience": "",
                "subject_grades": "Algebra: 11\nEconomics: 12\nHistory: 10"}
        for rank, c in enumerate(colleges, start=1):
            data[f"college_{rank}"] = str(c.unitid)
        for rank, name in enumerate(others, start=len(colleges) + 1):
            data[f"college_{rank}_other"] = name
        if upload:
            data["transcripts"] = SimpleUploadedFile("2024-2025.JPG", b"\xff\xd8 fake jpeg", content_type="image/jpeg")
        return data


@portal_settings()
class PortalFlowTest(PortalSetup, TestCase):
    # ------------------------------------------------------------ sign-up

    def test_new_account_sees_its_username(self):
        mail.outbox.clear()
        with mock.patch.dict(os.environ, {"STUDENT_EMAIL_DOMAINS": "ugs.example"}):   # anyone at the domain, no name yet
            self.client.post("/register/", {"email": "new.student@ugs.example"})
            body = mail.outbox[-1].body
            self._check_new_account(body)

    def _check_new_account(self, body):
        self.assertIn("This is your personal link. Never share it with anyone.", body)
        self.assertNotIn("Click the link below", body)
        link = re.search(r"http://testserver(/register/[^\s]+/)", body).group(1)
        self.assertContains(self.client.get(link), 'id="username-line"')
        r = self.client.get(link, {"preview": 1, "first": "Олена", "last": "Шевчук"})
        self.assertEqual(r.json(), {"username": "oshevchuk"})                    # as the account will get it
        self.assertEqual(self.client.get(link, {"preview": 1, "first": "Olena"}).json(), {"username": ""})
        r = self.client.post(link, {"first_name": "Олена", "last_name": "Шевчук", "password1": STUDENT_PASSWORD,
                                    "password2": STUDENT_PASSWORD})
        self.assertRedirects(r, "/portal/?welcome=1", fetch_redirect_response=False)
        self.assertContains(self.client.get("/portal/?welcome=1"), "Your username is <b>oshevchuk</b>")

    def test_the_app_hooks_stay_connected(self):
        """Decision 88: the hooks in colleges/apps.py are functions defined inside ready(). Connected with Django's
        default weak reference, they were garbage-collected on the server (DEBUG off) as soon as ready() returned, so
        demo logins, the password-guess limit and the Google Sheet updates silently did nothing. Each must be held by a
        strong reference."""
        import weakref

        from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
        from django.db.models.signals import post_delete, post_save

        ours = {"logged_in", "demo_logout", "wrong_password"} | {f"sheet_{kind}_{model}" for kind in ("save", "delete")
                for model in ("Student", "StudentIdentity", "CollegeChoice", "StudentFile", "AIMatch")}
        found = {}
        for signal in (user_logged_in, user_logged_out, user_login_failed, post_save, post_delete):
            for lookup_key, receiver, _, _ in signal.receivers:
                if lookup_key[0] in ours:
                    found[lookup_key[0]] = receiver
        self.assertEqual(set(found), ours)
        for uid, receiver in found.items():
            self.assertNotIsInstance(receiver, weakref.ReferenceType, f"{uid} is connected with a weak reference")

    def test_the_demo_page_gives_the_logins(self):
        """Decision 88: /demo/ (open to anyone, linked from the login page) gives both demo logins, written out, with a
        button that logs in as each."""
        from sources import accounts

        page = self.client.get("/demo/")
        self.assertEqual(page.status_code, 200)                                   # no login needed
        for text in (accounts.DEMO_USERNAME, accounts.DEMO_PASSWORD, accounts.DEMO_STAFF_USERNAME,
                     accounts.DEMO_STAFF_PASSWORD, "Open the student demo", "Open the counselors' demo"):
            self.assertContains(page, text)
        self.assertContains(self.client.get("/login/"), 'href="/demo/"')

    def test_signup_creates_username_and_links_student(self):
        link = self._signup("McKayla@Example.com")  # case-insensitive
        self.student.refresh_from_db()
        self.assertEqual(self.student.user.username, "mcollins")
        self.assertFalse(self.student.user.is_staff)
        self.assertEqual(self.student.user.email, "")  # email is not stored in plain text
        self.client.logout()
        self.assertEqual(self.client.get(link).status_code, 400)   # the link works only once

    def test_local_sign_up_link_printed_whole(self):
        import io

        out = io.StringIO()
        with override_settings(DEBUG=True), mock.patch.dict(os.environ, {"EMAIL_HOST": ""}), contextlib.redirect_stdout(out):
            self.client.post("/register/", {"email": "mckayla@example.com"})
        link = re.search(r"copy this one\):\s+(\S+)", out.getvalue()).group(1)
        self.assertNotIn("=\n", link)
        self.assertEqual(self.client.get(link.replace("http://testserver", "")).status_code, 200)   # it works
        out = io.StringIO()
        with override_settings(DEBUG=True), mock.patch.dict(os.environ, {"EMAIL_HOST": "smtp.example.org"}), \
                contextlib.redirect_stdout(out):
            self.client.post("/register/", {"email": "mckayla@example.com"})
        self.assertNotIn("copy this one", out.getvalue())                    # never with real email (the server)

    def test_unknown_email_gets_no_mail_and_same_page(self):
        r = self.client.post("/register/", {"email": "stranger@example.org"})
        self.assertContains(r, "Check your email")
        self.assertEqual(len(mail.outbox), 0)

    def test_domain_allowlist_creates_new_student(self):
        with mock.patch.dict(os.environ, {"STUDENT_EMAIL_DOMAINS": "ugs.example"}):
            mail.outbox.clear()
            self.client.post("/register/", {"email": "new@ugs.example"})
            link = re.search(r"http://testserver(/register/[^\s]+/)", mail.outbox[0].body).group(1)
            self.client.post(link, {"first_name": "Олена", "last_name": "Ковальчук",
                                    "password1": STUDENT_PASSWORD, "password2": STUDENT_PASSWORD})
            self.assertTrue(User.objects.filter(username="okovalchuk").exists())  # transliterated

    def test_only_the_organisation_domain_can_sign_up(self):
        with mock.patch.dict(os.environ, {"STUDENT_EMAIL_DOMAINS": "ugs.foundation"}):
            for email in ("mckayla@example.com",                 # loaded by staff, but outside the domain
                          "someone@gmail.com", "x@ugs.foundation.evil.com", "x@mail.ugs.foundation"):
                mail.outbox.clear()
                r = self.client.post("/register/", {"email": email})
                self.assertContains(r, "Only @ugs.foundation addresses can sign up", msg_prefix=email)
                self.assertEqual(len(mail.outbox), 0, email)
            self.assertContains(self.client.get("/register/"), "Enter your @ugs.foundation email address")
            mail.outbox.clear()
            self.client.post("/register/", {"email": "Anna.Shevchuk@UGS.Foundation"})   # any case
            link = re.search(r"http://testserver(/register/[^\s]+/)", mail.outbox[0].body).group(1)
            self.client.post(link, {"first_name": "Anna", "last_name": "Shevchuk",
                                    "password1": STUDENT_PASSWORD, "password2": STUDENT_PASSWORD})
            user = User.objects.get(username="ashevchuk")
            self.assertFalse(user.is_staff)                                # a student account, not staff
            self.assertTrue(Student.objects.filter(user=user).exists())
        mail.outbox.clear()                         # without the setting, only students loaded by staff
        self.client.post("/register/", {"email": "someone@ugs.foundation"})
        self.assertEqual(len(mail.outbox), 0)

    def test_a_tester_never_counts_for_others(self):
        from sources.students import applying_counts

        env = {"STUDENT_EMAIL_DOMAINS": "ugs.foundation", "STUDENT_TESTER_EMAILS": "My.Tester@gmail.com"}
        with mock.patch.dict(os.environ, env):
            mail.outbox.clear()
            r = self.client.post("/register/", {"email": "someone.else@gmail.com"})
            self.assertContains(r, "Only @ugs.foundation addresses can sign up")      # other addresses: still no
            self.client.post("/register/", {"email": "my.tester@GMAIL.com"})          # the tester, any case
            link = re.search(r"http://testserver(/register/[^\s]+/)", mail.outbox[0].body).group(1)
            self.client.post(link, {"first_name": "Test", "last_name": "Tester",
                                    "password1": STUDENT_PASSWORD, "password2": STUDENT_PASSWORD})
        st = Student.objects.get(user__username="ttester")
        self.assertEqual(st.cohort, "tester")
        self.client.post("/portal/", self._complete_form(self.colleges[:12]))
        self.client.post("/portal/lock/", {"action": "lock"})
        st.refresh_from_db()
        self.assertTrue(st.submitted_at and st.choices_locked_at)                   # the whole journey works
        self.assertEqual(applying_counts(), ({}, {}))                               # but never counts for others

    def test_a_tester_link_starts_over_with_a_fresh_account(self):
        env = {"STUDENT_EMAIL_DOMAINS": "ugs.foundation", "STUDENT_TESTER_EMAILS": "my.tester@gmail.com"}

        def sign_up(first):
            from django.core.cache import caches
            mail.outbox.clear()
            caches["throttle"].clear()                                           # a new link later (not within 2 min)
            self.client.logout()
            self.client.post("/register/", {"email": "my.tester@gmail.com"})
            self.assertIn("Welcome", mail.outbox[0].body)                        # always a new account, never a reset
            link = re.search(r"http://testserver(/register/[^\s]+/)", mail.outbox[0].body).group(1)
            self.client.post(link, {"first_name": first, "last_name": "Tester",
                                    "password1": STUDENT_PASSWORD, "password2": STUDENT_PASSWORD})
            return link

        with mock.patch.dict(os.environ, env):
            sign_up("Test")
            old = Student.objects.get(user__username="ttester")
            self.client.post("/portal/", self._complete_form(self.colleges[:12]))
            used = sign_up("Anna")
        self.assertFalse(Student.objects.filter(pk=old.pk).exists())               # the first account is gone
        self.assertFalse(User.objects.filter(username="ttester").exists())
        new = Student.objects.get(user__username="atester")
        self.assertEqual((new.cohort, new.submitted_at, new.choices.count()), ("tester", None, 0))
        self.client.logout()
        self.assertEqual(self.client.get(used).status_code, 400)                   # a link works once
        self.other.identity.email_hash = email_fingerprint("my.tester@gmail.com")  # a loaded student: never deleted
        self.other.identity.save()
        with mock.patch.dict(os.environ, env):
            self.assertFalse(__import__("sources.accounts").accounts.starts_over("my.tester@gmail.com", self.other))

    # ------------------------------------------------------------ what a student may open

    def test_student_sees_only_portal_and_own_data(self):
        self._signup("mckayla@example.com")
        for path in ["/", "/students/", "/match/", "/ugs-results/", f"/students/{self.other.code}/"]:
            self.assertRedirects(self.client.get(path), "/portal/", fetch_redirect_response=False)
        f = StudentFile.objects.create(student=self.other, file_path=f"{self.other.code}/x.png", original_name="x.png")
        self.assertEqual(self.client.get(f"/portal/files/{f.pk}/").status_code, 404)
        r = self.client.get("/portal/")
        self.assertContains(r, "McKayla Collins")
        self.assertNotContains(r, "Ivan Petrenko")
        self.assertRedirects(self.client.get("/portal/colleges/"), "/portal/", fetch_redirect_response=False)  # not yet

    def test_the_old_engine_pages_are_gone(self):
        self.client.force_login(self.admin)
        for path in ("/weights/", "/record/1/"):
            self.assertEqual(self.client.get(path).status_code, 404, path)
        for path in ("/match/majors/", "/programs/", "/programs/list/"):                # back, read-only (decision 77)
            self.assertEqual(self.client.get(path).status_code, 200, path)
        page = self.client.get("/").content.decode()
        for gone in ("UGS students / year", "Full rides", "Top 3 programs", "SAT median"):
            self.assertNotIn(gone, page)
        for back in ("AP/IB preference", "Olympiads", "HubSpot notes", "HubSpot check"):
            self.assertIn(back, page)                                            # for counselors, not for the AI
        self.assertIn('href="/ugs-results/"', page)
        self.assertIn('href="/programs/"', page)
        self.assertIn(">Vibe<", page)
        self.assertIn("UGS students applying", page)
        nav = re.search(r"<nav>(.*?)</nav>", page, re.S).group(1)
        self.assertEqual(re.findall(r">([^<]+)</a>", nav), ["Colleges", "Students", "Match"])
        self.client.logout()
        self._signup("mckayla@example.com")
        for path in ("/portal/matches/", "/portal/about/weights/", "/portal/reopen/"):
            self.assertEqual(self.client.get(path).status_code, 404, path)

    # ------------------------------------------------------------ the application form

    def test_submit_requires_complete_form(self):
        self._signup("mckayla@example.com")
        r = self.client.post("/portal/", {"action": "submit", "gender": ""})
        self.assertContains(r, "Please choose your gender")
        self.assertContains(r, "Please choose at least 12 colleges")
        self.assertNotContains(r, "Please upload your transcript")             # a transcript is optional
        self.assertContains(r, "How your application is read.")                 # the note on the AI
        self.assertContains(r, "never used to train")
        self.assertNotContains(r, "My colleges")                                 # no colleges tab before submitting
        self.student.refresh_from_db()
        self.assertIsNone(self.student.submitted_at)
        self.assertContains(self.client.get("/portal/"), '<option value="male">Male</option>')   # gender, not pronouns

    def test_other_college_typed_in(self):
        self._signup("mckayla@example.com")
        page = self.client.get("/portal/").content.decode()
        self.assertEqual(page.count('<option value="other">Other (a college not in this list)</option>'), 20)   # last in every list
        data = self._complete_form(self.colleges[:11], others=["Rose-Hulman  Institute of Technology", "college 11"])
        r = self.client.post("/portal/", data)
        self.assertRedirects(r, "/portal/colleges/?submitted=1", fetch_redirect_response=False)
        choices = list(self.student.choices.order_by("rank"))
        self.assertEqual(len(choices), 13)
        self.assertEqual((choices[11].college_id, choices[11].other_name), (None, "Rose-Hulman Institute of Technology"))
        self.assertEqual(choices[12].college_id, 100011)                        # typed, but on the list: that college
        page = self.client.get("/portal/").content.decode()
        self.assertIn('value="Rose-Hulman Institute of Technology"', page)
        self.assertIn('<option value="other" selected>', page)
        self.assertIn("Rose-Hulman Institute of Technology <span class=\"muted\">(typed in)</span>", page)
        data = self._complete_form(self.colleges[:11], others=["Rice", "rice"])   # the same name twice
        data["major_1"] = "History"
        self.assertContains(self.client.post("/portal/", data), "Each college can be on your list only once")

    def test_semester_grades_and_weighted_gpa_on_the_form(self):
        self._signup("mckayla@example.com")
        page = self.client.get("/portal/").content.decode()
        self.assertIn('data-grades="1"', page)                                     # shown as a semester grid
        self.assertIn("Weighted GPA, or your school&#x27;s own GPA", page)
        data = self._complete_form(self.colleges[:12])
        data.update({"gpa": "4.6", "gpa_weighted": "7.2", "gpa_weighted_scale": "5.0"})
        r = self.client.post("/portal/", data)
        self.assertContains(r, "An unweighted GPA is at most 4.0")
        self.assertContains(r, "far above its scale")
        data = self._complete_form(self.colleges[:12])
        data.update({"subject_grades": "Algebra: 10 / 11\nEconomics: 12 / 12 / 12", "gpa": "", "gpa_weighted": "4.6",
                     "gpa_weighted_scale": "5.0"})
        self.client.post("/portal/", data)
        self.student.refresh_from_db()
        self.assertEqual(self.student.subject_grades, {"Algebra": {"s1": 10, "s2": 11},
                                                       "Economics": {"s1": 12, "s2": 12, "year": 12}})
        self.assertEqual((float(self.student.gpa), float(self.student.gpa_weighted)), (3.8, 4.6))  # 11.4 / 12 x 4

    def test_school_gpa_above_its_scale_and_no_transcript(self):
        self._signup("mckayla@example.com")
        data = self._complete_form(self.colleges[:12], upload=False)
        data.update({"curriculum": "ap", "det_score": "", "gpa_weighted": "100.8", "gpa_weighted_scale": "100",
                     "subject_grades": "Chemistry [Honors]: 97 / 98\nEnglish: 95 / 96"})
        r = self.client.post("/portal/", data)
        self.assertRedirects(r, "/portal/colleges/?submitted=1", fetch_redirect_response=False)
        self.student.refresh_from_db()
        self.assertEqual((float(self.student.gpa_weighted), float(self.student.gpa_weighted_scale)), (100.8, 100))
        self.assertFalse(self.student.files.exists())
        self.assertEqual(self.student.subject_grades["Chemistry"], {"level": "Honors", "s1": 97, "s2": 98})

    # ------------------------------------------------------------ the AI and the colleges screen

    def test_full_flow_with_the_ai(self):
        from colleges.views_portal import colleges_context
        from sources.students import applying_counts

        self._signup("mckayla@example.com")
        calls = []
        with ai_on(fake_match(calls=calls)):
            r = self.client.post("/portal/", self._complete_form(self.colleges[:12], others=["Rose-Hulman"]))
        self.assertRedirects(r, "/portal/colleges/?submitted=1", fetch_redirect_response=False)
        match = AIMatch.objects.get(student=self.student)
        self.assertEqual((match.status, match.reason, match.engine, match.academic_level),
                         ("done", "submit", "fit", "solid_academically"))
        self.assertEqual(match.ratings.count(), 21)                              # 20 on the list, 1 typed in
        self.assertTrue(calls)
        self.assertTrue(any("| Rose-Hulman" in c["user"] for c in calls))

        page = self.client.get("/portal/colleges/?submitted=1").content.decode()
        self.assertIn("Thank you! Your application is submitted.", page)
        self.assertIn("Comments on the fit", page)
        self.assertNotIn("ikelihood", re.sub(r"<script.*?</script>", "", page, flags=re.S))
        self.assertIn("UGS students applying", page)
        self.assertIn('<span class="lk low">Not advised</span>', page)         # College 07 offers only Music
        self.assertIn("A good fit for you. (c100000)", page)
        self.assertIn("Your application at a glance", page)                    # the overview, written once
        self.assertIn("Your economics olympiad stands out.", page)
        self.assertIn("Lock in your choices", page)
        ctx = colleges_context(self.student)
        self.assertEqual([x["name"] for x in ctx["mine"]][-1], "Rose-Hulman")
        # Consider these: the colleges not on the list, best fit first; colleges with no UGS admit in the last 4
        # years (12, 15, 18) out of the first 10 places (after the others, as there are only 8)
        names = [x["name"] for x in ctx["consider"]]
        self.assertEqual(sorted(names), [f"College {i}" for i in range(12, 20)])
        self.assertEqual(sorted(names[-3:]), ["College 12", "College 15", "College 18"])
        self.assertNotIn("More colleges", page)

        # move colleges between the two, with the tables drawn again in the answer
        json = {"HTTP_ACCEPT": "application/json"}
        r = self.client.post("/portal/list/", {"action": "add", "college": "100019"}, **json)
        self.assertTrue(r.json()["ok"])
        self.assertEqual(self.student.choices.get(college_id=100019).rank, 14)  # added at the end
        self.assertNotIn("College 19", r.json()["html"].split("Consider these")[1])
        self.assertEqual(len(colleges_context(self.student)["consider"]), 7)    # 7 left: Consider these never refills
        self.client.post("/portal/list/", {"action": "remove", "college": "100019"}, **json)
        self.assertIn("College 19", [x["name"] for x in colleges_context(self.student)["consider"]])   # back
        r = self.client.post("/portal/list/", {"action": "remove", "other": "Rose-Hulman"}, **json)
        self.assertFalse(self.student.choices.filter(other_name="Rose-Hulman").exists())
        self.assertNotIn("Rose-Hulman", r.json()["html"])                        # never suggested: not there either
        self.client.post("/portal/list/", {"action": "add", "other": "rose-hulman"}, **json)
        self.assertTrue(self.student.choices.filter(other_name="Rose-Hulman").exists())   # and back
        r = self.client.post("/portal/list/", {"action": "add", "other": "Made Up College"}, **json)
        self.assertIn("Add new colleges in your application", r.json()["error"])
        self.assertEqual(AIMatch.objects.count(), 1)                              # moving never asks the AI again

        # lock in: counselors see the student applying; while locked, nothing moves
        with override_settings(COUNSELING_EMAIL="counseling@ugs.example"):
            mail.outbox.clear()
            r = self.client.post("/portal/lock/", {"action": "lock"}, **json)
        self.assertIn("Locked in on", r.json()["html"])
        self.assertEqual(mail.outbox[0].to, ["counseling@ugs.example"])
        self.assertIn("Rose-Hulman (typed in)", mail.outbox[0].body)
        self.assertNotIn("McKayla", mail.outbox[0].body)                         # code and username, no name
        by_college, by_name = applying_counts()
        self.assertEqual((by_college[100011], by_name["rose hulman"]), (1, 1))
        r = self.client.post("/portal/list/", {"action": "remove", "college": "100011"}, **json)
        self.assertIn("locked in", r.json()["error"])
        page = self.client.get("/portal/").content.decode()
        self.assertIn("Your choices are locked in", page)
        self.assertNotIn('name="college_1"', page)                                # the list is not editable there
        self.client.post("/portal/lock/", {"action": "unlock"})
        self.assertEqual(applying_counts(), ({}, {}))

        # counselors
        self.client.post("/portal/lock/", {"action": "lock"})
        self.client.logout()
        self.client.force_login(self.admin)
        self.assertRegex(self.client.get("/").content.decode(), r'<span class="nowrap"><b>1</b>')
        students = self.client.get("/students/").content.decode()
        self.assertIn('>Applicant</span><span class="badge l2" title="Locked in', students)
        self.assertRegex(students, r'data-kind="applicant" data-journey="locked" data-unresolved="" data-submitted="20\d\d-')   # filters, sort
        Student.objects.filter(pk=self.student.pk).update(cohort="beta")             # an account from the beta
        students = self.client.get("/students/").content.decode()
        self.assertIn('class="badge beta" title="Signed up during the beta', students)   # light blue
        self.assertIn(">Beta tester</span>", students)
        self.assertNotIn(">Locked in</span>", students.split("<tbody>")[1])     # the rows, not the explanation
        self.assertIn('data-kind="beta"', students)                                # for the filters
        self.assertEqual(applying_counts(), ({}, {}))                              # their list never counts
        # "Hide beta testers": on the Students tab, and in the Match tab's list (unless asked for by a link)
        self.assertIn(f'<option value="{self.student.code}"', self.client.get("/match/").content.decode())
        self.assertEqual(self.client.post("/students/hide-beta/", {"hide": "1"}).json(), {"hide_beta": True})
        self.assertIn('id="hide-beta" checked', self.client.get("/students/").content.decode())
        self.assertNotIn(f'<option value="{self.student.code}"', self.client.get("/match/").content.decode())
        self.assertIn(f'<option value="{self.student.code}"',
                      self.client.get(f"/match/?student={self.student.code}").content.decode())
        self.client.post("/students/hide-beta/", {"hide": "0"})
        self.assertIn(f'<option value="{self.student.code}"', self.client.get("/match/").content.decode())
        Student.objects.filter(pk=self.student.pk).update(cohort="")
        self.assertIn("Solid academically", students)
        page = self.client.get(f"/match/?student={self.student.code}").content.decode()
        self.assertIn("Ukrainian transcript with every grade 10 or higher.", page)
        self.assertIn("What was sent about the student", page)
        self.assertIn("), as the student sees them</h3>", page)
        self.assertIn("Every college, best fit first (21)", page)
        self.assertIn('data-col="2">↓</button>', page)                           # sorted by fit at first
        self.assertNotIn("McKayla", re.search(r"<pre>(.*?)</pre>", page, re.S).group(1))   # never the name

    def test_the_cost_follows_the_model(self):
        from sources import claude

        usage = {"input_tokens": 1000, "output_tokens": 1000}
        self.assertAlmostEqual(claude.cost(usage, "claude-sonnet-5-5"), 20 * claude.cost(usage))
        self.assertEqual(claude.cost(usage, "unknown-model"), claude.cost(usage))     # Haiku's prices by default

    def test_only_the_last_four_years_of_ugs_results_count(self):
        from sources import ai_common

        self.assertEqual(ai_common.recent_admits({"2018": 5, "2021": 2, "2022": 0, "2023": 0, "2024": 0, "2025": 0}), 0)
        self.assertEqual(ai_common.recent_admits({"2018": 0, "2022": 1, "2025": 0}), 1)
        self.assertLessEqual(len(ai_common.limit_words(" ".join(["w"] * 150)).split()), 100)
        # the team's rule: no college without a UGS admit in the first 10 places; they keep their order after them
        order, moved = ai_common.top_ten_rule(list(range(14)), lambda k: k not in (0, 3))
        self.assertEqual((order[:10], order[10:12], moved), ([1, 2, 4, 5, 6, 7, 8, 9, 10, 11], [0, 3], [0, 3]))

    def test_real_students_are_sent_only_when_allowed(self):
        self._signup("mckayla@example.com")
        with ai_on(fake_match(), allow="0") as model:
            self.client.post("/portal/", self._complete_form(self.colleges[:12]))
            page = self.client.get("/portal/colleges/").content.decode()
        model.assert_not_called()
        self.assertEqual(AIMatch.objects.count(), 0)
        self.assertIn("once UGS college counseling turns on the AI review", page)
        with ai_on(fake_match(), allow="1") as model:                            # turned on later: on the next visit
            page = self.client.get("/portal/colleges/").content.decode()
        self.assertTrue(model.called)
        self.assertEqual(AIMatch.objects.get().reason, "page")
        self.assertIn("A good fit for you.", page)
        with ai_on(fake_match(), allow="1") as model:                            # nothing changed: not again
            self.client.get("/portal/colleges/")
        model.assert_not_called()

    def test_updates_three_times_a_day(self):
        self._signup("mckayla@example.com")
        with ai_on(fake_match()):
            self.client.post("/portal/", self._complete_form(self.colleges[:12]))
            page = self.client.get("/portal/").content.decode()
            self.assertIn("Update my application", page)
            self.assertIn("3 of 3 updates left today", page)
            self.assertNotIn("Save changes and finish later", page)
            r = self.client.post("/portal/", {**FormValues(page).data, "action": "submit"})   # nothing changed
            self.assertRedirects(r, "/portal/?saved=unchanged", fetch_redirect_response=False)
            self.assertEqual(AIMatch.objects.count(), 1)
            for i, major in enumerate(("History", "Physics", "Biology"), start=1):
                data = {**self._complete_form(self.colleges[:2], upload=False), "major_1": major}  # 1 college is enough
                r = self.client.post("/portal/", data)
                self.assertRedirects(r, "/portal/colleges/?updated=1", fetch_redirect_response=False)
                self.assertEqual(AIMatch.objects.filter(student=self.student, status="done").count(), 1 + i)
            r = self.client.post("/portal/", {**self._complete_form(self.colleges[:2], upload=False), "major_1": "Chemistry"})
            self.assertContains(r, "You have updated your application 3 times in the last 24 hours")
            self.assertContains(r, "You have used your 3 updates for today")
        self.student.refresh_from_db()
        self.assertEqual((self.student.major_1, self.student.choices.count()), ("Biology", 2))
        day_ago = (timezone.now() - timedelta(hours=24, minutes=1)).isoformat()
        self.student.attributes = {**self.student.attributes, "updates": [day_ago] * 3}
        self.student.save()
        with ai_on(fake_match()):
            r = self.client.post("/portal/", {**self._complete_form(self.colleges[:2], upload=False), "major_1": "Chemistry"})
        self.assertRedirects(r, "/portal/colleges/?updated=1", fetch_redirect_response=False)

    def test_a_failed_run_can_be_tried_again(self):
        self._signup("mckayla@example.com")
        with ai_on(mock.Mock(side_effect=RuntimeError("the API is down"))), self.assertLogs("sources.ai_match_fit", "ERROR"):
            self.client.post("/portal/", self._complete_form(self.colleges[:12]))
        match = AIMatch.objects.get()
        self.assertEqual(match.status, "failed")
        self.assertIn("the API is down", match.error)
        with ai_on(fake_match()) as model:
            page = self.client.get("/portal/colleges/").content.decode()
            model.assert_not_called()                                            # not again by itself
            self.assertIn("We could not prepare your results this time", page)
            self.assertIn("Try again", page)
            self.client.post("/portal/colleges/retry/")
        self.assertEqual(AIMatch.objects.filter(status="done", reason="retry").count(), 1)
        self.assertIn("A good fit for you.", self.client.get("/portal/colleges/").content.decode())

    def test_staff_can_run_it_again(self):
        self._signup("mckayla@example.com")
        with ai_on(fake_match()):
            self.client.post("/portal/", self._complete_form(self.colleges[:12]))
        self.client.logout()
        self.client.force_login(self.admin)
        with ai_on(fake_match(comment="Run by staff.")):
            r = self.client.post(f"/match/{self.student.code}/run/")
        self.assertRedirects(r, f"/match/?student={self.student.code}", fetch_redirect_response=False)
        self.assertContains(self.client.get(f"/match/?student={self.student.code}"), "Run by staff.")

    def test_login_lands_on_colleges_after_submitting(self):
        r = self.client.post("/login/", {"username": "admin1", "password": ADMIN_PASSWORD})
        self.assertRedirects(r, "/", fetch_redirect_response=False)
        self.assertRedirects(self.client.get("/portal/"), "/", fetch_redirect_response=False)   # staff stay out
        self.client.logout()
        self._signup("mckayla@example.com")
        self.assertRedirects(self.client.get("/"), "/portal/", fetch_redirect_response=False)
        self.client.post("/portal/", self._complete_form(self.colleges[:12]))
        self.assertRedirects(self.client.get("/"), "/portal/colleges/", fetch_redirect_response=False)
        self.assertContains(self.client.get("/portal/colleges/"), ">My application</a>")

    def test_delete_student_removes_everything(self):
        self._signup("mckayla@example.com")
        with ai_on(fake_match()):
            self.client.post("/portal/", self._complete_form(self.colleges[:12]))
        self.student.refresh_from_db()
        folder = __import__("pathlib").Path(TMP) / self.student.code
        self.assertTrue(folder.exists())
        username = self.student.user.username
        # a student cannot delete anyone
        self.assertRedirects(self.client.post(f"/students/{self.other.code}/delete/"), "/portal/colleges/",
                             fetch_redirect_response=False)
        self.client.logout()
        self.client.force_login(self.admin)
        self.client.post(f"/students/{self.student.code}/delete/")
        self.assertFalse(Student.objects.filter(pk=self.student.pk).exists())
        self.assertFalse(User.objects.filter(username=username).exists())
        self.assertFalse(folder.exists())
        self.assertEqual((CollegeChoice.objects.count(), AIMatch.objects.count()), (0, 0))
        self.assertTrue(User.objects.filter(username="admin1").exists())

    def _login_other(self):
        """The application page of an ordinary student."""
        self.client.logout()
        self._signup("mckayla@example.com")
        return self.client.get("/portal/").content.decode()


@portal_settings()
class DemoTest(PortalSetup, TransactionTestCase):
    """The two public demos: each visitor works on their own copy of the demo's data, theirs until they press "Start
    over", log out or leave it unused for a week (decisions 83, 89)."""

    @contextlib.contextmanager
    def visitor(self, client=None):
        """Read what a demo visitor sees: their own copy of the demo's data."""
        from sources import demo_admin

        with demo_admin.active(demo_admin._alias((client or self.client).session["demo_db"])):
            yield

    # ------------------------------------------------------------ the public demo

    def test_public_demo_login(self):
        from django.core.management import call_command
        from django.test import Client

        from sources import accounts, ai_match_fit, demo_admin
        from sources.students import applying_counts

        for unitid, name in accounts.DEMO_COLLEGES.items():
            c = College.objects.create(unitid=unitid, name=name, city="X", state="MA")
            CollegeProfile.objects.create(college=c, vibe=f"{name} looks for curious students.")
        call_command("create_sample_students", stdout=open(os.devnull, "w"))
        logins = list(Student.objects.filter(cohort="sample", user__isnull=False).values_list("user__username", flat=True))
        self.assertEqual(logins, [accounts.DEMO_USERNAME])                              # one login only
        self.assertIn(accounts.DEMO_PASSWORD, open(__import__("pathlib").Path(__file__).parents[1] / "README.md").read())
        st = Student.objects.get(user__username=accounts.DEMO_USERNAME)
        self.assertEqual(st.gender, "female")
        with ai_on(fake_match()):
            ai_match_fit.run(ai_match_fit.create(st, "command").pk)                          # what run_matching --sample does
        self.assertTrue(self.client.login(username=accounts.DEMO_USERNAME, password=accounts.DEMO_PASSWORD))
        page = self.client.get("/portal/").content.decode()
        self.assertIn("Demo account.", page)
        self.assertIn("Start over", page)
        self.assertNotIn("Time left", page)                                          # no time limit (decision 89)
        self.assertNotIn('name="transcripts"', page)                                 # no upload field
        transcript = st.files.get()
        self.client.post(f"/portal/files/{transcript.pk}/delete/")
        with self.visitor():
            self.assertTrue(StudentFile.objects.filter(pk=transcript.pk).exists())   # cannot delete the transcript

        # a visitor submits: the AI is never asked for the demo; it shows its saved results
        data = FormValues(page).data
        with ai_on(fake_match()) as model:
            r = self.client.post("/portal/", {**data, "major_1": "Astronomy", "action": "submit"})
            self.assertRedirects(r, "/portal/colleges/?submitted=1", fetch_redirect_response=False)
            self.assertIn("A good fit for you.", self.client.get("/portal/colleges/").content.decode())
            model.assert_not_called()
        self.client.post("/portal/lock/", {"action": "lock"})
        with self.visitor():
            mine = Student.objects.get(pk=st.pk)
            self.assertEqual((mine.major_1, mine.submitted_at is not None, mine.choices_locked_at is not None),
                             ("Astronomy", True, True))
            self.assertEqual(applying_counts(), ({}, {}))                            # never counts for others
        st.refresh_from_db()
        self.assertEqual((st.major_1 != "Astronomy", st.submitted_at, st.choices_locked_at), (True, None, None))
        self.assertEqual(applying_counts(), ({}, {}))

        # a second visitor, a little later: a fresh demo of their own; neither sees the other's changes
        other = Client()
        self.assertTrue(other.login(username=accounts.DEMO_USERNAME, password=accounts.DEMO_PASSWORD))
        self.assertNotIn("Astronomy", other.get("/portal/").content.decode())
        self.assertNotEqual(other.session["demo_db"], self.client.session["demo_db"])
        self.assertRedirects(other.get("/portal/colleges/"), "/portal/", fetch_redirect_response=False)
        other.post("/portal/", {**data, "major_1": "Geology", "action": "save"})
        self.assertIn("Astronomy", self.client.get("/portal/").content.decode())
        self.assertNotIn("Geology", self.client.get("/portal/").content.decode())

        # the cron job refreshes the demo's data without logging anyone out
        call_command("create_sample_students", demo_only=True, stdout=open(os.devnull, "w"))
        self.assertIn("Astronomy", self.client.get("/portal/").content.decode())

        # no time limit: hours later the first visitor's changes are still there
        mine = demo_admin.sessions_dir() / self.client.session["demo_db"]
        with mock.patch("sources.demo_admin.time.time", return_value=time.time() + 6 * 3600):
            self.assertIn("Astronomy", self.client.get("/portal/").content.decode())

        # "Start over": their copy goes and the next page starts from a fresh one; they stay logged in
        self.assertRedirects(self.client.post("/demo/reset/"), "/portal/", fetch_redirect_response=False)
        self.assertFalse(mine.exists())
        self.assertNotIn("Astronomy", self.client.get("/portal/").content.decode())
        self.assertIn("Geology", other.get("/portal/").content.decode())             # the other visitor's stays

        # a copy unused for a week is cleared; its visitor, if they come back, simply gets a fresh one
        theirs = demo_admin.sessions_dir() / other.session["demo_db"]
        week = time.time() - 8 * 86400
        os.utime(theirs, (week, week))
        self.assertEqual(demo_admin.cleanup(), 1)
        self.assertFalse(theirs.exists())
        self.assertNotIn("Geology", other.get("/portal/").content.decode())
        # ...and so does a copy made before a migration (its tables may differ)
        session = other.session
        session["demo_schema"] = "0001_initial"
        session.save()
        before = other.session["demo_db"]
        self.assertEqual(other.get("/portal/").status_code, 200)
        self.assertNotEqual(other.session["demo_db"], before)
        self.assertFalse((demo_admin.sessions_dir() / before).exists())

        other.post("/logout/")                                                       # logging out deletes the copy
        self.client.post("/logout/")
        self.assertEqual(list(demo_admin.sessions_dir().glob("*.sqlite3")), [])

        call_command("create_sample_students", logins=STUDENT_PASSWORD, stdout=open(os.devnull, "w"))
        self.assertTrue(self.client.login(username="amelnyk", password=STUDENT_PASSWORD))   # --logins, for local tests
        andrii = Student.objects.get(user__username="amelnyk")
        self.assertEqual(andrii.choices.filter(college__isnull=True).get().other_name, "University of Notre Dame")
        call_command("create_sample_students", stdout=open(os.devnull, "w"))
        self.assertFalse(User.objects.filter(username="amelnyk").exists())          # gone without --logins

    def test_the_demo_holds_a_limited_number_of_visitors(self):
        """Decisions 84, 89: each demo visitor's copy of the demo's data takes about 4 MB, and anyone has the password,
        so the copies are capped. When all are taken, the copy unused the longest makes room if nobody has used it for
        an hour; otherwise the visitor is told the demo is busy, and an alert goes out."""
        from django.core.management import call_command
        from django.test import Client

        from sources import accounts, demo_admin

        call_command("create_sample_students", stdout=open(os.devnull, "w"))
        visitors = [Client() for _ in range(4)]
        for c in visitors:
            c.login(username=accounts.DEMO_STAFF_USERNAME, password=accounts.DEMO_STAFF_PASSWORD)
        with mock.patch("sources.demo_admin.MAX_SESSIONS", 2), self.assertLogs("sources.demo_admin", "ERROR") as logged:
            self.assertEqual(visitors[0].get("/").status_code, 200)
            self.assertEqual(visitors[1].get("/").status_code, 200)
            self.assertRedirects(visitors[2].get("/"), "/login/?demo_busy=1", fetch_redirect_response=False)
            self.assertEqual(len(list(demo_admin.sessions_dir().glob("*.sqlite3"))), 2)
            first = demo_admin.sessions_dir() / visitors[0].session["demo_db"]
            hours_ago = time.time() - 2 * 3600
            os.utime(first, (hours_ago, hours_ago))                                  # the first visitor left
            self.assertEqual(visitors[3].get("/").status_code, 200)                  # their copy makes room
            self.assertFalse(first.exists())
        self.assertIn("The demo is full", logged.output[0])
        self.assertContains(self.client.get("/login/?demo_busy=1"), "The demo is busy right now")

    def test_the_tour_is_offered_after_each_demo_login(self):
        """Decision 90: the guided tour's welcome pops up on the first page after every demo login, once."""
        from django.core.management import call_command

        from sources import accounts

        call_command("create_sample_students", stdout=open(os.devnull, "w"))
        for _ in range(2):
            self.client.login(username=accounts.DEMO_STAFF_USERNAME, password=accounts.DEMO_STAFF_PASSWORD)
            self.assertContains(self.client.get("/"), 'data-offer="1"')
            self.assertContains(self.client.get("/students/"), 'data-offer=""')
            self.assertRegex(self.client.get("/").content.decode(), r"tour\.js\?v=\d+")   # a changed file loads at once
            self.client.post("/logout/")

    def test_the_demo_switches_roles(self):
        """Decision 94: a button in each demo's banner switches to the other demo. Each keeps its own copy, so switching
        back returns to where the visitor was; the tour is offered the first time in each; logging out clears both."""
        from django.core.management import call_command

        from sources import accounts, demo_admin

        call_command("create_sample_students", stdout=open(os.devnull, "w"))
        self.client.login(username=accounts.DEMO_USERNAME, password=accounts.DEMO_PASSWORD)
        page = self.client.get("/portal/").content.decode()
        self.assertIn("Switch to the counselors", page)
        student_copy = self.client.session["demo_db"]
        self.client.post("/portal/", {**FormValues(page).data, "major_1": "Astronomy", "action": "save"})

        self.assertRedirects(self.client.post("/demo/switch/"), "/", fetch_redirect_response=False)
        self.assertEqual(self.client.session["_auth_user_id"], str(User.objects.get(username="demo-admin").pk))
        page = self.client.get("/").content.decode()
        self.assertIn("Switch to the student", page)
        self.assertIn('data-offer="1"', page)                                       # the first time in this demo
        staff_copy = self.client.session["demo_db"]
        self.assertNotEqual(staff_copy, student_copy)

        self.assertRedirects(self.client.post("/demo/switch/"), "/portal/", fetch_redirect_response=False)
        page = self.client.get("/portal/").content.decode()
        self.assertEqual(self.client.session["demo_db"], student_copy)              # back where they were
        self.assertIn("Astronomy", page)
        self.assertIn('data-offer=""', page)                                        # no second welcome
        self.client.post("/demo/switch/")
        self.assertEqual((self.client.get("/").status_code, self.client.session["demo_db"]), (200, staff_copy))

        self.client.post("/logout/")                                                 # both copies go
        self.assertEqual(list(demo_admin.sessions_dir().glob("*.sqlite3")), [])

    def test_the_role_switch_is_for_the_demos_only(self):
        self.client.force_login(User.objects.create_user("astudent"))
        self.assertEqual(self.client.post("/demo/switch/").status_code, 404)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post("/demo/switch/").status_code, 404)
        self.assertEqual(self.client.get("/demo/switch/").status_code, 405)

    def test_start_over_is_for_the_demos_only(self):
        self.client.force_login(User.objects.create_user("astudent"))                # a student
        self.assertEqual(self.client.post("/demo/reset/").status_code, 404)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.post("/demo/reset/").status_code, 404)
        self.assertEqual(self.client.get("/demo/reset/").status_code, 405)

    def test_the_demos_never_reach_the_ai(self):
        """Decision 88: during a demo visit (its copy of the data active) no request to the AI can be sent, whatever
        page or bug asks, and no run can start, even for the sample students the AI may otherwise see."""
        from sources import accounts, ai_common, claude, demo_admin

        sample = self._student("Sample Student", "sample.student@example.com", cohort="sample")
        client = mock.Mock()
        with mock.patch.dict(os.environ, {"CLAUDE_API_KEY": "test-key"}):   # the real claude.call, not a stand-in
            self.assertTrue(ai_common.available(sample))
            with demo_admin.active():
                self.assertFalse(ai_common.available(sample))
                with self.assertRaises(claude.DemoNoAI):
                    claude.call(client, "model", "text", {"type": "object"})
        client.messages.create.assert_not_called()
        demo = User.objects.create_user(accounts.DEMO_USERNAME)
        sample.user = demo
        sample.save()
        with mock.patch.dict(os.environ, {"CLAUDE_API_KEY": "test-key"}):
            self.assertFalse(ai_common.available(sample))

    def test_unused_demo_copies_are_cleaned_up(self):
        from sources import demo_admin

        folder = demo_admin.sessions_dir()
        folder.mkdir(parents=True, exist_ok=True)
        old, current = folder / "1000000000-0123456789abcdef.sqlite3", folder / "1000000000-fedcba9876543210.sqlite3"
        old.write_bytes(b""), current.write_bytes(b"")
        week = time.time() - 8 * 86400
        os.utime(old, (week, week))                                                  # last used 8 days ago
        self.assertEqual(demo_admin.cleanup(), 1)
        self.assertEqual((old.exists(), current.exists()), (False, True))           # made long ago, used today

    def test_demo_sample_profiles(self):
        from django.core.management import call_command

        from sources import accounts, ai_match_fit, demo_admin

        for unitid, name in accounts.DEMO_COLLEGES.items():
            c = College.objects.create(unitid=unitid, name=name, city="X", state="MA")
            CollegeProfile.objects.create(college=c, vibe=f"{name} looks for curious students.")
        call_command("create_sample_students", stdout=open(os.devnull, "w"))
        demo = Student.objects.get(user__username=accounts.DEMO_USERNAME)
        real_demo = Student.objects.get(pk=demo.pk)
        # a profile (create_experiment_students marks its five so): a list beyond the demo's 15, a saved run
        oleh = self._student("Oleh Kravets", "oleh.experiment@example.com", cohort="sample", gender="male",
                             school_name="School No. 3, Kovel", major_1="Business", self_summary="Practical.",
                             det_score=115, curriculum="no", submitted_at=timezone.now(),
                             attributes={"demo_key": "oleh", "demo_card": "Weaker grades", "demo_order": 1})
        listed = [College.objects.get(unitid=130794)] + self.colleges[:11]                      # Yale + 11 others
        CollegeChoice.objects.bulk_create([CollegeChoice(student=oleh, college=c, rank=i) for i, c in enumerate(listed, 1)]
                                          + [CollegeChoice(student=oleh, other_name="Arizona State University", rank=13)])
        with ai_on(fake_match(comment="Oleh fits.")):
            ai_match_fit.run(ai_match_fit.create(oleh, "command").pk)
        demo_admin.rebuild()                                                         # the demo's data, with Oleh

        self.assertTrue(self.client.login(username=accounts.DEMO_USERNAME, password=accounts.DEMO_PASSWORD))
        page = self.client.get("/portal/").content.decode()
        self.assertIn("Choose a sample student", page)
        self.assertIn("Weaker grades", page)
        self.assertNotIn("College 00", page)                                         # the demo's 15 only
        self.assertEqual(self.client.post("/portal/demo-profile/", {"profile": "nobody"}).status_code, 302)
        with self.visitor():
            self.assertEqual(accounts.stored_name(Student.objects.get(pk=demo.pk)), accounts.DEMO_STUDENT)
        r = self.client.post("/portal/demo-profile/", {"profile": "oleh"})
        self.assertRedirects(r, "/portal/?profile=oleh", fetch_redirect_response=False)
        rows = lambda st: list(st.choices.order_by("rank").values_list("college_id", "other_name"))
        with self.visitor():                                                         # in this visitor's copy only
            demo = Student.objects.get(pk=demo.pk)
            self.assertEqual((accounts.stored_name(demo), demo.major_1, demo.submitted_at),
                             ("Oleh Kravets", "Business", None))
            self.assertEqual(rows(demo), rows(Student.objects.get(pk=oleh.pk)))
        real_demo.refresh_from_db()
        self.assertEqual(accounts.stored_name(real_demo), accounts.DEMO_STUDENT)
        page = self.client.get("/portal/?profile=oleh").content.decode()
        self.assertIn("The form now has <b>Oleh</b>", page)
        self.assertIn("College 00", page)                                            # his list shows in full
        self.assertNotIn("College 15", page)                                         # but not the whole list
        with ai_on(fake_match()) as model:                                            # the demo never asks the AI
            self.client.post("/portal/", {**FormValues(page).data, "action": "submit"})
            with self.visitor():
                self.assertEqual(rows(Student.objects.get(pk=demo.pk)), rows(oleh))
            self.assertIn("Oleh fits.", self.client.get("/portal/colleges/").content.decode())
            model.assert_not_called()

        # a full reset keeps the demo and Oleh apart
        demo = real_demo
        n = Student.objects.count()
        call_command("create_sample_students", stdout=open(os.devnull, "w"))
        self.assertEqual(Student.objects.count(), n)
        demo.refresh_from_db()
        self.assertEqual((accounts.stored_name(demo), demo.user.username), (accounts.DEMO_STUDENT, accounts.DEMO_USERNAME))
        self.assertNotIn("demo_profile", demo.attributes)

        # laptop -> server: export, then import into a database without the profile
        path = os.path.join(TMP, "demo_students.json")
        call_command("copy_demo_students", export=path, stdout=open(os.devnull, "w"))
        ratings, listed = oleh.ai_matches.get().ratings.count(), rows(oleh)
        Student.objects.filter(pk=oleh.pk).delete()
        with mock.patch("sources.samples.DEMO_DEFAULT", "oleh"):                    # the demo starts with Oleh
            call_command("copy_demo_students", source=path, stdout=open(os.devnull, "w"))
        copy = Student.objects.get(attributes__demo_key="oleh")
        self.assertEqual((copy.code, rows(copy), copy.ai_matches.get().ratings.count()), (oleh.code, listed, ratings))
        demo.refresh_from_db()
        self.assertEqual((accounts.stored_name(demo), demo.attributes["demo_profile"]), ("Oleh Kravets", "oleh"))
        call_command("copy_demo_students", source=path, stdout=open(os.devnull, "w"))   # safe to re-run
        self.assertEqual(Student.objects.filter(attributes__demo_key="oleh").count(), 1)

    def test_demo_of_the_counselors_pages(self):
        """decision 77: demo-admin works on its own database (the five profiles, the colleges they need, made-up
        HubSpot notes): it can change anything there, nothing reaches the real data, and a reset undoes it all."""
        from django.core.management import call_command

        from colleges.models import ColumnSetting, FieldHistory, SourceRecord
        from sources import accounts, ai_match_fit, samples
        from sources.college_data import set_field

        for unitid, name in accounts.DEMO_COLLEGES.items():
            c = College.objects.create(unitid=unitid, name=name, city="X", state="MA")
            CollegeProfile.objects.create(college=c, vibe=f"{name} looks for curious students.")
        oleh = self._student("Oleh Kravets", "oleh.experiment@example.com", cohort="sample", gender="male",
                             major_1="Business", submitted_at=timezone.now(), attributes={"demo_key": "oleh"})
        CollegeChoice.objects.bulk_create([CollegeChoice(student=oleh, college=c, rank=i)
                                           for i, c in enumerate([College.objects.get(unitid=130794)]
                                                                 + self.colleges[:3], 1)])
        with ai_on(fake_match(comment="Oleh fits.")):
            ai_match_fit.run(ai_match_fit.create(oleh, "command").pk)
            ai_match_fit.run(ai_match_fit.create(oleh, "command").pk)                         # a re-run: the demo shows one
        self.student.submitted_at = timezone.now()
        self.student.save()
        harvard = College.objects.get(unitid=166027)
        SourceRecord.objects.create(source="hubspot", kind="hubspot_note", external_id="1", college=harvard,
                                    title="Note 2025-01-01", raw_text="A real note from HubSpot.",
                                    fetched_at=timezone.now())
        set_field(harvard, "vibe", "Edited vibe.", FieldHistory.SOURCE_MANUAL, "Edited on the dashboard",
                  user="realcounselor")
        call_command("create_sample_students", stdout=open(os.devnull, "w"))          # builds the demo's database

        self.assertTrue(self.client.login(username=accounts.DEMO_STAFF_USERNAME,
                                          password=accounts.DEMO_STAFF_PASSWORD))
        page = self.client.get("/").content.decode()
        self.assertIn("Demo of the counselors' pages", page)
        self.assertIn("Harvard", page)
        self.assertNotIn("College 00", page)                                          # 15 colleges only
        self.assertNotIn("HubSpot check", page)
        self.assertIn(samples.DEMO_HUBSPOT_NOTES[166027][0][2][:40], page)            # made-up notes
        self.assertNotIn("A real note from HubSpot", page)
        self.assertNotIn("realcounselor", page)
        self.assertNotIn('href="/admin/"', page)
        keys = re.findall(r'data-key="(\w+)"', page)                                   # the default order
        self.assertEqual((keys[:3], keys[-1]), (["facts_tests", "facts_det", "facts_majors"], "applying"))
        self.assertEqual(self.client.get("/college/100000/").status_code, 404)
        students = self.client.get("/students/").content.decode()
        self.assertIn("Oleh Kravets", students)
        self.assertNotIn("McKayla", students)
        self.assertEqual(self.client.get(f"/students/{self.student.code}/").status_code, 404)
        match = self.client.get("/match/").content.decode()
        self.assertIn("Oleh fits.", match)
        self.assertIn("College 00", match)                                            # his list shows in full
        self.assertIn("How the matching works", match)
        for technical in ("decision", "tokens", "Runs for this student", "Every college", "What was sent"):
            self.assertNotIn(technical, match, re.findall(f".{{60}}{technical}.{{60}}", match, re.S)[:1])
        self.assertRedirects(self.client.get("/admin/"), "/", fetch_redirect_response=False)

        # changes stay in the demo's database
        r = self.client.post("/cell/166027/vibe/", {"vibe": "Changed in the demo."}, HTTP_X_CSRFTOKEN="x")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Changed in the demo.", self.client.get("/").content.decode())
        self.client.post("/columns/order/", data='["applying", "vibe"]', content_type="application/json")
        self.assertEqual(self.client.post(f"/students/{oleh.code}/delete/").status_code, 302)
        self.assertNotIn("Oleh Kravets", self.client.get("/students/").content.decode())
        self.assertEqual(self.client.post(f"/match/{oleh.code}/run/").status_code, 403)   # never the AI
        harvard.profile.refresh_from_db()
        self.assertEqual(harvard.profile.vibe, "Edited vibe.")
        self.assertTrue(Student.objects.filter(pk=oleh.pk).exists())
        self.assertEqual(oleh.ai_matches.count(), 2)
        self.assertEqual(ColumnSetting.objects.filter(key="applying", position=0).count(), 0)

        # ...and in this visitor's copy: another visitor starts from the demo's data; the cron job logs nobody out
        from django.test import Client

        other = Client()
        self.assertTrue(other.login(username=accounts.DEMO_STAFF_USERNAME, password=accounts.DEMO_STAFF_PASSWORD))
        self.assertNotIn("Changed in the demo.", other.get("/").content.decode())
        self.assertIn("Oleh Kravets", other.get("/students/").content.decode())
        self.assertIn("Start over", other.get("/").content.decode())
        self.assertRedirects(other.post("/demo/reset/"), "/", fetch_redirect_response=False)
        call_command("create_sample_students", demo_only=True, stdout=open(os.devnull, "w"))
        self.assertIn("Changed in the demo.", self.client.get("/").content.decode())
        self.assertNotIn("Oleh Kravets", self.client.get("/students/").content.decode())
        self.client.post("/logout/")

        # counselors still see everything
        self.client.force_login(self.admin)
        page = self.client.get("/").content.decode()
        self.assertIn("College 00", page)
        self.assertIn("A real note from HubSpot", page)
        self.assertNotIn("Demo of the counselors' pages", page)
        self.assertIn("McKayla", self.client.get("/students/").content.decode())

        call_command("create_sample_students", delete=True, stdout=open(os.devnull, "w"))
        self.assertFalse(User.objects.filter(username=accounts.DEMO_STAFF_USERNAME).exists())




class FormValues(__import__("html.parser").parser.HTMLParser):
    """What a browser sends for the portal form: inputs, textareas and selected options, as rendered."""

    def __init__(self, html):
        super().__init__()
        self.data, self.in_form, self.textarea, self.select = {}, False, None, None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form" and a.get("enctype") == "multipart/form-data":
            self.in_form = True
        if not self.in_form:
            return
        if tag == "input" and a.get("type") not in ("file", "submit") and a.get("name"):
            self.data[a["name"]] = a.get("value", "")
        elif tag == "textarea":
            self.textarea = a["name"]
            self.data[self.textarea] = ""
        elif tag == "select":
            self.select = a["name"]
            self.data.setdefault(self.select, "")
        elif tag == "option" and self.select and "selected" in a:
            self.data[self.select] = a.get("value", "")

    def handle_endtag(self, tag):
        if tag == "form":
            self.in_form = False
        elif tag in ("textarea", "select"):
            self.textarea = self.select = None

    def handle_data(self, text):
        if self.textarea:
            self.data[self.textarea] += text


@override_settings(STUDENT_FILES_DIR=__import__("pathlib").Path(TMP), ALLOWED_HOSTS=["testserver"], AI_MATCH_INLINE=True)
class PortalReviewFormTest(TestCase):
    """A student whose data is already on file reviews it and submits without changing anything."""

    def setUp(self):
        super().setUp()
        colleges = make_colleges(12, base=300000)
        user = User.objects.create_user("itest", password=STUDENT_PASSWORD)
        self.st = Student.objects.create(
            user=user, cohort="sample", gender="female", det_score=None, sat_score=1380, curriculum="ap",
            subject_grades={"AP US Government": "A", "English 11": "A-"}, class_top_pct=15, major_1="Economics",
            school_name="American School of Warsaw", academic_note="Model UN", self_summary="Curious and kind.")
        for rank, c in enumerate(colleges, start=1):
            CollegeChoice.objects.create(student=self.st, college=c, rank=rank)
        StudentFile.objects.create(student=self.st, file_path=f"{self.st.code}/t.png", original_name="t.png")
        self.client.force_login(user)

    def form(self):
        page = self.client.get("/portal/").content.decode()
        self.assertEqual(page.count("data-edit>Edit<"), 32)  # 20 answers and 12 colleges (the files are always open)
        self.assertIn('<option value="25" selected>Top 25%</option>', page)    # a stored 15 shows as its level
        return FormValues(page).data

    def test_submit_without_editing(self):
        r = self.client.post("/portal/", {**self.form(), "action": "submit"})
        self.assertRedirects(r, "/portal/colleges/?submitted=1", fetch_redirect_response=False)
        self.st.refresh_from_db()
        self.assertIsNotNone(self.st.submitted_at)
        self.assertEqual(self.st.subject_grades, {"AP US Government": "A", "English 11": "A-"})  # unchanged
        self.assertEqual(self.st.choices.count(), 12)

    def test_failed_submit_opens_the_answer_to_fix(self):
        r = self.client.post("/portal/", {**self.form(), "major_1": "", "action": "submit"})
        self.assertContains(r, "Please enter at least your first choice of major")
        self.assertRegex(r.content.decode(), r'class="field editing"[^>]*>\s*<div class="field-head">\s*<label for="id_major_1"')
        self.st.refresh_from_db()
        self.assertIsNone(self.st.submitted_at)

    def test_det_needed_only_for_national_curriculum(self):
        data = self.form()
        r = self.client.post("/portal/", {**data, "curriculum": "no", "action": "submit"})
        self.assertContains(r, "Please enter your Duolingo English Test score")
        r = self.client.post("/portal/", {**data, "action": "submit"})  # AP school: no DET needed
        self.assertEqual(r.status_code, 302)


PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 200   # passes the content check; the model is replaced in these tests


def reading(grades=(("Algebra", "11"), ("Physics", "10")), labels=("2024-2025",), scale="ua12", printed_gpa=None,
            rank=(3, 30)):
    """A model answer in the transcript schema. A grade is the year grade, or a tuple (1st semester, 2nd semester[,
    year])."""
    def parts(g):
        g = g if isinstance(g, tuple) else (None, None, g)
        return dict(zip(("semester_1", "semester_2", "year"), (*g, None, None)[:3]))
    return {"grading_scale": scale,
            "years": [{"label": label, "grade_level": None, "subjects": [{"name_en": n, **parts(g)} for n, g in grades]}
                      for label in labels],
            "class_rank": {"position": rank[0], "class_size": rank[1]},
            "printed_gpa": printed_gpa or {"unweighted": None, "weighted": None, "weighted_out_of": None}}


@override_settings(STUDENT_FILES_DIR=__import__("pathlib").Path(TMP), ALLOWED_HOSTS=["testserver"])
class TranscriptAutofillTest(TestCase):
    """Transcript files fill the form as soon as they are chosen: one Claude Haiku request per file, whatever the
    model read (no confidence threshold, no second model)."""

    def setUp(self):
        super().setUp()
        self.user = User.objects.create_user("autofill", password=STUDENT_PASSWORD)
        self.st = Student.objects.create(user=self.user, cohort="sample", gender="female")
        self.client.force_login(self.user)

    def post(self, files, *answers, allow="0"):
        calls = []

        def call(client, model, content, schema, system=None, **kw):
            calls.append(model)
            return answers[min(len(calls), len(answers)) - 1], {"input_tokens": 1, "output_tokens": 1}, model
        env = {"CLAUDE_API_KEY": "test-key", "ALLOW_STUDENT_DATA_TO_AI": allow}   # not the laptop's .env
        with mock.patch.dict(os.environ, env), mock.patch("sources.claude.make_client"), \
                mock.patch("sources.claude.call", side_effect=call):
            r = self.client.post("/portal/transcript/autofill/", {"transcripts": files}, HTTP_ACCEPT="application/json")
        return r, calls

    def test_files_fill_two_years_and_the_gpa(self):
        r, calls = self.post([SimpleUploadedFile("t.png", PNG, content_type="image/png")],
                             reading(labels=("2023-2024", "2024-2025")))
        out = r.json()
        self.assertTrue(out["ok"])
        self.assertEqual(calls, ["claude-haiku-5-5"])                             # one request, Haiku
        self.assertEqual((out["grades_latest"], out["grades_prev"]), ("Algebra: 11\nPhysics: 10", "Algebra: 11\nPhysics: 10"))
        self.assertEqual((out["gpa"], out["class_top_pct"], out["curriculum"]), ("3.50", 10, "no"))
        self.assertEqual(out["files"][0]["name"], "t.png")
        self.assertEqual(self.st.files.get().ocr["status"], "read")
        self.st.refresh_from_db()
        self.assertEqual(self.st.subject_grades, {})                              # nothing saved until the student saves
        r, calls = self.post([SimpleUploadedFile("t.png", PNG, content_type="image/png")], reading())
        self.assertEqual(calls, [])                                               # the same file is not read again

    def test_whatever_the_model_read_fills_the_form(self):
        odd = reading(grades=(("Algebra", "15"), ("Physics", ("9", "10", "10"))))   # a grade off the scale: kept
        r, calls = self.post([SimpleUploadedFile("photo.jpg", b"\xff\xd8" + b"0" * 200, content_type="image/jpeg")], odd)
        self.assertEqual((r.json()["grades_latest"], len(calls)), ("Algebra: 15\nPhysics: 9 / 10 / 10", 1))

    def test_no_grades_found(self):
        r, _ = self.post([SimpleUploadedFile("cat.png", PNG, content_type="image/png")], reading(grades=()))
        self.assertFalse(r.json()["ok"])
        self.assertIn("could not find grades in cat.png", r.json()["error"])
        self.assertEqual(r.json()["files"][0]["name"], "cat.png")                 # saved anyway

    def test_limits(self):
        r, calls = self.post([SimpleUploadedFile("virus.png", b"MZ not an image", content_type="image/png")], reading())
        self.assertEqual(r.status_code, 400)
        self.assertIn("not a photo or a PDF", r.json()["error"])
        self.assertEqual(calls, [])
        self.st.attributes = {"ocr_files": [timezone.now().isoformat()] * 20}       # 20 files read today
        self.st.save()
        r, calls = self.post([SimpleUploadedFile("t.png", PNG, content_type="image/png")], reading())
        self.assertIn("we have already read 20 files for you today", r.json()["error"])
        self.assertEqual(calls, [])
        self.st.cohort, self.st.attributes = "2026-27", {}                       # a real student, sending not allowed
        self.st.save()
        r, calls = self.post([SimpleUploadedFile("t2.png", PNG + b"1", content_type="image/png")], reading())
        self.assertIn("Your files are saved. Reading them automatically is not available yet", r.json()["error"])
        self.assertEqual((calls, self.st.files.count()), ([], 2))

    def test_two_years_merge_and_one_scale(self):
        from sources import transcripts

        r1 = {**transcripts.clean(reading(labels=("2023-2024",), grades=(("Algebra", "10"),))), "status": "read"}
        r2 = {**transcripts.clean(reading(labels=("2024-2025",), grades=(("Algebra", "12"),))), "status": "read"}
        merged = transcripts.merge([r1, r2])
        self.assertEqual((merged["latest"], merged["prev"], merged["labels"]),
                         ({"Algebra": 12}, {"Algebra": 10}, ["2024-2025", "2023-2024"]))
        self.assertEqual(merged["class_top_pct"], 10)                             # 3rd of 30 = 10% -> top 10%
        gpa, note = transcripts.compute_gpa([merged["latest"], merged["prev"]], merged["scale"])
        self.assertEqual(gpa, 3.67)                                               # average 11 / 12 x 4
        self.assertIn("Average 11.00 / 12 over 2 years", note)
        ib = {**transcripts.clean(reading(labels=("IB",), grades=(("Biology HL", "7"),), scale="ib")), "status": "read"}
        mixed = transcripts.merge([r1, r2, ib])                                            # one scale only: IB left out
        self.assertEqual((mixed["scale"], mixed["prev"], mixed["other_scale"]), ("ua12", {"Algebra": 10}, 1))
        sem = transcripts.clean(reading(grades=(("Algebra", ("10", "11")), ("Physics", ("9", "10", "10")))))
        self.assertEqual(transcripts.merge([{**sem, "status": "read"}])["latest"],
                         {"Algebra": {"s1": 10, "s2": 11}, "Physics": {"s1": 9, "s2": 10, "year": 10}})

    def test_heic_and_large_photos_become_jpeg(self):
        import io

        import pillow_heif
        from PIL import Image

        from sources import transcripts

        buf = io.BytesIO()
        Image.new("RGB", (4000, 3000), "white").save(buf, "PNG")
        self.assertEqual(transcripts._image(buf.getvalue(), "image/png"), (buf.getvalue(), "image/png"))   # small: as it is
        with mock.patch.object(transcripts, "MAX_IMAGE_BYTES", 100):
            data, mime = transcripts._image(buf.getvalue(), "image/png")
        self.assertEqual((mime, Image.open(io.BytesIO(data)).size), ("image/jpeg", (2576, 1932)))
        heic = io.BytesIO()
        pillow_heif.from_pillow(Image.new("RGB", (64, 32), "white")).save(heic, quality=50)
        data, mime = transcripts._image(heic.getvalue(), "image/heic")
        self.assertEqual((mime, Image.open(io.BytesIO(data)).size), ("image/jpeg", (64, 32)))

    def test_file_types_by_content(self):
        from sources import transcripts

        self.assertEqual(transcripts.sniff_mime(PNG), "image/png")
        self.assertEqual(transcripts.sniff_mime(b"%PDF-1.7 ..."), "application/pdf")
        self.assertEqual(transcripts.sniff_mime(b"\x00\x00\x00\x18ftypheic" + b"0" * 8), "image/heic")
        self.assertIsNone(transcripts.sniff_mime(b"MZ\x90\x00 an exe renamed .png"))


class GradesTest(TestCase):
    def test_trimesters_quarters_levels_and_grades_in_progress(self):
        from sources.ai_common import _grades
        from sources.transcripts import format_grades, grade_table, parse_grades

        text = ("Chemistry [Honors]: T1 A / T2 A- / T3 B+ (in progress) / Y A\nMath: Q1 90 / Q2 92 (in progress)\n"
                "English [Advanced]: 98\nUkrainian: 11 (in progress)\nAlgebra: 10 / 11")
        grades = parse_grades(text)
        self.assertEqual(grades, {
            "Chemistry": {"level": "Honors", "t1": "A", "t2": "A-", "t3": "B+", "year": "A", "in_progress": ["t3"]},
            "Math": {"q1": 90, "q2": 92, "in_progress": ["q2"]}, "English": {"level": "Advanced", "year": 98},
            "Ukrainian": {"year": 11, "in_progress": ["year"]}, "Algebra": {"s1": 10, "s2": 11}})
        self.assertEqual(format_grades(grades), text)
        self.assertIn("Chemistry (Honors): T1 A, T2 A-, T3 B+ (in progress), Y A", _grades(grades))   # what the AI reads
        columns, rows = grade_table({"Math": grades["Math"], "Art": 12})
        self.assertEqual(columns, ["Q1", "Q2", "Year"])                           # only the columns with grades
        self.assertEqual(rows[0], ("Math", "", ["90", "92 (in progress)", ""]))

    def test_grades_text_round_trip(self):
        from sources.transcripts import format_grades, parse_grades

        grades = parse_grades("Algebra: 11\nAP Biology: a-\nbad line\nCore (TOK/EE): 2\nPhysics: 10 / 11")
        self.assertEqual(grades, {"Algebra": 11, "AP Biology": "A-", "Core (TOK/EE)": 2, "Physics": {"s1": 10, "s2": 11}})
        self.assertEqual(parse_grades(format_grades(grades)), grades)

    def test_us_percent_grades_and_class_rank_levels(self):
        from sources import transcripts

        self.assertEqual([transcripts.us_points(g) for g in ("A", "B+", "95", "91", "84", "104", "64", "150", "P")],
                         [4.0, 3.3, 4.0, 3.7, 3.0, 4.0, 0.0, None, None])
        gpa, _ = transcripts.compute_gpa([{"Honors Calculus": 105, "English": 88}, {"Honors CS": 104, "History": 91}], "us")
        self.assertEqual(gpa, 3.75)
        self.assertEqual((transcripts.ua12_to_us(10.97), transcripts.ua12_to_us(12), transcripts.ua12_to_us(6)),
                         (3.66, 4.0, 2.0))                                        # proportional, never inflated
        self.assertEqual([transcripts.rank_bucket(p) for p in (0.5, 1, 3.3, 10, 13.3, 25, 30, 50, 60)],
                         [1, 1, 5, 10, 25, 25, 50, 50, 100])                      # the next level up


class UgsHistoryTest(TestCase):
    def test_import_results_page_and_typed_names(self):
        import openpyxl
        from django.core.management import call_command

        from colleges.models import SourceRecord
        from sources import college_data

        harvard = College.objects.create(unitid=166027, name="Harvard University", list_name="Harvard", city="X", state="MA")
        CollegeProfile.objects.create(college=harvard)
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "General"
        ws.append(["College", 2022, 2023, 2024, 2025, "Total admits"])
        ws.append(["Harvard", 3, 5, 5, 2, "=SUM(B2:E2)"])
        ws.append(["University of Oxford", None, None, None, 1, "=SUM(B3:E3)"])
        ws.append(["Wheaton*", 1, None, None, None, "=SUM(B4:E4)"])
        path = f"{TMP}/results.xlsx"
        wb.save(path)
        call_command("import_ugs_history", file=path, stdout=open(os.devnull, "w"))
        harvard.profile.refresh_from_db()
        self.assertEqual(harvard.profile.ugs_admits, {"2022": 3, "2023": 5, "2024": 5, "2025": 2})
        stored = college_data.stored_table()
        self.assertEqual(stored["colleges"]["University of Oxford"]["2025"], 1)   # kept, though not on our list
        call_command("import_ugs_history", file=path, stdout=open(os.devnull, "w"))  # safe to re-run
        self.assertEqual(SourceRecord.objects.filter(source="ugs").count(), 1)
        # a college a student types in gets its UGS results when the sheet has it
        self.assertEqual(college_data.admits_for_name("Oxford")["2025"], 1)
        self.assertEqual(college_data.admits_for_name("wheaton college")["2022"], 1)
        self.assertIsNone(college_data.admits_for_name("Rose-Hulman"))
        admin = User.objects.create_user("a", password=ADMIN_PASSWORD, is_staff=True)
        self.client.force_login(admin)
        page = self.client.get("/ugs-results/").content.decode()
        self.assertIn("University of Oxford <span class=\"small\">(not on our list)</span>", page)
        self.assertIn('id="c166027"', page)
        self.assertNotIn("Free seats", page)


class SetupWarningsTest(TestCase):
    def test_staff_see_why_the_ai_is_off(self):
        import pathlib
        import time

        from colleges.templatetags.dash import ai_warnings

        env_file = pathlib.Path(tempfile.mkdtemp()) / ".env"
        env_file.write_text("x")
        with override_settings(ENV_FILE=env_file, STARTED_AT=time.time() + 60):
            with mock.patch.dict(os.environ, {"CLAUDE_API_KEY": "", "ALLOW_STUDENT_DATA_TO_AI": "0"}):
                self.assertIn("No Claude key", " ".join(ai_warnings()))
            with mock.patch.dict(os.environ, {"CLAUDE_API_KEY": "k", "ALLOW_STUDENT_DATA_TO_AI": "0"}):
                self.assertIn("off for real students", " ".join(ai_warnings()))
            with mock.patch.dict(os.environ, {"CLAUDE_API_KEY": "k", "ALLOW_STUDENT_DATA_TO_AI": "1",
                                              "STUDENT_EMAIL_DOMAINS": ""}):
                self.assertIn("only to students whose email was added", " ".join(ai_warnings()))
            with mock.patch.dict(os.environ, {"CLAUDE_API_KEY": "k", "ALLOW_STUDENT_DATA_TO_AI": "1",
                                              "STUDENT_EMAIL_DOMAINS": "ugs.foundation"}):
                self.assertEqual(ai_warnings(), [])
        with override_settings(ENV_FILE=env_file, STARTED_AT=time.time() - 60):   # .env newer than the start
            with mock.patch.dict(os.environ, {"CLAUDE_API_KEY": "k", "ALLOW_STUDENT_DATA_TO_AI": "1",
                                              "STUDENT_EMAIL_DOMAINS": "ugs.foundation"}):
                self.assertIn("restart the site", " ".join(ai_warnings()))


class AlertsTest(TestCase):
    """Telegram alerts (sources/alerts.py, deploy/service_alerts.py): what they say, the cooldown, and when they go."""

    def setUp(self):
        super().setUp()
        import pathlib

        from sources import alerts

        self.alerts = alerts
        state = pathlib.Path(tempfile.mkdtemp()) / "alerts_state.json"
        for patcher in (mock.patch.object(alerts, "STATE_FILE", state),
                        mock.patch.dict(os.environ, {"ALERT_BOT_TOKEN": "1:x", "ALERT_CHAT_ID": "2"})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def record(self, exc, message="AI match failed for S-ABC123", request=None):
        import logging
        import sys

        try:
            raise exc
        except Exception:
            record = logging.LogRecord("sources.ai_match_fit", logging.ERROR, __file__, 1, message, None, sys.exc_info())
        record.request = request
        return record

    def test_alerts_say_which_site(self):
        import logging
        import sys

        from sources import accounts, alerts, demo_admin

        def record(user):
            try:
                raise RuntimeError("x")
            except RuntimeError:
                r = logging.LogRecord("django.request", logging.ERROR, __file__, 1, "Internal Server Error: /", None,
                                      sys.exc_info())
            r.request = mock.Mock(path="/", method="GET", user=user)
            return r
        demo_staff = User.objects.create_user(accounts.DEMO_STAFF_USERNAME, is_staff=True)
        demo_user = User.objects.create_user(accounts.DEMO_USERNAME)
        Student.objects.create(user=demo_user, cohort="sample")
        counselor = User.objects.create_user("counselor", is_staff=True)
        self.assertIn("DEMO</b>: the counselors' demo", alerts.describe(record(demo_staff)))
        self.assertIn("DEMO</b>: the student demo", alerts.describe(record(demo_user)))
        self.assertIn("Real site", alerts.describe(record(counselor)))
        self.assertIn("Real site", alerts.describe(record(User.objects.create_user("astudent"))))
        with demo_admin.active():                                                    # an error in a demo-admin request
            self.assertIn("the counselors' demo", alerts.describe(record(None)))
        # a demo visitor's crash never holds back the same crash on the real site
        self.assertNotEqual(alerts._key(record(demo_staff)), alerts._key(record(counselor)))

    def test_health_page_needs_no_login(self):
        resp = self.client.get("/health/")
        self.assertEqual((resp.status_code, resp.content), (200, b"ok"))

    def test_alert_text_has_no_contacts_and_says_what_to_do(self):
        from django.test import RequestFactory

        request = RequestFactory().post("/register/secret-token/?email=a@b.com")
        request.user = mock.Mock(is_authenticated=False)
        text = self.alerts.describe(self.record(
            RuntimeError("Your credit balance is too low; student anna.k@gmail.com, +380 67 123 4567"),
            request=request))
        self.assertIn("S-ABC123", text)
        self.assertIn("/register/&lt;token&gt;/", text)
        self.assertIn("console.anthropic.com", text)  # the hint
        for leak in ("secret-token", "anna.k@gmail.com", "123 4567", "a@b.com"):
            self.assertNotIn(leak, text)
        self.assertIn("[token removed]", self.alerts.scrub("bot123456789:AAH" + "x" * 32))

    def test_a_signup_link_never_reaches_the_alert(self):
        """Django's own message repeats the page's path: the link in it would let anyone set that student's password."""
        record = self.record(RuntimeError("x"), message="Internal Server Error: /register/eyJlIjoiYSJ9:1sAbC:xYz/")
        text = self.alerts.describe(record)
        self.assertNotIn("eyJlIjoiYSJ9", text)
        self.assertIn("/register/&lt;token&gt;/", text)

    def test_a_full_disk_still_alerts(self):
        with mock.patch("builtins.open", side_effect=OSError(28, "No space left on device")):
            self.assertEqual(self.alerts.due("k"), (True, 0))   # the cooldown cannot be saved: send anyway

    def test_html_telegram_refuses_is_sent_as_plain_text(self):
        responses = [mock.Mock(ok=False, status_code=400), mock.Mock(ok=True, status_code=200)]
        with mock.patch.object(self.alerts, "telegram", side_effect=responses) as tg:
            self.assertTrue(self.alerts.send("<pre>cut mid-way &amp; more"))
        self.assertNotIn("parse_mode", tg.call_args_list[1].kwargs)
        self.assertEqual(tg.call_args_list[1].kwargs["text"], "🎓 UGS college match\ncut mid-way & more")

    def test_a_crash_outside_the_ai_run_alerts_and_fails_the_run(self):
        import threading

        from django.db import OperationalError

        from sources import ai_common, ai_match_fit

        st = Student.objects.create(submitted_at=timezone.now())
        in_place = lambda target, args=(), daemon=None: mock.Mock(start=lambda: target(*args))  # same DB connection
        with self.settings(AI_MATCH_INLINE=False), mock.patch.object(ai_common, "available", return_value=True), \
                mock.patch.object(threading, "Thread", side_effect=in_place), \
                mock.patch.object(ai_match_fit, "run", side_effect=OperationalError("database is locked")), \
                self.assertLogs("sources.ai_common", "ERROR") as logged:
            match = ai_match_fit.start(st, "test", force=True)
        self.assertIn("Fit matching crashed", logged.output[0])       # an ERROR from sources: the alert's path
        match.refresh_from_db()
        self.assertEqual((match.status, match.error), ("failed", "OperationalError: database is locked"))

    def test_same_error_at_most_once_per_cooldown(self):
        now = timezone.now()
        self.assertEqual(self.alerts.due("k", now=now), (True, 0))
        self.assertEqual(self.alerts.due("k", now=now + timedelta(minutes=1)), (False, 0))
        self.assertEqual(self.alerts.due("k", now=now + timedelta(minutes=2)), (False, 1))
        self.assertEqual(self.alerts.due("other", now=now), (True, 0))
        self.assertEqual(self.alerts.due("k", now=now + timedelta(minutes=11)), (True, 2))

    def test_handler_sends_only_on_the_server(self):
        handler = self.alerts.TelegramHandler()
        with mock.patch.object(self.alerts, "send") as send, mock.patch("threading.Thread") as thread:
            with override_settings(ALERTS=False):  # laptop (DEBUG) and tests
                handler.emit(self.record(ValueError("x")))
            thread.assert_not_called()
            with override_settings(ALERTS=True):
                handler.emit(self.record(ValueError("x")))
                handler.emit(self.record(ValueError("x")))  # same error: held back
            thread.assert_called_once()
            self.assertIs(thread.call_args.kwargs["target"], send)
            self.assertIn("ValueError: x", thread.call_args.kwargs["args"][0])

    def test_failing_page_is_logged_to_the_alert_handler(self):
        User.objects.create_user("staff", password=ADMIN_PASSWORD, is_staff=True)
        self.client.login(username="staff", password=ADMIN_PASSWORD)
        self.client.raise_request_exception = False
        with mock.patch("colleges.views_staff._counts", side_effect=RuntimeError("boom")), \
                mock.patch.object(self.alerts.TelegramHandler, "emit") as emit:
            self.assertEqual(self.client.get("/").status_code, 500)
        self.assertEqual(emit.call_args.args[0].name, "django.request")

    def test_a_junk_college_id_is_bad_input_not_a_crash(self):
        user = User.objects.create_user("stud", password=STUDENT_PASSWORD)
        Student.objects.create(user=user, submitted_at=timezone.now())
        self.client.force_login(user)
        resp = self.client.post("/portal/list/", {"action": "add", "college": "abc"}, HTTP_ACCEPT="application/json")
        self.assertEqual(resp.status_code, 400)

    def test_junk_on_counselors_pages_is_refused_not_a_crash(self):
        """Found by the stress test of 2026-10-31: anyone with a counselor's login could crash these pages (each
        crash also sends an alert)."""
        self.client.force_login(User.objects.create_user("staff9", password=ADMIN_PASSWORD, is_staff=True))
        self.assertEqual(self.client.get("/programs/list/?college=abc").status_code, 200)
        for body in ("not json", "5", '{"a": 1}'):
            r = self.client.post("/columns/order/", body, content_type="application/json")
            self.assertEqual(r.status_code, 400)
        r = self.client.post("/columns/order/", '["vibe", 3, null, ["x"]]', content_type="application/json")
        self.assertEqual(r.status_code, 200)

    def test_service_stop_alerts_unless_on_purpose(self):
        import importlib.util
        import pathlib

        from django.conf import settings

        spec = importlib.util.spec_from_file_location("service_alerts", settings.BASE_DIR / "deploy/service_alerts.py")
        service = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(service)
        service.MARKER = pathlib.Path(tempfile.mkdtemp()) / "down_since"
        with mock.patch.object(self.alerts, "send") as send, mock.patch.object(service, "journal", return_value=""):
            with mock.patch.dict(os.environ, {"SERVICE_RESULT": "success"}):
                service.stopped("ugs.service")
            send.assert_not_called()
            with mock.patch.dict(os.environ, {"SERVICE_RESULT": "oom-kill"}):
                service.stopped("ugs.service")
                service.stopped("ugs.service")  # a crash loop: one alert
            send.assert_called_once()
            self.assertIn("ran out of memory", send.call_args.args[0])
            self.assertTrue(service.MARKER.exists())
            service.MARKER.unlink()
            self.alerts.STATE_FILE.unlink()
            with mock.patch.object(pathlib.Path, "write_text", side_effect=OSError(28, "No space left on device")), \
                    mock.patch.dict(os.environ, {"SERVICE_RESULT": "exit-code"}):
                service.stopped("ugs.service")   # a full disk: no marker, but still the alert
            self.assertEqual(send.call_count, 2)


@override_settings(MAILERS={"default": {"BACKEND": "django.core.mail.backends.locmem.EmailBackend"}},
                   STUDENT_FILES_DIR=__import__("pathlib").Path(TMP), ALLOWED_HOSTS=["testserver"], AI_MATCH_INLINE=True)
class LimitsTest(TestCase):
    """Decision 82: what a visitor or a bug can make the site spend: sign-up emails, uploads, the AI; and which site an
    alert comes from."""

    def setUp(self):
        super().setUp()
        self.colleges = make_colleges(3)
        self.user = User.objects.create_user("limits", password=STUDENT_PASSWORD)
        self.st = Student.objects.create(user=self.user, cohort="sample", gender="female", submitted_at=timezone.now())
        CollegeChoice.objects.create(student=self.st, college=self.colleges[0], rank=1)

    def test_signup_emails_are_limited(self):
        import time

        with mock.patch.dict(os.environ, {"STUDENT_EMAIL_DOMAINS": "ugs.foundation"}):
            for _ in range(3):
                r = self.client.post("/register/", {"email": "anna@ugs.foundation"})
            self.assertContains(r, "Check your email")                              # the same page either way
            self.assertEqual(len(mail.outbox), 1)                                    # clicks within 2 minutes: one
            start = time.time()
            with mock.patch("sources.accounts.time.time") as now, \
                    self.assertLogs("sources.accounts", "ERROR") as logged:
                for i in range(1, 6):                                                # every 3 minutes
                    now.return_value = start + i * 180
                    self.client.post("/register/", {"email": "anna@ugs.foundation"})
            self.assertEqual(len(mail.outbox), 5)                                    # 5 in 24 hours, then none
            self.assertIn("Sign-up emails stopped for one address", logged.output[0])
            self.assertNotIn("anna", " ".join(logged.output))                        # never the address
            mail.outbox.clear()
            with self.assertLogs("sources.accounts", "ERROR"):
                for i in range(25):                                                  # one visitor, many addresses
                    self.client.post("/register/", {"email": f"s{i}@ugs.foundation"},
                                     HTTP_X_FORWARDED_FOR="203.0.113.7")
            self.assertEqual(len(mail.outbox), 20)

    def test_password_guesses_are_limited(self):
        """Decision 84: 10 wrong passwords for an account from one visitor, then that visitor waits (the right password
        too); the account's owner, elsewhere, is not locked out; 50 wrong passwords from one visitor stop them."""
        from django.test import RequestFactory

        from sources import accounts

        User.objects.create_user("counselor", password=ADMIN_PASSWORD, is_staff=True)
        guesser, owner = {"HTTP_X_FORWARDED_FOR": "203.0.113.7"}, {"HTTP_X_FORWARDED_FOR": "198.51.100.2"}
        for url, name, password in (("/login/", "limits", STUDENT_PASSWORD),
                                    ("/admin/login/", "counselor", ADMIN_PASSWORD)):
            for _ in range(accounts.LOGIN_TRIES):
                self.client.post(url, {"username": name, "password": "a wrong one"}, **guesser)
            r = self.client.post(url, {"username": name, "password": password}, **guesser)
            self.assertEqual(r.status_code, 200)                                     # no login: they wait
            r = self.client.post(url, {"username": name, "password": password}, **owner)
            self.assertEqual(r.status_code, 302)
            self.client.logout()
        r = self.client.post("/login/", {"username": "limits", "password": STUDENT_PASSWORD}, **guesser)
        self.assertContains(r, "Too many wrong passwords")
        with self.assertLogs("sources.accounts", "ERROR") as logged:                 # one visitor, many accounts
            for i in range(accounts.LOGIN_TRIES_PER_VISITOR):
                self.client.post("/login/", {"username": f"nobody{i}", "password": "x"}, HTTP_X_FORWARDED_FOR="192.0.2.9")
        self.assertIn("Password guessing: 50 wrong passwords from one visitor", logged.output[0])
        r = self.client.post("/login/", {"username": "limits", "password": STUDENT_PASSWORD},
                             HTTP_X_FORWARDED_FOR="192.0.2.9")
        self.assertEqual(r.status_code, 200)
        # the visitor's address is the entry the web server wrote (the last): earlier ones can be made up
        made_up = RequestFactory().get("/", REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR="1.2.3.4, 203.0.113.9")
        self.assertEqual(accounts.client_ip(made_up), "203.0.113.9")

    def test_every_change_needs_the_pages_own_token(self):
        """A request made by another site in the visitor's name (CSRF) is refused on every page that changes something."""
        from django.test import Client

        forged = Client(enforce_csrf_checks=True)
        forged.force_login(self.user)
        for url in ("/portal/", "/portal/list/", "/portal/lock/", "/portal/colleges/retry/",
                    "/portal/transcript/autofill/", "/portal/files/1/delete/", "/logout/"):
            self.assertEqual(forged.post(url, {"action": "lock"}).status_code, 403, url)
        forged.force_login(User.objects.create_user("counselor2", password=ADMIN_PASSWORD, is_staff=True))
        for url in ("/columns/order/", "/column/vibe/", f"/cell/{self.colleges[0].unitid}/vibe/", "/students/add/",
                    "/students/hide-beta/", f"/students/{self.st.code}/delete/", f"/students/{self.st.code}/name/",
                    f"/students/{self.st.code}/cell/tests/", f"/match/{self.st.code}/run/"):
            self.assertEqual(forged.post(url, {}).status_code, 403, url)
        self.assertTrue(Student.objects.filter(pk=self.st.pk).exists())

    def _upload(self, files):
        return self.client.post("/portal/transcript/autofill/", {"transcripts": files}, HTTP_ACCEPT="application/json")

    def test_uploads_are_limited(self):
        from sources import claude

        files = lambda n, first=0: [SimpleUploadedFile(f"t{i}.png", PNG + str(i).encode(), content_type="image/png")
                                    for i in range(first, first + n)]
        self.client.force_login(self.user)
        r = self._upload(files(11))
        self.assertIn("at most 10 files at a time", r.json()["error"])
        self.assertEqual(self.st.files.count(), 0)
        retries = []

        def call(client, model, content, schema, system=None, **kw):
            retries.append(kw.get("retries"))
            return reading(), {"input_tokens": 1, "output_tokens": 1}, model
        with mock.patch.dict(os.environ, {"CLAUDE_API_KEY": "test-key"}), \
                mock.patch("sources.claude.make_client") as client, mock.patch("sources.claude.call", side_effect=call):
            self._upload(files(10))
            self._upload(files(10, 10))
            self.assertEqual((len(retries), set(retries)), (20, {claude.QUICK}))  # one quick retry while they wait
            self.assertEqual(client.call_args.kwargs, {"timeout": 90})
            r = self._upload(files(1, 20))
            self.assertIn("at most 20 files", r.json()["error"])                   # kept: 20 at most
            StudentFile.objects.filter(pk__in=list(self.st.files.values_list("pk", flat=True)[:5])).delete()
            r = self._upload(files(5, 30))
        self.assertIn("already read 20 files for you today", r.json()["error"])   # read: 20 a day
        self.assertEqual((len(retries), self.st.files.count()), (20, 20))

    def test_try_again_and_the_pause(self):
        from colleges.test_ai_match_fit import add_facts
        from sources import ai_common, matching

        add_facts(self.colleges)
        Student.objects.filter(pk=self.st.pk).update(major_1="Economics")
        self.st.refresh_from_db()
        failing = mock.Mock(side_effect=RuntimeError("Your credit balance is too low"))
        sent = lambda: AIMatch.objects.filter(status="failed").exclude(error__startswith="paused").count()
        self.client.force_login(self.user)
        with ai_on(failing), self.assertLogs("sources", "ERROR") as logged:
            matching.start(self.st, "submit", force=True)
            for _ in range(4):                                                       # the 4th press does nothing
                self.client.post("/portal/colleges/retry/")
            self.assertEqual(sent(), 4)
            self.assertContains(self.client.get("/portal/colleges/"), "You can try again tomorrow")
            other = Student.objects.create(cohort="sample", gender="male", major_1="Economics",
                                           submitted_at=timezone.now())
            matching.start(other, "submit", force=True)                              # the 5th failure in a row
            paused = matching.start(other, "update", force=True)                     # not sent
            self.assertEqual(sent(), 5)
            self.assertTrue(paused.error.startswith("paused"))
            self.assertTrue(any("AI reviews paused" in line for line in logged.output))
            matching.start(other, "staff", force=True)                               # counselors still can
            self.assertEqual(sent(), 6)
            AIMatch.objects.update(finished_at=timezone.now() - timedelta(minutes=31))
            matching.start(other, "update", force=True)                              # half an hour later: one try
            self.assertEqual(sent(), 7)
        self.assertNotContains(self.client.get("/portal/colleges/"), "Try again</button>")
        AIMatch.objects.update(status="failed", error="interrupted (no answer within 10 minutes)",
                               finished_at=timezone.now())
        self.assertEqual(ai_common.paused(), "")                                     # restarts say nothing of the AI
