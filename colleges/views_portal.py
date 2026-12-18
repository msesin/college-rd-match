"""Student side: sign-up by email, the application form, transcript autofill, and the colleges screen.

A student only ever sees their own Student record (request.user.student). The middleware keeps students inside
/portal/. On submit, and on each update of the application (at most UPDATES_PER_DAY a day), Claude evaluates the
student against every college in the background (sources/matching.py: the fit engine); the colleges
screen shows their list with the ratings and "Consider these", lets them move colleges between the two, and lock
their list in.
"""

import hashlib
import os
import re
import secrets
from datetime import datetime, timedelta
from pathlib import Path

from django import forms
from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core import signing
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views.decorators.http import require_POST

from colleges.forms import SubjectGradesField
from colleges.models import College, CollegeChoice, Student, StudentFile, StudentIdentity
from sources import accounts, ai_common, claude, college_data, demo_admin, matching, matching_rules, samples, transcripts
from sources.students import delete_student, email_fingerprint, encrypt, file_response, normalise_email
from sources.students import applying_counts, norm_name

N_CHOICES = 20        # colleges a student can list
N_RECOMMENDED = 12    # UGS college counseling recommends 12; at least 12 for the first submission
UPDATES_PER_DAY = 3   # updates of a submitted application (each one is evaluated by the AI again) in any 24 hours
RETRIES_PER_DAY = 3   # "Try again" after a failed review, in any 24 hours (decision 82)
# Uploads (decision 82; the numbers are Claude's proposals): files at a time, files kept, files read by the AI a day
FILES_PER_UPLOAD = 10
FILES_PER_STUDENT = 20
OCR_FILES_PER_DAY = 20
ALLOWED_UPLOADS = {".png", ".jpg", ".jpeg", ".pdf", ".heic", ".heif", ".webp"}


# ---------------------------------------------------------------- sign-up

class EmailForm(forms.Form):
    email = forms.EmailField(label="Your email address", help_text="The address UGS has on file for you.")


@login_not_required
def demo(request):
    """The demo's front door (decision 88): the two demo logins with one-click buttons, and what each shows."""
    return render(request, "colleges/portal/demo.html", {
        "student_login": (accounts.DEMO_USERNAME, accounts.DEMO_PASSWORD),
        "staff_login": (accounts.DEMO_STAFF_USERNAME, accounts.DEMO_STAFF_PASSWORD)})


@require_POST
def demo_reset(request):
    """"Start over" in a demo's banner (decision 89): the visitor's copy of the demo goes, and their next page starts
    from a fresh one: the student demo's application page, or the counselors' Colleges. Only the two demo logins."""
    if not accounts.is_demo_login(request.user):
        raise Http404
    demo_admin.restart(request)
    return redirect("/" if request.user.is_staff else "/portal/")


@require_POST
def demo_switch(request):
    """The demo banner's role switch (decision 94): from the student demo to the counselors' and back."""
    if not accounts.is_demo_login(request.user):
        raise Http404
    other = accounts.DEMO_USERNAME if accounts.is_demo_staff(request.user) else accounts.DEMO_STAFF_USERNAME
    user = User.objects.filter(username=other, is_active=True).first()
    if user is None:
        raise Http404
    demo_admin.switch(request, user)
    return redirect("/" if user.is_staff else "/portal/")


@login_not_required
def register(request):
    """Step 1: the student enters their email; if it is on the list, a one-time link is emailed."""
    form = EmailForm(request.POST or None)
    domains = accounts.allowed_domains()
    if domains:
        form.fields["email"].help_text = "Your " + " or ".join(f"@{d}" for d in domains) + " email address."
    if request.method == "POST" and form.is_valid() and not accounts.domain_allowed(form.cleaned_data["email"]):
        form.add_error("email", "Only " + " or ".join(f"@{d}" for d in domains) + " addresses can sign up.")
    if request.method == "POST" and form.is_valid():
        email = normalise_email(form.cleaned_data["email"])
        student, allowed = accounts.eligible(email)
        if allowed and accounts.signup_email_allowed(email, accounts.client_ip(request)):
            link = request.build_absolute_uri(f"/register/{accounts.make_token(email, student)}/")
            existing = bool(student and student.user_id) and not accounts.starts_over(email, student)
            send_mail(
                "Your UGS College Counseling link",
                render_to_string("colleges/portal/email_link.txt", {
                    "link": link, "existing": existing, "username": student.user.username if existing else "",
                    "hours": accounts.TOKEN_MAX_AGE // 3600,
                }),
                settings.DEFAULT_FROM_EMAIL, [email],
            )
            if settings.DEBUG and not os.environ.get("EMAIL_HOST"):
                # On a laptop the email is only printed, wrapped with "=" marks that break the link when copied:
                # print the link once more on one clean line. Never on a server (EMAIL_HOST is set there).
                print(f"\n    Sign-up link (local only, copy this one):\n    {link}\n", flush=True)
        # Same answer either way, so the page never reveals who is on the list.
        return render(request, "colleges/portal/register_sent.html", {"email": email})
    return render(request, "colleges/portal/register.html", {"form": form, "domains": domains})


