"""Staff pages: the college list (vibe, UGS students applying), students, the AI's results, UGS's past results.

Every page requires login (LoginRequiredMiddleware). Profile edits go through sources.college_data.set_field with source
"manual", so imports never overwrite them and FieldHistory shows who changed what.
"""

import json
from decimal import Decimal

from django import forms
from django.conf import settings
from django.db.models import Count
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.views.decorators.http import require_POST

from colleges.columns import BY_KEY, CHOICE_ORDER, ordered_columns, save_order, settings_by_key
from colleges.forms import ColumnSettingForm, SubjectGradesField, profile_form_class
from colleges.models import (AIAnswer, College, CollegeProfile, FieldHistory, SourceRecord, Student, StudentFile,
                             StudentIdentity)
from sources.college_data import get_profile, latest_sources, set_field
from sources.students import applying_counts, listed_counts

SOURCE_LABELS = {"ai": "AI (Claude)", "manual": "Edited by hand", "ugs": "UGS results", "hubspot": "HubSpot"}
PROFILE_FIELDS = ("vibe", "ugs_admits", "apib_preference", "apib_rationale", "olympiad_preference",
                  "olympiad_rationale", "hubspot_feedback")


def hubspot_items(college_id=None):
    """{unitid: [SourceRecord]} of HubSpot calls/notes/meetings/tasks, newest first (counselors only)."""
    from collections import defaultdict

    qs = SourceRecord.objects.filter(source="hubspot").exclude(kind="hubspot_company")
    if college_id is not None:
        qs = qs.filter(college_id=college_id)
    out = defaultdict(list)
    for r in qs.only("id", "college_id", "kind", "title", "raw_text", "raw_json"):
        out[r.college_id].append(r)
    for items in out.values():
        items.sort(key=lambda r: (r.raw_json or {}).get("timestamp") or "", reverse=True)
    return out


def render_cell(col, college, profile, provenance, counts, notes=(), full=False):
    """{'html', 'sort'} for one dashboard cell. full=True shows texts untruncated (college page)."""
    source = next((provenance.get((college.unitid, f)) for f in col.fields if provenance.get((college.unitid, f))), None)
    applying, listed = counts[0].get(college.unitid, 0), counts[1].get(college.unitid, 0)
    html = render_to_string("colleges/staff/_cell.html", {
        "col": col, "college": college, "p": profile, "source": source, "hubspot_items": notes,
        "source_label": SOURCE_LABELS.get(source.source, source.source) if source else "",
        "short": 100000 if full else 140, "long": 100000 if full else 260, "applying": applying, "listed": listed,
    })
    if col.kind == "applying":
        sort = applying
    elif col.kind == "hubspot":
        sort = len(notes)
    elif col.kind == "choice":
        sort = CHOICE_ORDER.get(getattr(profile, col.fields[0]), "")
    else:
        sort = (getattr(profile, col.fields[0]) or "").lower()[:40]
    return {"html": html, "sort": sort}


def _counts():
    """(applying: {unitid: students with a locked-in list}, listed: {unitid: submitted students with it on their list})."""
    return applying_counts()[0], listed_counts()


def dashboard(request):
    colleges = list(College.objects.order_by("name"))
    profiles = {p.college_id: p for p in CollegeProfile.objects.all()}
    for c in colleges:
        if c.unitid not in profiles:
            profiles[c.unitid] = get_profile(c)
    cols = ordered_columns()
    visible = [(c, s) for c, s in cols if s.visible]
    provenance, counts, notes = latest_sources(), _counts(), hubspot_items()
    rows = [{"college": c, "cells": [dict(render_cell(col, c, profiles[c.unitid], provenance, counts,
                                                      notes.get(c.unitid, [])), col=col)
                                     for col, _ in visible]} for c in colleges]
    return render(request, "colleges/staff/dashboard.html", {
        "columns": visible, "hidden": [s for c, s in cols if not s.visible], "rows": rows,
        "hidden_keys": json.dumps([s.key for c, s in cols if not s.visible]), "sources": SOURCE_LABELS,
    })


