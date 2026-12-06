"""Security tests (decision 92): who can open what, swept over every route of the site, and the settings the server
runs with. A page added later that forgets a check fails here. No API calls.

Run: python manage.py test colleges.test_security"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from django.conf import settings
from django.contrib.auth.models import User
from django.core.management import call_command
from django.test import Client
from django.urls import URLPattern, URLResolver, get_resolver

from colleges.models import Student, StudentFile
from colleges.tests import ADMIN_PASSWORD, TMP, PortalSetup, TestCase, TransactionTestCase, portal_settings

# The only pages anyone may open without logging in. Django's admin has its own login page.
PUBLIC = {"login", "logout", "register", "register_confirm", "demo", "health"}
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 40
PDF = b"%PDF-1.4\n" + b"\0" * 40


def routes():
    """(name, path) for every named route of the site, with made-up values in its slots. Django's admin is checked
    on its own."""
    found = []

    def fill(m):
        kind, name = m.group(1), m.group(2)
        return {"int": "1", "slug": "vibe"}.get(kind, "S-AAAAAA" if name == "code" else "x")

    def walk(patterns, prefix):
        for p in patterns:
            if isinstance(p, URLResolver):
                if getattr(p, "namespace", None) != "admin":
                    walk(p.url_patterns, prefix + str(p.pattern))
            elif isinstance(p, URLPattern) and p.name:
                found.append((p.name, "/" + re.sub(r"<(?:(\w+):)?(\w+)>", fill, prefix + str(p.pattern))))

    walk(get_resolver().url_patterns, "")
    return found


def put_file(student, name, content):
    """A file of `student` on disk and in the database, as an upload leaves it."""
    folder = Path(TMP) / student.code
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_bytes(content)
    return StudentFile.objects.create(student=student, file_path=f"{student.code}/{name}", original_name=name)


@portal_settings()
class AccessTest(PortalSetup, TestCase):
    def test_every_page_but_the_public_ones_needs_a_login(self):
        found = routes()
        self.assertGreater(len(found), 30)
        self.assertLessEqual(PUBLIC, {name for name, _ in found})
        for name, path in found:
            for method in ("get", "post"):
                r = getattr(self.client, method)(path)
                if name in PUBLIC:
                    self.assertLess(r.status_code, 500, f"{method} {path}")
                    continue
                self.assertEqual(r.status_code, 302, f"{method} {path}")
                self.assertTrue(r["Location"].startswith("/login/?next="), f"{method} {path}: {r['Location']}")
        for path in ("/admin/", "/admin/auth/user/", "/admin/colleges/student/"):
            self.assertTrue(self.client.get(path)["Location"].startswith(("/admin/login/", "/login/")), path)

    def test_a_student_reaches_only_their_own_portal(self):
        self._signup("mckayla@example.com")
        for name, path in routes():
            if name in PUBLIC or path.startswith(("/portal/", "/demo/")):
                continue
            for method in ("get", "post"):
                r = getattr(self.client, method)(path)
                self.assertEqual(r.status_code, 302, f"{method} {path}")
                self.assertIn(r["Location"], ("/portal/", "/portal/colleges/"), f"{method} {path}")
        for path in ("/admin/", "/admin/auth/user/", "//admin/", "/ADMIN/"):
            self.assertIn(self.client.get(path).status_code, (302, 404), path)
            self.assertNotEqual(self.client.get(path).status_code, 200, path)

    def test_a_counselor_never_lands_in_the_portal(self):
        self.client.force_login(self.admin)
        for path in ("/portal/", "/portal/colleges/", "/portal/files/1/"):
            self.assertRedirects(self.client.get(path), "/", fetch_redirect_response=False)

    def test_a_student_never_opens_or_deletes_another_students_file(self):
        theirs = put_file(self.other, "theirs.png", PNG)
        self._signup("mckayla@example.com")
        self.assertEqual(self.client.get(f"/portal/files/{theirs.pk}/").status_code, 404)
        self.assertEqual(self.client.post(f"/portal/files/{theirs.pk}/delete/").status_code, 404)
        self.assertTrue(StudentFile.objects.filter(pk=theirs.pk).exists())
        self.assertTrue((Path(TMP) / theirs.file_path).exists())
        mine = put_file(Student.objects.get(pk=self.student.pk), "mine.png", PNG)
        r = self.client.get(f"/portal/files/{mine.pk}/")
        self.assertEqual((r.status_code, r["Content-Type"], r["X-Content-Type-Options"]), (200, "image/png", "nosniff"))

    def test_files_come_only_from_the_uploads_folder_and_only_as_photos_or_pdfs(self):
        self.client.force_login(self.admin)
        code = self.student.code
        outside = Path(TMP).parent / f"outside-{code}.txt"
        outside.write_text("not a student's file")
        folder = Path(TMP) / code
        folder.mkdir(parents=True, exist_ok=True)
        link = folder / "link.pdf"
        if not link.exists():
            link.symlink_to(outside)
        for path in (f"../outside-{code}.txt", "/etc/hosts", f"{code}/link.pdf", f"{code}/missing.pdf"):
            f = StudentFile.objects.create(student=self.student, file_path=path, original_name="x.pdf")
            self.assertEqual(self.client.get(f"/students/{code}/file/{f.pk}/").status_code, 404, path)
        page = put_file(self.student, "page.html", b"<script>alert(document.cookie)</script>")
        r = self.client.get(f"/students/{code}/file/{page.pk}/")
        self.assertEqual(r["Content-Type"], "application/octet-stream")   # a download, never a page of the site
        self.assertTrue(r["Content-Disposition"].startswith("attachment"))
        pdf = put_file(self.student, "transcript.pdf", PDF)
        r = self.client.get(f"/students/{code}/file/{pdf.pk}/")
        self.assertEqual((r["Content-Type"], r["Content-Disposition"].split(";")[0]), ("application/pdf", "inline"))
        self.assertEqual(self.client.get(f"/students/{self.other.code}/file/{pdf.pk}/").status_code, 404)

    def test_logging_in_never_sends_you_to_another_site(self):
        for target in ("https://evil.example/", "//evil.example/", "/\\evil.example/", "https:evil.example",
                       "javascript:alert(1)"):
            self.client.logout()
            r = self.client.post("/login/", {"username": "admin1", "password": ADMIN_PASSWORD, "next": target})
            self.assertEqual(r.status_code, 302, target)
            self.assertTrue(r["Location"].startswith("/") and not r["Location"].startswith("//"), r["Location"])
            self.assertNotIn("evil", r["Location"])

    def test_pages_send_a_content_security_policy(self):
        for path in ("/login/", "/demo/", "/register/"):
            r = self.client.get(path)
            policy = r["Content-Security-Policy"]
            for part in ("default-src 'self'", "connect-src 'self'", "img-src 'self' data:", "frame-ancestors 'none'",
                         "form-action 'self'", "object-src 'none'", "base-uri 'none'"):
                self.assertIn(part, policy, path)
            self.assertNotIn("http", policy)                                      # no other site is allowed
            self.assertEqual(r["X-Frame-Options"], "DENY")


@portal_settings()
class DemoIsolationTest(PortalSetup, TransactionTestCase):
    """The public demos (anyone has the passwords) never show, open or change a real student."""

    def test_the_demos_never_show_or_change_a_real_student(self):
        from sources import accounts

        call_command("create_sample_students", stdout=open(os.devnull, "w"))      # the demo logins and their data
        real = Student.objects.get(pk=self.student.pk)
        real.major_1, real.self_summary = "Astrophysics", "I build telescopes from scrap."
        real.save()
        transcript = put_file(real, "transcript.pdf", PDF)
        code = real.code

        demo = Client()
        self.assertTrue(demo.login(username=accounts.DEMO_STAFF_USERNAME, password=accounts.DEMO_STAFF_PASSWORD))
        for path in ("/", "/students/", "/match/", f"/match/?student={code}", "/ugs-results/", "/programs/",
                     "/programs/list/", "/match/majors/"):
            page = demo.get(path).content.decode()
            for secret in ("McKayla", "Astrophysics", "telescopes"):
                self.assertNotIn(secret, page, path)
        for path in (f"/students/{code}/", f"/students/{code}/file/{transcript.pk}/", f"/students/{code}/name/",
                     f"/students/{code}/cell/majors/"):
            self.assertEqual(demo.get(path).status_code, 404, path)
        for path in (f"/students/{code}/delete/", f"/students/{code}/cell/majors/", f"/students/{code}/name/"):
            self.assertEqual(demo.post(path, {"major_1": "Changed", "name": "Changed"}).status_code, 404, path)
        self.assertEqual(demo.post(f"/match/{code}/run/").status_code, 403)          # never the AI
        for path in ("/admin/", "/admin/auth/user/", "/admin/colleges/student/"):
            self.assertRedirects(demo.get(path), "/", fetch_redirect_response=False)
        real.refresh_from_db()
        self.assertEqual((real.major_1, StudentFile.objects.filter(pk=transcript.pk).exists()), ("Astrophysics", True))
        self.assertTrue((Path(TMP) / transcript.file_path).exists())
        self.assertTrue(User.objects.filter(username="admin1", is_staff=True).exists())

        student_demo = Client()
        self.assertTrue(student_demo.login(username=accounts.DEMO_USERNAME, password=accounts.DEMO_PASSWORD))
        self.assertNotIn("McKayla", student_demo.get("/portal/").content.decode())
        self.assertEqual(student_demo.get(f"/portal/files/{transcript.pk}/").status_code, 404)
        for path in ("/", "/students/", f"/students/{code}/", "/admin/"):
            self.assertEqual(student_demo.get(path).status_code, 302, path)


class ServerSettingsTest(TestCase):
    def test_the_server_runs_with_safe_settings(self):
        """The settings as the server loads them (DJANGO_DEBUG=0), read in a separate process."""
        code = (
            "import django, json; django.setup(); from django.conf import settings as s; print(json.dumps({"
            "'debug': s.DEBUG, 'session_secure': s.SESSION_COOKIE_SECURE, 'csrf_secure': s.CSRF_COOKIE_SECURE, "
            "'session_httponly': s.SESSION_COOKIE_HTTPONLY, 'nosniff': s.SECURE_CONTENT_TYPE_NOSNIFF, "
            "'frames': s.X_FRAME_OPTIONS, 'proxy': list(s.SECURE_PROXY_SSL_HEADER or []), 'hsts': s.SECURE_HSTS_SECONDS, "
            "'middleware': s.MIDDLEWARE, 'validators': len(s.AUTH_PASSWORD_VALIDATORS), "
            "'backends': s.AUTHENTICATION_BACKENDS, 'csp': bool(s.SECURE_CSP)}))"
        )
        env = {**os.environ, "DJANGO_DEBUG": "0", "DJANGO_SETTINGS_MODULE": "config.settings",
               "DJANGO_HSTS_SECONDS": "31536000"}
        env.setdefault("DJANGO_SECRET_KEY", "test-only-key")
        out = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True,
                             cwd=settings.BASE_DIR, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr[-2000:])
        s = json.loads(out.stdout.strip().splitlines()[-1])
        self.assertFalse(s["debug"])
        self.assertTrue(s["session_secure"] and s["csrf_secure"] and s["session_httponly"] and s["nosniff"] and s["csp"])
        self.assertEqual((s["frames"], s["proxy"], s["hsts"]), ("DENY", ["HTTP_X_FORWARDED_PROTO", "https"], 31536000))
        for middleware in ("django.contrib.auth.middleware.LoginRequiredMiddleware",
                           "django.middleware.csp.ContentSecurityPolicyMiddleware",
                           "django.middleware.clickjacking.XFrameOptionsMiddleware",
                           "colleges.middleware.StudentAreaMiddleware"):
            self.assertIn(middleware, s["middleware"])
        self.assertGreaterEqual(s["validators"], 4)
        self.assertEqual(s["backends"][0], "sources.accounts.LoginLimit")              # the password-guess limit first