class SetPasswordForm(forms.Form):
    first_name = forms.CharField(max_length=100, required=False)
    last_name = forms.CharField(max_length=100, required=False)
    password1 = forms.CharField(label="Choose a password", widget=forms.PasswordInput)
    password2 = forms.CharField(label="Repeat the password", widget=forms.PasswordInput)

    def __init__(self, *args, need_name=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.need_name = need_name
        if need_name:
            self.fields["first_name"].required = True
            self.fields["last_name"].required = True
        else:
            del self.fields["first_name"], self.fields["last_name"]

    def clean(self):
        cleaned = super().clean()
        if cleaned.get("password1") != cleaned.get("password2"):
            raise ValidationError("The two passwords are different.")
        if cleaned.get("password1"):
            validate_password(cleaned["password1"])
        return cleaned


@login_not_required
def register_confirm(request, token):
    """Step 2: from the emailed link, the student sets a password (and gets their username)."""
    try:
        email, student = accounts.read_token(token)
    except signing.BadSignature:
        return render(request, "colleges/portal/register_invalid.html", status=400)
    if not accounts.domain_allowed(email):   # a link sent before the domain rule was set
        return render(request, "colleges/portal/register_invalid.html", status=400)

    old_tester = student if accounts.starts_over(email, student) else None
    if old_tester:
        student = None   # signs up again from the start; the old account is deleted below
    existing_user = student.user if student and student.user_id else None
    name = accounts.stored_name(student) if student else ""
    first, last = accounts.split_name(name)
    need_name = existing_user is None and not (first and last)
    if need_name and "preview" in request.GET:   # the username, shown while the student types their name
        typed = [request.GET.get(k, "").strip()[:100] for k in ("first", "last")]
        return JsonResponse({"username": accounts.make_username(*typed) if all(map(accounts.latin, typed)) else ""})
    form = SetPasswordForm(request.POST or None, need_name=need_name)

    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            if old_tester:
                delete_student(old_tester)
            if need_name:
                first, last = form.cleaned_data["first_name"].strip(), form.cleaned_data["last_name"].strip()
            if student is None:
                student = Student.objects.create(cohort="tester" if accounts.is_tester(email) else "")
                StudentIdentity.objects.create(
                    student=student, name_encrypted=encrypt(f"{first} {last}"),
                    email_encrypted=encrypt(email), email_hash=email_fingerprint(email))
            elif need_name:
                identity, _ = StudentIdentity.objects.get_or_create(student=student)
                identity.name_encrypted = encrypt(f"{first} {last}")
                identity.save()
            user = existing_user or User.objects.create_user(username=accounts.make_username(first, last))
            user.set_password(form.cleaned_data["password1"])
            user.save()
            if student.user_id != user.pk:
                student.user = user
                student.save(update_fields=["user"])
        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        return redirect("/portal/?welcome=1")

    username_preview = existing_user.username if existing_user else (
        accounts.make_username(first, last) if (first and last) else "")
    return render(request, "colleges/portal/register_confirm.html", {
        "form": form, "username": username_preview, "existing": bool(existing_user),
    })


# ---------------------------------------------------------------- the application form

class RankField(forms.TypedChoiceField):
    """Class rank as one of the levels (top 1%, 5%, 10%, 25%, 50%, or not in the top half); stored as that number."""

    def __init__(self, *args, **kwargs):
        for k in ("max_value", "min_value", "step_size", "localize", "required", "empty_value", "coerce", "choices"):
            kwargs.pop(k, None)
        super().__init__(*args, choices=[("", "Not ranked / I don't know")] + transcripts.RANK_CHOICES, coerce=float,
                         empty_value=None, required=False, **kwargs)

    def prepare_value(self, value):
        return transcripts.rank_bucket(float(value)) if value not in (None, "") else ""


class PortalForm(forms.ModelForm):
    class Meta:
        model = Student
        fields = ["gender", "school_name", "det_score", "sat_score", "curriculum", "subject_grades",
                  "subject_grades_prev", "gpa", "gpa_weighted", "gpa_weighted_scale", "gpa_note", "class_top_pct",
                  "transcript_note", "major_1", "major_2", "major_3", "academic_note", "activities", "work_experience",
                  "self_summary"]
        field_classes = {"subject_grades": SubjectGradesField, "subject_grades_prev": SubjectGradesField,
                         "class_top_pct": RankField}
        labels = {
            "gender": "Gender", "school_name": "Your school and its city", "det_score": "Duolingo English Test score",
            "sat_score": "SAT score (if you took it)",
            "subject_grades": "Your grades by subject in the latest school year (the current one, if it has started)",
            "subject_grades_prev": "Your grades by subject in the school year before",
            "gpa": "Unweighted GPA on a 4.0 scale (if you know it)",
            "gpa_note": "Your average grade and your school's grading scale, as on your transcript",
            "gpa_weighted": "Weighted GPA, or your school's own GPA (if your transcript shows one)",
            "gpa_weighted_scale": "That GPA is out of",
            "class_top_pct": "Class rank (top what percent?)", "transcript_note": "Anything we should know about your grades",
            "major_1": "First choice of major", "major_2": "Second choice", "major_3": "Third choice",
            "curriculum": "Which system does your school follow?",
            "academic_note": "Awards, olympiads, competitions and research",
            "activities": "Activities and volunteering", "work_experience": "Work experience",
            "self_summary": "Describe yourself (300 words or less)",
        }
        help_texts = {
            "subject_grades": SubjectGradesField.STUDENT_HELP,
            "subject_grades_prev": "As above, for the school year before (its grading periods may be different).",
            "gpa_note": "For example '11.4 / 12, Ukrainian scale', 'A to F, A = 93 to 100' or '0 to 100, passing 65'.",
            "gpa": "Without extra points for Honors, Advanced, AP or IB courses. If your transcript shows only a "
                   "weighted GPA, or a GPA on another scale (e.g. out of 100), leave this empty and enter that one "
                   "below.",
            "gpa_weighted": "As your school reports it, with any extra points it gives for Honors, Advanced, AP or IB "
                            "courses, e.g. 4.6 or 100.8.",
            "gpa_weighted_scale": "The scale your school's GPA is on, e.g. 5.0, 4.0 or 100. A GPA with extra points "
                                  "for harder courses can be above it (100.8 out of 100).",
            "class_top_pct": "Your place in your class by grades. Leave it empty if your school does not rank.",
            "school_name": "The full name, as on your transcript, e.g. 'Lyceum No. 145, Kyiv'.",
            "academic_note": "List results with level and year, e.g. 'National physics olympiad, 2nd place, 2025'.",
            "activities": "Clubs, sports, arts, projects and volunteering. Say what you did, your role, how long and how "
                          "many hours a week.",
            "work_experience": "Paid or family work and internships. Say what, how long and how many hours a week. "
                               "Leave it empty if none.",
            "self_summary": "Your character, interests and what you want from a college. We compare this with what "
                            "each college looks for.",
        }
        widgets = {
            "transcript_note": forms.Textarea(attrs={"rows": 3}),
            "academic_note": forms.Textarea(attrs={"rows": 4}),
            "activities": forms.Textarea(attrs={"rows": 5}),
            "work_experience": forms.Textarea(attrs={"rows": 3}),
            "self_summary": forms.Textarea(attrs={"rows": 5}),
        }


    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # the browser checks the scores too (models.validate_det, validate_sat): DET 10-160 in steps of 5, SAT 400-1600
        self.fields["det_score"].widget.attrs.update(min=10, max=160, step=5)
        self.fields["sat_score"].widget.attrs.update(min=400, max=1600)


def _student(request):
    student = getattr(request.user, "student", None)
    if student is None:
        raise Http404("No student profile is linked to this account.")
    return student


def _word_count(text):
    return len(re.findall(r"\b\w[\w'’-]*\b", text or ""))


# The review form: every answer is shown as saved, with an Edit button that opens its input.
REVIEW_FIELDS = PortalForm.Meta.fields


def _required(curriculum):
    """Answers needed to submit. DET only for schools that do not teach in English: US high school, IB and A-levels
    students are exempt."""
    required = {"gender", "school_name", "curriculum", "major_1", "self_summary"}
    if curriculum in ("", "no", "other"):
        required.add("det_score")
    return required


def _shown(student):
    """Each saved answer as it reads on the review form ('' when there is none)."""
    def text(value):
        return "" if value is None else str(value)

    return {
        "gender": student.get_gender_display() if student.gender else "", "school_name": student.school_name,
        "det_score": text(student.det_score), "sat_score": text(student.sat_score),
        "curriculum": student.get_curriculum_display() if student.curriculum else "",
        "subject_grades": transcripts.format_grades(student.subject_grades),
        "subject_grades_prev": transcripts.format_grades(student.subject_grades_prev),
        "gpa": text(student.gpa), "gpa_note": student.gpa_note,
        "gpa_weighted": text(student.gpa_weighted), "gpa_weighted_scale": text(student.gpa_weighted_scale),
        "class_top_pct": (dict(transcripts.RANK_CHOICES).get(transcripts.rank_bucket(student.class_top_pct), "")
                          if student.class_top_pct is not None else ""),
        "transcript_note": student.transcript_note, "major_1": student.major_1, "major_2": student.major_2,
        "major_3": student.major_3, "academic_note": student.academic_note, "activities": student.activities,
        "work_experience": student.work_experience, "self_summary": student.self_summary,
    }


def _review_fields(form, student, reopen=()):
    """{name: {"bf", "shown", "grades", "empty", "required", "open"}}: an empty required answer and any answer in
    `reopen` (changed or wrong after a failed submit) start open."""
    curriculum = form.data.get("curriculum", "") if form.is_bound else student.curriculum
    required, shown = _required(curriculum), _shown(student)
    return {name: {"bf": form[name], "shown": shown[name], "empty": not shown[name], "required": name in required,
                   "grades": transcripts.grade_table(getattr(student, name))
                             if name in ("subject_grades", "subject_grades_prev") and getattr(student, name) else None,
                   "open": (not shown[name] and name in required) or name in reopen}
            for name in REVIEW_FIELDS}


def _gpa_errors(post):
    """The unweighted GPA is on a 4.0 scale; the weighted (or school) GPA is on its own scale, and can be a little
    above it (some schools add points for harder courses: 100.8 out of 100), not far above."""
    def number(name):
        try:
            return float(post.get(name) or "")
        except ValueError:
            return None

    gpa, weighted, scale = number("gpa"), number("gpa_weighted"), number("gpa_weighted_scale")
    errors = []
    if gpa is not None and gpa > 4.3:
        errors.append(f"An unweighted GPA is at most 4.0 (you entered {gpa:g}). If {gpa:g} is your weighted GPA, enter "
                      "it under Weighted GPA instead.")
    if weighted is not None and scale is not None and weighted > scale * 1.25:
        errors.append(f"Your GPA ({weighted:g}) is far above its scale ({scale:g}). Please check both numbers.")
    if scale is not None and not 1 <= scale <= 110:
        errors.append(f"A GPA scale of {scale:g}? Please check it. It is usually 4.0, 5.0 or 100.")
    if weighted is not None and scale is None:
        errors.append("Please say what your school's GPA is out of (e.g. 5.0 or 100).")
    return errors


def _fill_unweighted_gpa(student):
    """No unweighted GPA given (e.g. the transcript shows only a weighted one): work it out from the grades."""
    if student.gpa is not None:
        return
    gpa, note = transcripts.compute_gpa([student.subject_grades, student.subject_grades_prev], transcripts.scale(student))
    if gpa is not None:
        student.gpa = gpa
        student.gpa_note = student.gpa_note or note[:300]
        student.save(update_fields=["gpa", "gpa_note", "updated_at"])


def _resolve(typed, colleges):
    """A college name typed under "Other": the college on the list it names, if any ("Harvard", "Rice"), else None."""
    names = {}
    for c in colleges.values():
        for n in (c.name, c.list_name, college_data.display_name(c)):
            if n:
                names.setdefault(n, c)
    found = college_data.match_name(typed, names)
    return names[found] if found else None


def _read_choices(post, colleges, n=N_CHOICES):
    """[(College or None, typed name)] from the form's rows, in order: college_<rank> (a college on the list) or,
    when it is "other", college_<rank>_other (a name typed in). A typed name that names a college on the list becomes that
    college. Empty rows are left out."""
    rows = []
    for rank in range(1, n + 1):
        unitid = post.get(f"college_{rank}", "")
        typed = re.sub(r"\s+", " ", post.get(f"college_{rank}_other", "")).strip()[:200] if unitid in ("other", "") else ""
        college = colleges.get(int(unitid)) if unitid.isdigit() else None
        if college is None and typed:
            college = _resolve(typed, colleges)
        if college:
            rows.append((college, ""))
        elif typed:
            rows.append((None, typed))
    return rows


def _row_key(college, typed):
    return ("c", college.unitid) if college else ("o", norm_name(typed))


def _save_list(student, rows):
    CollegeChoice.objects.bulk_create([CollegeChoice(student=student, college=c, other_name="" if c else typed, rank=i)
                                       for i, (c, typed) in enumerate(rows, start=1)])


def _save_uploads(student, files):
    """Save uploaded transcript files: (errors, [StudentFile]). The file's content must be a photo or a PDF too,
    not only its name."""
    from sources.transcripts import sniff_mime

    errors, saved = [], []
    if len(files) > FILES_PER_UPLOAD:
        return [f"Please choose at most {FILES_PER_UPLOAD} files at a time."], []
    have = student.files.count()
    if have + len(files) > FILES_PER_STUDENT:
        return [f"You can keep at most {FILES_PER_STUDENT} files, and you have {have}. Please remove some first."], []
    folder = settings.STUDENT_FILES_DIR / student.code
    for f in files:
        ext = Path(f.name).suffix.lower()
        if ext not in ALLOWED_UPLOADS:
            errors.append(f"{f.name} could not be uploaded. Only photos (PNG, JPG, HEIC, WEBP) and PDF files can be.")
            continue
        head = f.read(16)
        f.seek(0)
        if sniff_mime(head + b"\0" * 16) is None:
            errors.append(f"{f.name} is not a photo or a PDF inside. Try saving it again as PDF or JPG.")
            continue
        if f.size > settings.STUDENT_UPLOAD_MAX_MB * 1024 * 1024:
            errors.append(f"{f.name} is larger than {settings.STUDENT_UPLOAD_MAX_MB} MB.")
            continue
        folder.mkdir(parents=True, exist_ok=True)
        safe = re.sub(r"[^A-Za-z0-9._-]", "_", Path(f.name).stem)[:60] + ext
        stored = f"{timezone.now():%Y%m%d%H%M%S}_{secrets.token_hex(3)}_{safe}"
        with open(folder / stored, "wb") as out:
            for chunk in f.chunks():
                out.write(chunk)
        saved.append(StudentFile.objects.create(student=student, kind="transcript", file_path=f"{student.code}/{stored}",
                                                original_name=f.name[:255]))
    return errors, saved


def _colleges_for(student):
    """{unitid: College} the student can see and choose (the public demo: its 15 colleges only)."""
    visible = accounts.visible_college_ids(student)
    qs = College.objects.order_by("name")
    return {c.unitid: c for c in (qs.filter(unitid__in=visible) if visible is not None else qs)}


def _recent(times, hours=24):
    """The timestamps (ISO text) of the last `hours` hours."""
    since = (timezone.now() - timedelta(hours=hours)).isoformat()
    return [t for t in times or [] if t > since]


def updates_left(student):
    """(updates of the submitted application left in the last 24 hours, when the next one frees up or None)."""
    recent = sorted(_recent((student.attributes or {}).get("updates")))
    left = max(0, UPDATES_PER_DAY - len(recent))
    return left, (datetime.fromisoformat(recent[0]) + timedelta(hours=24) if not left else None)


def _draft_version(student, saved_rows):
    """Changes whenever the saved answers do: the copy of unsaved answers the form keeps in the browser is dropped
    then (decision 78)."""
    saved = [getattr(student, f) for f in PortalForm._meta.fields] + [_row_key(c, t) for c, t in saved_rows]
    return hashlib.sha256(repr((saved, bool(student.choices_locked_at))).encode()).hexdigest()[:16]


def portal(request):
    """The application form. Before the first submission: Submit, or save and finish later. After it: the answers
    stay editable, and "Update my application" sends them again (at most UPDATES_PER_DAY in any 24 hours)."""
    student = _student(request)
    colleges = _colleges_for(student)
    submitted, locked = bool(student.submitted_at), bool(student.choices_locked_at)
    errors = []
    form = PortalForm(instance=student)
    saved_rows = [(c.college, c.other_name) for c in student.choices.select_related("college").order_by("rank")]
    rows = saved_rows
    draft_version = _draft_version(student, saved_rows)   # before a POST changes the student in memory

    if request.method == "POST":
        action = request.POST.get("action")
        if submitted and action != "submit":
            return redirect("/portal/")
        form = PortalForm(request.POST, instance=student)
        if not locked:   # a locked-in list changes only on the colleges screen, after unlocking it
            rows = _read_choices(request.POST, colleges)
        keys = [_row_key(c, t) for c, t in rows]
        if len(keys) != len(set(keys)):
            errors.append("Each college can be on your list only once.")
        uploads = request.FILES.getlist("transcripts")
        if accounts.is_demo(student):
            if uploads:
                errors.append("Uploads are turned off in the demo. It already has a sample transcript.")
            uploads = []
        else:
            upload_errors, uploads = _save_uploads(student, uploads)
            errors += upload_errors

        if action == "submit":
            data = form.data
            if not data.get("gender"):
                errors.append("Please choose your gender.")
            if not data.get("det_score") and "det_score" in _required(data.get("curriculum", "")):
                errors.append("Please enter your Duolingo English Test score (not needed if your school teaches in "
                              "English, such as a US high school, IB or A-levels).")
            if not data.get("major_1"):
                errors.append("Please enter at least your first choice of major.")
            if not data.get("curriculum"):
                errors.append("Please choose the system your school follows.")
            if not data.get("self_summary"):
                errors.append("Please describe yourself.")
            minimum = 1 if submitted else min(N_RECOMMENDED, len(colleges))   # a smaller college list needs them all
            if len(rows) < minimum:
                errors.append(f"Please choose at least {minimum} college{'s' if minimum != 1 else ''} (you chose "
                              f"{len(rows)}).")
            if len(rows) > N_CHOICES:
                errors.append(f"Your list can have at most {N_CHOICES} colleges.")
            if not data.get("school_name"):
                errors.append("Please enter the name of your school.")
            left, next_at = updates_left(student)
            if submitted and not left:
                errors.append(f"You have updated your application {UPDATES_PER_DAY} times in the last 24 hours. You "
                              f"can update it again after {timezone.localtime(next_at):%B %-d, %H:%M} (UTC).")
        if _word_count(request.POST.get("self_summary")) > 300:
            errors.append("Your description is longer than 300 words.")
        errors += _gpa_errors(request.POST)

        if form.is_valid() and not errors:
            changed = form.has_changed() or [_row_key(c, t) for c, t in rows] != [
                _row_key(c, t) for c, t in saved_rows] or bool(uploads)
            if submitted and not changed:
                return redirect("/portal/?saved=unchanged")
            with transaction.atomic():
                form.save()
                _fill_unweighted_gpa(student)
                if not locked:
                    student.choices.all().delete()
                    _save_list(student, rows)
                if action == "submit":
                    now = timezone.now()
                    attributes = dict(student.attributes or {})
                    if submitted:
                        attributes["updates"] = _recent(attributes.get("updates")) + [now.isoformat()]
                    else:
                        student.submitted_at = now
                    student.attributes = attributes
                    student.save(update_fields=["submitted_at", "attributes"])
            if action == "submit":
                matching.start(student, "update" if submitted else "submit", force=True)
                return redirect(f"/portal/colleges/?{'updated' if submitted else 'submitted'}=1")
            return redirect("/portal/?saved=draft")

    reopen = set(form.changed_data) | set(form.errors) if form.is_bound else set()
    saved_keys = [_row_key(c, t) for c, t in saved_rows]
    shown_rows = rows + [(None, "")] * (N_CHOICES - len(rows))
    left, next_at = updates_left(student)
    profiles = samples.demo_profiles() if accounts.is_demo(student) else []
    return render(request, "colleges/portal/portal.html", {
        "student": student, "username": request.user.username, "name": accounts.stored_name(student),
        "form": form, "errors": errors, "files": student.files.all(),
        "fields": _review_fields(form, student, reopen),
        "choice_edit": [{"rank": i, "college": c, "other": t,
                         "open": not (c or t) or i > len(saved_keys) or saved_keys[i - 1] != _row_key(c, t)}
                        for i, (c, t) in enumerate(shown_rows, start=1)],
        "my_list": [{"college": c, "other": t} for c, t in saved_rows],
        "colleges": colleges.values(), "submitted": submitted, "locked": locked,
        "n_choices": N_CHOICES, "n_recommended": N_RECOMMENDED, "n_minimum": min(N_RECOMMENDED, len(colleges)),
        "more_open": len(rows) > N_RECOMMENDED,
        "autofill": matching.allowed(student) and claude.enabled() and not accounts.is_demo(student),
        "saved": request.GET.get("saved"), "welcome": "welcome" in request.GET, "max_mb": settings.STUDENT_UPLOAD_MAX_MB,
        "max_files": FILES_PER_UPLOAD,
        "updates_left": left, "next_update_at": next_at, "updates_per_day": UPDATES_PER_DAY,
        "draft_version": draft_version,
        "demo_profiles": profiles,
        "demo_picked": next((p for p in profiles if p["key"] == request.GET.get("profile")), None),
    })



@require_POST
def portal_demo_profile(request):
    """The public demo: fill the application with one of the sample profiles (sources/samples.py). The demo then shows
    that profile's saved results."""
    student = _student(request)
    if not accounts.is_demo(student):
        raise Http404
    if not samples.use_demo_profile(student, request.POST.get("profile", "")):
        return redirect("/portal/")
    return redirect(f"/portal/?profile={request.POST['profile']}")

# ---------------------------------------------------------------- transcript autofill

@require_POST
def portal_transcript_autofill(request):
    """Transcript files chosen on the form: save them and read the new ones with Claude Haiku (sources/transcripts.py), one
    request per file, and answer with what to fill in: the grades of the two most recent years, the GPA, the class
    rank and the curriculum, whatever the model's confidence. Nothing is saved to the profile here: the student checks
    the grades, then saves."""
    from sources import transcripts

    student = _student(request)

    def files_out():
        return [{"pk": f.pk, "name": f.original_name, "url": f"/portal/files/{f.pk}/"} for f in student.files.all()]

    def fail(message, saved=False):
        return JsonResponse({"ok": False, "error": message, "files": files_out() if saved else []},
                            status=200 if saved else 400)

    if accounts.is_demo(student):
        return fail("Uploads are turned off in the demo. It already has a sample transcript.")
    errors, saved = _save_uploads(student, request.FILES.getlist("transcripts"))
    if errors:
        return fail(" ".join(errors), saved=bool(saved))
    if not saved:
        return fail("Please choose your transcript files.")
    if not claude.enabled() or not matching.allowed(student):
        return fail("Your files are saved. Reading them automatically is not available yet, so please type your "
                    "grades in.", saved=True)
    read_today = _recent((student.attributes or {}).get("ocr_files"))   # one entry per file the AI read
    left = OCR_FILES_PER_DAY - len(read_today)
    to_read = transcripts.pending_files(student, saved)
    if to_read and left <= 0:
        return fail(f"Your files are saved, but we have already read {OCR_FILES_PER_DAY} files for you today. Please "
                    "type your grades in, or try again tomorrow.", saved=True)
    to_read = to_read[:left]   # the rest wait for tomorrow (the warning below names them as unread)
    if to_read:
        now = timezone.now().isoformat()
        student.attributes = {**(student.attributes or {}), "ocr_files": read_today + [now] * len(to_read)}
        student.save(update_fields=["attributes", "updated_at"])
        transcripts.store(to_read, transcripts.read_files(to_read))

    readings = [f.ocr for f in student.files.filter(kind="transcript")]
    merged = transcripts.merge(readings)
    unread = [f.original_name for f in saved if (f.ocr or {}).get("status") != "read"]
    if not merged["latest"]:
        return fail(f"We could not find grades in {', '.join(unread) or 'your files'}. Please check that it is your "
                    "transcript, or type your grades in.", saved=True)
    gpa, gpa_note = transcripts.compute_gpa([merged["latest"], merged["prev"]], merged["scale"])
    printed = merged["printed_gpa"]
    if printed.get("unweighted") is not None:   # a GPA printed on the transcript beats our calculation
        gpa, gpa_note = printed["unweighted"], gpa_note or "Unweighted GPA as printed on the transcript"
    return JsonResponse({
        "ok": True, "files": files_out(), "labels": merged["labels"],
        "grades_latest": transcripts.format_grades(merged["latest"]), "grades_prev": transcripts.format_grades(merged["prev"]),
        "gpa": f"{gpa:.2f}" if gpa is not None else "", "gpa_note": gpa_note,
        "gpa_weighted": f"{printed['weighted']:.2f}" if printed.get("weighted") is not None else "",
        "gpa_weighted_scale": f"{printed['weighted_out_of']:g}" if printed.get("weighted_out_of") is not None else "",
        "class_top_pct": merged["class_top_pct"] or "", "curriculum": transcripts.CURRICULUM_FOR_SCALE.get(merged["scale"], ""),
        "warning": " ".join(filter(None, [
            f"We could not find grades in {', '.join(unread)}." if unread else "",
            "Some files use a different grading scale and were left out. Please upload transcripts from one school "
            "system, or type the other grades in." if merged["other_scale"] else ""])),
        "one_year": not merged["prev"],
    })


def portal_file(request, pk):
    student = _student(request)
    return file_response(get_object_or_404(StudentFile, pk=pk, student=student))


@require_POST
def portal_file_delete(request, pk):
    student = _student(request)
    if not accounts.is_demo(student):   # the demo's sample transcript stays (its file is the real sample student's)
        f = get_object_or_404(StudentFile, pk=pk, student=student)
        path = (settings.STUDENT_FILES_DIR / f.file_path).resolve()
        if settings.STUDENT_FILES_DIR.resolve() in path.parents and path.exists():
            path.unlink()
        f.delete()
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"ok": not accounts.is_demo(student)})
    return redirect("/portal/")