def cell_edit(request, unitid, key):
    college = get_object_or_404(College, unitid=unitid)
    col = BY_KEY.get(key)
    if col is None or not col.fields:
        raise Http404
    profile = get_profile(college)
    FormClass = profile_form_class(col.fields)
    if request.method == "POST":
        form = FormClass(request.POST, instance=CollegeProfile.objects.get(pk=profile.pk))
        if form.is_valid():
            user = request.user.get_username()
            for field in form.changed_data:
                set_field(college, field, form.cleaned_data[field], FieldHistory.SOURCE_MANUAL,
                          "Edited on the dashboard", user=user)
            profile.refresh_from_db()
            return JsonResponse(render_cell(col, college, profile, latest_sources([unitid]), _counts(),
                                            hubspot_items(unitid).get(unitid, []), full=request.GET.get("full") == "1"))
        status = 400
    else:
        form = FormClass(instance=profile)
        status = 200
    history = FieldHistory.objects.filter(college=college, field__in=col.fields)[:8]
    setting = settings_by_key()[col.key]
    return render(request, "colleges/staff/_edit_form.html", {
        "form": form, "title": f"{college.name}: {setting.label}", "help": setting.description,
        "action": request.get_full_path(), "history": history, "sources": SOURCE_LABELS,
    }, status=status)


def column_edit(request, key):
    if key not in BY_KEY:
        raise Http404
    setting = settings_by_key()[key]
    if request.method == "POST":
        form = ColumnSettingForm(request.POST, instance=setting)
        if form.is_valid():
            form.save()
            return JsonResponse({"label": setting.label, "description": setting.description, "visible": setting.visible})
        status = 400
    else:
        form = ColumnSettingForm(instance=setting)
        status = 200
    return render(request, "colleges/staff/_edit_form.html", {
        "form": form, "title": f"Column: {setting.label}", "action": request.path,
        "help": "Rename the column, change its description, or hide it. Changes apply for everyone.",
    }, status=status)


@require_POST
def column_order(request):
    """Save the column order after a drag-and-drop on the dashboard header."""
    save_order(json.loads(request.body or "[]"))
    return JsonResponse({"ok": True})


def college_detail(request, unitid):
    college = get_object_or_404(College, unitid=unitid)
    profile = get_profile(college)
    provenance, counts = latest_sources([unitid]), _counts()
    notes = hubspot_items(unitid).get(unitid, [])
    cells = [{"col": col, "setting": setting, **render_cell(col, college, profile, provenance, counts, notes, full=True)}
             for col, setting in ordered_columns() if col.kind != "hubspot"]
    return render(request, "colleges/staff/college.html", {
        "college": college, "profile": profile, "cells": cells, "admits": sorted((profile.ugs_admits or {}).items()),
        "hubspot": notes,
        "ai_answers": AIAnswer.objects.filter(college=college)[:6],
        "history": FieldHistory.objects.filter(college=college, field__in=PROFILE_FIELDS)[:40],
        "sources": SOURCE_LABELS,
    })


# ---------------------------------------------------------------- students

def render_student_cell(col, st, full=False):
    html = render_to_string("colleges/staff/_student_cell.html", {
        "col": col, "s": st, "short": 100000 if full else 140, "long": 100000 if full else 260,
    })
    first = getattr(st, col.fields[0])
    if isinstance(first, dict):
        sort = len(first)
    elif first in (None, ""):
        sort = ""
    elif isinstance(first, (int, float, Decimal)):
        sort = float(first)
    else:
        sort = str(first).lower()[:40]
    return {"html": html, "sort": sort}


def _student_name(st):
    from sources.students import decrypt

    identity = getattr(st, "identity", None)
    return decrypt(identity.name_encrypted) if identity else ""


