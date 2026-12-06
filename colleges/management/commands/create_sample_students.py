"""Create fictional sample students to try the Students tab, the student portal and the AI matching.

Usage: python manage.py create_sample_students                       (safe to re-run; resets the samples)
       python manage.py create_sample_students --logins <password>   (also a login for each, to test locally)
       python manage.py create_sample_students --demo-only           (refreshes the demos' data and deletes ended visits; cron)
       python manage.py create_sample_students --delete

The people are invented. Their cohort is "sample" so they are easy to find and remove, and the AI may evaluate them
(ALLOW_STUDENT_DATA_TO_AI is not needed). Each has full structured data (school, grades by subject on their school's
scale, class rank, tests, curriculum, majors, awards, activities, work), 12 college choices (two of them include a
college typed in under "Other") and a generated transcript image, so they can open the portal and submit without
changing anything. Re-running resets them to "not submitted" and unlocks their lists; the AI's results are kept.
One of them is the public demo login (sources/accounts.py; username and password in README.md); the others have a login
only with --logins (username: first letter of the first name + last name, e.g. amelnyk). Each gets the email
<first name>.sample@example.com (use --email to give the second one a real inbox, to test sign-up by email). Needs
STUDENT_DATA_KEY in .env (names are stored encrypted).
"""

from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from colleges.models import College, Student
from sources import accounts, demo_admin
from sources import samples as sample_data
from sources.samples import RENAMED, SAMPLES, fill
from sources.students import MissingKey, decrypt, delete_student, encrypt