# ---------------------------------------------------------------- the colleges screen

N_CONSIDER = matching.N_CONSIDER


def _item(source, rating, applying, mine, weaker=4):
    """One college as the colleges screen shows it. source: a CollegeChoice or a CollegeRating. The rating gives the
    fit out of 10 (decision 75) and, for a college that failed a check, the group "not advised"; on the student's own
    list, a fit of `weaker` or less is flagged."""
    from sources import ai_match_fit

    college = source.college if source.college_id else None
    details = (rating.details or {}) if rating else {}
    value = ai_match_fit.fit_value(rating) if rating else None
    return {"name": college.name if college else source.other_name,
            "where": ", ".join(x for x in (college.city, college.state) if x) if college else "typed in by you",
            "college_id": source.college_id or "", "other": "" if college else source.other_name,
            "label": matching.label(rating) if rating else "",
            "comment": rating.comment if rating else "", "excluded": bool(rating and rating.excluded),
            "rank": rating.fit_rank if rating else None, "applying": applying, "mine": mine,
            "fit": value, "group": details.get("group", ""),
            "moved": bool(details.get("moved")) and not mine,
            "weaker_fit": bool(mine and value is not None and value <= weaker),
            "reasons": " and ".join(details.get("reasons") or []) if mine else ""}


def colleges_context(student, visible=None, among=None):
    """Everything the colleges screen shows, also after a change (the tables are drawn again from it). For the demo of
    the counselors' pages: visible, the colleges Consider these may show; among, the students whose lists count."""
    shown, newest = matching.state(student)
    by_college, by_name = applying_counts(among)
    count = lambda x: by_college.get(x.college_id, 0) if x.college_id else by_name.get(norm_name(x.other_name), 0)
    choices = list(student.choices.select_related("college").order_by("rank"))
    ratings = ({matching.key(r): r for r in shown.ratings.select_related("college__profile")} if shown else {})
    chosen = {matching.key(c) for c in choices}
    visible = visible if visible is not None else accounts.visible_college_ids(student)
    ranked = matching.recommendations(shown, chosen, visible) if shown else []
    weaker = matching_rules.load("matching_groups").get("weaker_fit_up_to", 4)
    return {
        "student": student, "locked": bool(student.choices_locked_at), "shown": shown, "newest": newest,
        "overview": matching.overview(shown),
        "mine": [_item(c, ratings.get(matching.key(c)), count(c), True, weaker) for c in choices],
        "consider": [_item(r, r, count(r), False) for r in ranked[:N_CONSIDER]], "n_consider": N_CONSIDER,
        "n_choices": N_CHOICES,
        "n_recommended": N_RECOMMENDED,
        "retries_left": retries_left(student),
        "paused": bool(newest and newest.status == "failed" and (newest.error or "").startswith(ai_common.PAUSED)),
    }