def _latest_matches(students):
    """{student pk: the newest finished AIMatch}."""
    from colleges.models import AIMatch

    out = {}
    for m in AIMatch.objects.filter(student__in=students, status="done").order_by("created_at", "id"):
        out[m.student_id] = m
    return out


def students_page(request):
    from colleges.columns import student_columns

    cols = student_columns()
    students = list(Student.objects.select_related("identity", "user").annotate(n_files=Count("files", distinct=True))
                    .prefetch_related("choices__college"))
    matches = _latest_matches(students)
    rows = [{"s": st, "name": _student_name(st), "match": matches.get(st.pk), "choices": list(st.choices.all()),
             "cells": [dict(render_student_cell(c, st), col=c) for c in cols]} for st in students]
    rows.sort(key=lambda r: r["name"].lower())
    return render(request, "colleges/staff/students.html", {"rows": rows, "columns": cols})


def student_cell_edit(request, code, key):
    from colleges.columns import STUDENT_COLUMNS

    st = get_object_or_404(Student, code=code)
    col = STUDENT_COLUMNS.get(key)
    if col is None:
        raise Http404
    FormClass = forms.modelform_factory(
        Student, fields=list(col.fields),
        widgets={f: forms.Textarea(attrs={"rows": 5}) for f in col.fields
                 if Student._meta.get_field(f).get_internal_type() == "TextField"},
        field_classes={f: SubjectGradesField for f in col.fields if f in ("subject_grades", "subject_grades_prev")})
    if request.method == "POST":
        form = FormClass(request.POST, instance=st)
        if form.is_valid():
            st = form.save()
            return JsonResponse(render_student_cell(col, st, full=request.GET.get("full") == "1"))
        status = 400
    else:
        form = FormClass(instance=st)
        status = 200
    help_text = col.description + (" The AI evaluates the student again when they next open their colleges, or "
                                   "when you press Run again on the Match tab." if st.submitted_at else "")
    return render(request, "colleges/staff/_edit_form.html", {
        "form": form, "title": f"{_student_name(st) or st.code}: {col.label}", "help": help_text,
        "action": request.get_full_path(),
    }, status=status)


class StudentNameForm(forms.Form):
    name = forms.CharField(max_length=200, help_text="Stored encrypted; never sent to AI models.")


def student_name_edit(request, code=None):
    """Edit a student's name, or create a new student when code is None."""
    from sources.students import MissingKey, encrypt

    st = get_object_or_404(Student, code=code) if code else None
    if request.method == "POST":
        form = StudentNameForm(request.POST)
        if form.is_valid():
            try:
                token = encrypt(form.cleaned_data["name"].strip())
            except MissingKey:
                form.add_error(None, "STUDENT_DATA_KEY is not set in .env, so names cannot be stored.")
            else:
                st = st or Student.objects.create()
                identity, _ = StudentIdentity.objects.get_or_create(student=st)
                identity.name_encrypted = token
                identity.save()
                return JsonResponse({"reload": True})
        status = 400
    else:
        form = StudentNameForm(initial={"name": _student_name(st) if st else ""})
        status = 200
    return render(request, "colleges/staff/_edit_form.html", {
        "form": form, "title": "Add a student" if st is None else f"Name of {st.code}",
        "help": "Names are stored encrypted and never sent to AI models.", "action": request.path,
    }, status=status)


@require_POST
def student_delete(request, code):
    from sources.students import delete_student

    delete_student(get_object_or_404(Student, code=code))
    return redirect("/students/")


def student_detail(request, code):
    from colleges.columns import student_columns

    st = get_object_or_404(Student.objects.select_related("identity"), code=code)
    cells = [dict(render_student_cell(c, st, full=True), col=c) for c in student_columns()]
    return render(request, "colleges/staff/student.html", {
        "s": st, "name": _student_name(st), "cells": cells, "files": st.files.all(),
        "choices": st.choices.select_related("college"),
    })


