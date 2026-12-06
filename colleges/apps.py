from django.apps import AppConfig


class CollegesConfig(AppConfig):
    name = "colleges"

    def ready(self):
        # Every receiver below is a function defined in here, so each is connected with weak=False: Django keeps only
        # a weak reference by default, and these would be garbage-collected as soon as ready() returns. That happened
        # on the server (DEBUG off) from 2026-11-10 to 2026-12-05: no demo session was ever started (every demo login
        # was ended at once), wrong passwords were not counted, and student changes never reached the Google Sheet
        # (decision 88). The tests check that every one stays connected.
        from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
        from django.db.models.signals import post_delete, post_save

        from colleges.models import AIMatch, CollegeChoice, Student, StudentFile, StudentIdentity
        from sources import accounts, demo_admin, sheets

        def logged_in(sender, request, user, **kwargs):
            """A demo login: a copy left from an earlier login in this browser goes; the first page makes a fresh one
            (sources/demo_admin.py, decision 89)."""
            accounts.login_succeeded(request, user.get_username())
            if accounts.is_demo_login(user):
                demo_admin.end_session(request)
                request.session["tour_offer"] = True   # the guided tour's welcome on the first page (decision 90)
            elif getattr(user, "student", None):
                sheets.changed(user.student)   # "Last signed in" on the Google Sheet

        def student_changed(sender, instance, using="default", **kwargs):
            """The Google Sheet (sources/sheets.py, decision 85) is updated a few seconds after a student's data
            changes."""
            sheets.changed(instance, using)

        for model in (Student, StudentIdentity, CollegeChoice, StudentFile, AIMatch):
            name = model.__name__
            post_save.connect(student_changed, sender=model, weak=False, dispatch_uid=f"sheet_save_{name}")
            post_delete.connect(student_changed, sender=model, weak=False, dispatch_uid=f"sheet_delete_{name}")

        def wrong_password(sender, credentials, request=None, **kwargs):
            accounts.login_failed(request, credentials.get("username"))

        def demo_logout(sender, request, user, **kwargs):
            if request is not None and hasattr(request, "session"):
                demo_admin.end_session(request)

        user_logged_in.connect(logged_in, weak=False, dispatch_uid="logged_in")
        user_logged_out.connect(demo_logout, weak=False, dispatch_uid="demo_logout")
        user_login_failed.connect(wrong_password, weak=False, dispatch_uid="wrong_password")