def retries_left(student):
    """How many more times the student can press "Try again" in the last 24 hours."""
    return max(0, RETRIES_PER_DAY - len(_recent((student.attributes or {}).get("retries"))))


def _state_token(student):
    shown, newest = matching.state(student)
    by_college, by_name = applying_counts()
    counts = hashlib.sha256(str(sorted(by_college.items()) + sorted(by_name.items())).encode()).hexdigest()[:12]
    return (f"{shown.pk if shown else 0}:{newest.pk if newest else 0}:{newest.status if newest else ''}:{counts}:"
            f"{student.choices_locked_at}:{list(student.choices.values_list('college_id', 'other_name'))}")


def portal_colleges(request):
    """The student's colleges: their list with each college's fit and comment and how many UGS students are
    applying, "Consider these" (the AI's ranking, without the colleges on the list), and "Lock in your choices"."""
    student = _student(request)
    if not student.submitted_at:
        return redirect("/portal/")
    matching.start(student, "page")   # nothing ran for the current answers yet (e.g. the AI was off): run it now
    if request.GET.get("fragment"):
        return JsonResponse({"html": render_to_string("colleges/portal/_colleges.html", colleges_context(student),
                                                      request=request), "state": _state_token(student)})
    return render(request, "colleges/portal/colleges.html", {
        **colleges_context(student), "name": accounts.stored_name(student),
        "submitted_now": request.GET.get("submitted"), "updated_now": request.GET.get("updated"),
        "error": _error_in_link(request), "state": _state_token(student),
    })


