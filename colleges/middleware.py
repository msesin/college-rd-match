import re

from django.contrib.auth import logout
from django.http import HttpResponse
from django.shortcuts import redirect

from sources import demo_admin
from sources.accounts import is_demo_login, is_demo_staff

# The only paths a student (non-staff user) may open.
STUDENT_PATHS = ("/portal/", "/logout/", "/static/", "/demo/reset/", "/demo/switch/")   # the demo's banner buttons
# The one change the demo of the counselors' pages cannot make: asking the AI again.
DEMO_REFUSED_PATH = re.compile(r"^/match/[^/]+/run/$")
DEMO_REFUSED = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Demo</title></head>'
                '<body style="font:15px/1.5 -apple-system, Segoe UI, Roboto, sans-serif; max-width:560px; margin:60px auto; '
                'padding:0 16px"><h3>Not in the demo</h3><p>The demo shows the results saved for each sample student: it '
                'does not ask the AI again.</p><a href="javascript:history.back()">← Back</a></body></html>')


def student_home(user):
    """A student's first page: their colleges once they have submitted their application, the application before."""
    student = getattr(user, "student", None)
    return "/portal/colleges/" if student and student.submitted_at else "/portal/"


class StudentAreaMiddleware:
    """Keep students inside the portal and admins out of it. Each visitor of a demo (the student `demo` or the
    counselors' `demo-admin`) works on their own copy of the demo's data, made on their first page and again whenever
    it is gone (sources/demo_admin.py, decisions 83, 89); the counselors' demo never asks the AI and never reaches the
    Django admin."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user
        if not is_demo_login(user):
            return self._area(request, user) or self.get_response(request)
        alias = demo_admin.session_alias(request)
        if alias is None:   # just logged in, "Start over", or their copy was cleared: a fresh copy
            if not demo_admin.start_session(request, user):   # the demo is full
                logout(request)
                return redirect("/login/?demo_busy=1")
            alias = demo_admin.session_alias(request)
        with demo_admin.active(alias):
            if is_demo_staff(user):
                if request.path.startswith("/admin/"):
                    return redirect("/")
                if request.method == "POST" and DEMO_REFUSED_PATH.match(request.path):
                    return HttpResponse(DEMO_REFUSED, status=403)
            return self._area(request, user) or self.get_response(request)

    @staticmethod
    def _area(request, user):
        if user.is_authenticated:
            if not user.is_staff and not request.path.startswith(STUDENT_PATHS):
                return redirect(student_home(user))
            if user.is_staff and request.path.startswith("/portal/"):
                return redirect("/")
        return None