class Command(BaseCommand):
    help = "Create, reset or delete the fictional sample students, and the public demo login"

    def add_arguments(self, parser):
        parser.add_argument("--delete", action="store_true", help="Delete the sample students (and the demo login)")
        parser.add_argument("--demo-only", action="store_true",
                            help="Only reset the demo student and the demo's data, and delete visitors' copies unused "
                                 "for a week (for cron, daily, and after each deploy)")
        parser.add_argument("--email", help=f"Give {SAMPLES[1]['name']} this email (to test sign-up with a real inbox)")
        parser.add_argument("--logins", metavar="PASSWORD",
                            help="Give every sample student but the demo a login with this password (local testing)")

    def handle(self, *args, **opts):
        samples = Student.objects.filter(cohort="sample")
        if opts["delete"]:
            n = samples.count()
            for st in samples:
                delete_student(st)
            User.objects.filter(username=accounts.DEMO_STAFF_USERNAME, is_superuser=False).delete()
            demo_admin.rebuild()   # empties the counselors' demo
            self.stdout.write(self.style.SUCCESS(f"{n} sample students deleted (and the demo logins)"))
            return
        # the demo student by its login (a visitor may have filled it with another profile's name), the others by name
        demo = samples.filter(user__username=accounts.DEMO_USERNAME).first()
        existing = {decrypt(s.identity.name_encrypted): s for s in samples.select_related("identity")
                    if hasattr(s, "identity") and s != demo}
        for old, new in RENAMED.items():
            if old in existing and new not in existing:
                existing[new] = existing.pop(old)
        if demo:
            existing[accounts.DEMO_STUDENT] = demo
        colleges = list(College.objects.select_related("profile"))
        for i, data in enumerate(SAMPLES):
            name = data["name"]
            if opts["demo_only"] and name != accounts.DEMO_STUDENT:
                continue
            try:
                encrypt(name)
            except MissingKey as exc:
                raise CommandError(str(exc))
            st = existing.get(name) or Student.objects.create(cohort="sample")
            email = (opts["email"] if opts["email"] and i == 1 else None) or f"{name.split()[0].lower()}.sample@example.com"
            fill(st, i, data, colleges, email=email)

            if name == accounts.DEMO_STUDENT:
                self.demo_login(st)
                sample_data.use_demo_profile(st, sample_data.DEMO_DEFAULT)   # if the profiles exist (decision 76)
            elif opts["logins"]:
                self.sample_login(st, name, opts["logins"])
            elif st.user_id:   # without --logins, only the demo student has a login
                user, st.user = st.user, None
                st.save(update_fields=["user"])
                if not user.is_staff:
                    user.delete()
        self.demo_staff_login()
        summary = demo_admin.rebuild()   # the demo's data each visitor gets a copy of (visitors' copies untouched)
        ended = demo_admin.cleanup()     # visitors' copies unused for a week
        summary += f"; {ended} unused demo cop{'ies' if ended != 1 else 'y'} cleaned up" if ended else ""
        if opts["demo_only"]:
            self.stdout.write(self.style.SUCCESS(f"Demo student reset (login: {accounts.DEMO_USERNAME}). {summary}"))
        else:
            self.stdout.write(self.style.SUCCESS(f"{len(SAMPLES)} sample students ready (cohort 'sample'), not submitted"))
            self.stdout.write(f"Demo login: {accounts.DEMO_USERNAME} / {accounts.DEMO_PASSWORD} ({accounts.DEMO_STUDENT}, fictional)")
            self.stdout.write(f"Demo of the counselors' pages: {accounts.DEMO_STAFF_USERNAME} / "
                              f"{accounts.DEMO_STAFF_PASSWORD}. {summary}")
            if opts["logins"]:
                users = Student.objects.filter(cohort="sample", user__isnull=False).exclude(user__username=accounts.DEMO_USERNAME)
                self.stdout.write("Sample logins (password as given): " + ", ".join(sorted(s.user.username for s in users)))

    def demo_login(self, st):
        """The public demo login, with the password from README.md. Set only when it is not the published one: setting
        it again would log out every visitor of the student demo (decision 83)."""
        user = st.user or User.objects.filter(username=accounts.DEMO_USERNAME).first()
        if user and user.is_staff:
            raise CommandError(f"The staff account '{user.username}' cannot be the demo login.")
        user = user or User(username=accounts.DEMO_USERNAME)
        user.username = accounts.DEMO_USERNAME
        if not user.check_password(accounts.DEMO_PASSWORD):
            try:
                validate_password(accounts.DEMO_PASSWORD, user)
            except ValidationError as exc:
                raise CommandError("The demo password does not pass the password rules: " + " ".join(exc.messages))
            user.set_password(accounts.DEMO_PASSWORD)
        user.save()
        if st.user_id != user.pk:
            st.user = user
            st.save(update_fields=["user"])

    def demo_staff_login(self):
        """The demo of the counselors' pages (decision 77): a staff login with the password from README.md, no
        permissions in the Django admin (which it cannot open anyway). Its data is rebuilt on every reset
        (sources/demo_admin.py), so a reset does not log it out: the password is set only when it is not the
        published one."""
        user = User.objects.filter(username=accounts.DEMO_STAFF_USERNAME).first() or User(
            username=accounts.DEMO_STAFF_USERNAME)
        if user.is_superuser or hasattr(user, "student"):
            raise CommandError(f"The account '{user.username}' cannot be the demo of the counselors' pages.")
        user.is_staff, user.is_active = True, True
        if not user.check_password(accounts.DEMO_STAFF_PASSWORD):
            try:
                validate_password(accounts.DEMO_STAFF_PASSWORD, user)
            except ValidationError as exc:
                raise CommandError("The demo password does not pass the password rules: " + " ".join(exc.messages))
            user.set_password(accounts.DEMO_STAFF_PASSWORD)
        user.save()
        user.user_permissions.clear()
        user.groups.clear()

    def sample_login(self, st, name, password):
        """A login for a sample student (local testing): username from the name, the password given."""
        if st.user_id:
            user = st.user
        else:
            first, last = accounts.split_name(name)
            user = User(username=accounts.make_username(first, last))
        if user.is_staff:
            raise CommandError(f"The staff account '{user.username}' cannot be a sample student's login.")
        try:
            validate_password(password, user)
        except ValidationError as exc:
            raise CommandError("The password does not pass the password rules: " + " ".join(exc.messages))
        user.set_password(password)
        user.save()
        if st.user_id != user.pk:
            st.user = user
            st.save(update_fields=["user"])