def portal_colleges_state(request):
    """A short token that changes whenever the student's colleges screen would look different; the page polls it."""
    return JsonResponse({"state": _state_token(_student(request))})


ERROR_SALT = "portal-error"


def _error_in_link(request):
    """The error message the page was sent back with (without JavaScript; _answer). It is signed, so a link made by
    someone else cannot put its own text in the red box on a student's page."""
    try:
        return signing.loads(request.GET.get("error", ""), salt=ERROR_SALT, max_age=300)
    except signing.BadSignature:
        return ""


def _answer(request, student, error=""):
    """After a change on the colleges screen: JSON with the tables drawn again, or (without JavaScript) back to it."""
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"ok": not error, "error": error, "state": _state_token(student),
                             "html": render_to_string("colleges/portal/_colleges.html", colleges_context(student),
                                                      request=request)}, status=400 if error else 200)
    from urllib.parse import urlencode

    return redirect("/portal/colleges/" + (f"?{urlencode({'error': signing.dumps(error, salt=ERROR_SALT)})}"
                                           if error else ""))


@require_POST
def portal_list_change(request):
    """Move a college between "Consider these" and the student's list: add it to the end of the list, or remove it;
    or move it up or down within the list (action=move, position=<its new rank>). A college on UGS's list
    (college=<unitid>), or one the student typed in that the AI rated (other=<name>). At most N_CHOICES colleges, at
    least one; not while the list is locked in."""
    student = _student(request)
    action = request.POST.get("action")
    college_id = request.POST.get("college", "")
    college = College.objects.filter(unitid=int(college_id)).first() if college_id.isdigit() else None
    other = re.sub(r"\s+", " ", request.POST.get("other", "")).strip()[:200]
    if not student.submitted_at:
        return _answer(request, student, "Submit your application first.")
    if student.choices_locked_at:
        return _answer(request, student, "Your choices are locked in. Unlock them to make changes.")
    if action not in ("add", "remove", "move") or not (college or other):
        return _answer(request, student, "Something went wrong. Please reload the page.")
    if college and college.unitid not in _colleges_for(student):
        return _answer(request, student, "This college is not part of the demo.")
    target = ("c", college.unitid) if college else ("o", norm_name(other))
    with transaction.atomic():
        choices = list(student.choices.select_related("college").order_by("rank"))
        keys = [matching.key(c) for c in choices]
        if action == "add" and target not in keys:
            if len(choices) >= N_CHOICES:
                return _answer(request, student, f"Your list already has {N_CHOICES} colleges, the most it can have. "
                                                 "Remove one first.")
            if not college:   # a typed-in college comes back only if the AI rated it
                shown, _ = matching.state(student)
                rated = shown and next((r for r in shown.ratings.filter(college__isnull=True)
                                        if norm_name(r.other_name) == target[1]), None)
                if not rated:
                    return _answer(request, student, "Add new colleges in your application (My application tab).")
                other = rated.other_name
            rows = [(c.college, c.other_name) for c in choices] + [(college, "" if college else other)]
        elif action == "remove" and target in keys:
            if len(choices) == 1:
                return _answer(request, student, "Keep at least one college on your list.")
            rows = [(c.college, c.other_name) for c, k in zip(choices, keys) if k != target]
        elif action == "move" and target in keys and request.POST.get("position", "").isdigit():
            rows = [(c.college, c.other_name) for c in choices]
            moved = rows.pop(keys.index(target))
            rows.insert(min(max(int(request.POST["position"]), 1), len(choices)) - 1, moved)
        else:
            return _answer(request, student)
        student.choices.all().delete()
        _save_list(student, rows)
    return _answer(request, student)