def student_file(request, code, pk):
    """Serve a student's file (login required). Only paths inside data/students/ are allowed."""
    f = get_object_or_404(StudentFile, pk=pk, student__code=code)
    base = settings.STUDENT_FILES_DIR.resolve()
    path = (base / f.file_path).resolve()
    if base not in path.parents or not path.exists():
        raise Http404
    return FileResponse(open(path, "rb"), filename=f.original_name or path.name)


# ---------------------------------------------------------------- match

def match_page(request):
    """Each student's evaluation by the AI: their list as they see it, "Consider these", every college's rating and
    comment, the academic level, and exactly what was sent."""
    from colleges.views_portal import colleges_context
    from sources import ai_match, ai_match_scale, claude
    from sources.students import norm_name

    students = sorted(((st, _student_name(st)) for st in Student.objects.filter(submitted_at__isnull=False)
                       .select_related("identity")), key=lambda x: x[1].lower())
    code = request.GET.get("student")
    student = next((st for st, _ in students if st.code == code), None) or (students[0][0] if students else None)
    ctx = {"students": students, "student": student, "n_students": Student.objects.count(),
           "n_submitted": len(students), "model": claude.model()}
    if student:
        ctx.update(colleges_context(student))
        shown = ctx["shown"]
        ctx.update(student_name=_student_name(student),
                   all_ratings=sorted(shown.ratings.select_related("college"),
                                      key=lambda r: ({"high": 0, "medium": 1, "low": 2}[r.likelihood], r.fit_rank or 999))
                   if shown else [],
                   listed={r.pk for r in shown.ratings.all() if ai_match.key(r) in
                           {ai_match.key(c) for c in student.choices.all()}} if shown else set(), runs=student.ai_matches.all()[:10],
                   cost=claude.cost(shown.usage, shown.model) if shown else 0, available=ai_match.available(student))
        # a run of the experiment (ai_match_scale.save_match): each college's chance, fit, admit rate and reason
        info = ai_match_scale.details(shown)
        if info:
            for r in ctx["all_ratings"]:
                r.scale = info.get(ai_match.key(r))
            for x in ctx["mine"] + ctx["consider"]:
                x["scale"] = info.get(("c", x["college_id"]) if x["college_id"] else ("o", norm_name(x["other"])))
            ctx["experiment"] = shown.response
    return render(request, "colleges/staff/match.html", ctx)


@require_POST
def match_rerun(request, code):
    """Ask the AI again for one student (e.g. after an edit on the Students tab)."""
    from sources import ai_match

    student = get_object_or_404(Student, code=code)
    ai_match.start(student, "staff", force=True)
    return redirect(f"/match/?student={code}")


def ugs_results(request):
    """UGS's admissions results by college and year: our colleges and the others in the team's sheet."""
    from sources import college_data

    stored = college_data.stored_table()
    if not stored:
        return render(request, "colleges/staff/ugs_results.html", {"rows": [], "years": []})
    years = [str(y) for y in stored["years"]]
    ours = {c.unitid: c for c in College.objects.all()}
    applying = applying_counts()[0]
    rows, seen = [], set()
    for name, admits in stored["colleges"].items():
        college = ours.get(stored["unitids"].get(name))
        if college:
            seen.add(college.unitid)
        rows.append({"name": college.name if college else name.rstrip("* ").strip(), "college": college,
                     "admits": [admits.get(y, 0) for y in years]})
    for unitid, college in ours.items():   # on our list, never in the sheet
        if unitid not in seen:
            rows.append({"name": college.name, "college": college, "admits": [0] * len(years)})
    for r in rows:
        r["total"] = sum(r["admits"])
        r["applying"] = applying.get(r["college"].unitid, 0) if r["college"] else None
    rows.sort(key=lambda r: (-r["total"], r["name"]))
    totals = [sum(r["admits"][i] for r in rows) for i in range(len(years))]
    return render(request, "colleges/staff/ugs_results.html", {
        "rows": rows, "years": years, "totals": totals, "grand_total": sum(totals), "file": stored["file"],
        "n_ours": sum(1 for r in rows if r["college"]),
    })