@require_POST
def portal_lock(request):
    """"Lock in your choices": the student tells UGS college counseling they are applying to the colleges on their
    list (counselors see it on the Students tab, and COUNSELING_EMAIL, if set, gets an email). They can unlock it and
    change the list at any time."""
    student = _student(request)
    action = request.POST.get("action")
    if not student.submitted_at:
        return _answer(request, student, "Submit your application first.")
    if action == "lock" and not student.choices_locked_at:
        choices = list(student.choices.select_related("college").order_by("rank"))
        if not choices:
            return _answer(request, student, "Add at least one college to your list first.")
        student.choices_locked_at = timezone.now()
        student.save(update_fields=["choices_locked_at", "updated_at"])
        if settings.COUNSELING_EMAIL and not accounts.is_demo(student):
            send_mail(f"{student.code} locked in {len(choices)} colleges",
                      f"{student.code} (@{request.user.username}) locked in their college list:\n\n"
                      + "\n".join(f"{c.rank}. {c.name}{'' if c.college_id else ' (typed in)'}" for c in choices)
                      + "\n\nStudents tab: they are marked as applying.",
                      settings.DEFAULT_FROM_EMAIL, [settings.COUNSELING_EMAIL])
    elif action == "unlock" and student.choices_locked_at:
        student.choices_locked_at = None
        student.save(update_fields=["choices_locked_at", "updated_at"])
    return _answer(request, student)


@require_POST
def portal_retry(request):
    """"Try again" after the AI failed for the student's current answers: at most RETRIES_PER_DAY in any 24 hours, and
    not while the reviews are paused (ai_common.paused: the AI keeps failing)."""
    student = _student(request)
    _, newest = matching.state(student)
    if (student.submitted_at and newest and newest.status == "failed" and retries_left(student)
            and not ai_common.paused()):
        student.attributes = {**(student.attributes or {}),
                              "retries": _recent((student.attributes or {}).get("retries")) + [timezone.now().isoformat()]}
        student.save(update_fields=["attributes", "updated_at"])
        matching.start(student, "retry", force=True)
    return redirect("/portal/colleges/")
