"""Staff pages: the college list (vibe, UGS students applying), students, the matching's results, UGS's past results.

Every page requires login (LoginRequiredMiddleware). Profile edits go through sources.college_data.set_field with source
"manual", so imports never overwrite them and FieldHistory shows who changed what.

The demo of the counselors' pages (accounts.DEMO_STAFF_USERNAME, decision 77) sees the same pages on its own database
(sources/demo_admin.py: the five sample profiles, the colleges they need, made-up HubSpot notes). On top of that, its
Colleges pages show only the demo's 15 colleges (_colleges), and it has no "HubSpot AI feedback" column (_columns).
"""

import json
from decimal import Decimal

from django import forms
from django.db.models import Count, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.views.decorators.http import require_POST

from colleges.columns import BY_KEY, CHOICE_ORDER, ordered_columns, save_order, settings_by_key
from colleges.forms import ColumnSettingForm, SubjectGradesField, profile_form_class
from colleges.models import (AIAnswer, College, CollegeFacts, CollegeProfile, CollegeProgram, FieldHistory,
                             SourceRecord, Student, StudentFile, StudentIdentity, TypedCollege)
from sources.college_data import get_profile, latest_sources, set_field
from sources import accounts, samples
from sources.students import applying_counts, listed_counts

SOURCE_LABELS = {"ai": "AI (Claude)", "manual": "Edited by hand", "ugs": "UGS results", "hubspot": "HubSpot"}
PROFILE_FIELDS = ("vibe", "ugs_admits", "apib_preference", "apib_rationale", "olympiad_preference",
                  "olympiad_rationale", "hubspot_feedback")


NOT_IN_DEMO = ("hubspot_feedback",)   # columns the demo of the counselors' pages does not show


# ---------------------------------------------------------------- the demo (decision 77)

def _demo(request):
    return accounts.is_demo_staff(request.user)


def _colleges(request):
    """The colleges on the Colleges pages: all of them; for the demo, its 15 (its database also has the colleges on
    its students' lists and their suggestions, for the Match tab)."""
    qs = College.objects.all()
    return qs.filter(unitid__in=accounts.DEMO_COLLEGES) if _demo(request) else qs


def _among(request):
    """Whose lists the counts ("UGS students applying", "on n lists") count: real students; for the demo, its own
    (sample students otherwise never count)."""
    return Student.objects.all() if _demo(request) else None


def _columns(request):
    """[(Column, ColumnSetting)] in display order; the demo has no AI fact-check of HubSpot notes."""
    cols = ordered_columns()
    return [(c, s) for c, s in cols if c.key not in NOT_IN_DEMO] if _demo(request) else cols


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
    facts, programs = None, {}
    if col.kind.startswith("facts"):
        facts = CollegeFacts.objects.filter(college=college).first() if not hasattr(college, "_facts") else college._facts
        if col.kind == "facts_majors":
            rows = getattr(college, "_programs", None)
            rows = rows if rows is not None else list(college.programs.all())
            programs = {"ipeds": sum(1 for p in rows if p.source == "ipeds"),
                        "niche": sorted((p for p in rows if p.source == "niche" and p.niche_rank),
                                        key=lambda p: p.niche_rank)}
    html = render_to_string("colleges/staff/_cell.html", {
        "col": col, "college": college, "p": profile, "source": source, "hubspot_items": notes,
        "source_label": SOURCE_LABELS.get(source.source, source.source) if source else "",
        "short": 100000 if full else 140, "long": 100000 if full else 260, "applying": applying, "listed": listed,
        "facts": facts, "programs": programs, "top": 100 if full else 3, "full": full,
    })
    if col.kind == "applying":
        sort = applying
    elif col.kind == "facts_tests":
        sort = facts.sat_p75 or 0 if facts else 0
    elif col.kind == "facts_det":
        sort = facts.det_minimum or facts.det_recommended or 0 if facts else 0
    elif col.kind == "facts_majors":
        sort = programs["ipeds"]
    elif col.kind == "hubspot":
        sort = len(notes)
    elif col.kind == "choice":
        sort = CHOICE_ORDER.get(getattr(profile, col.fields[0]), "")
    else:
        sort = (getattr(profile, col.fields[0]) or "").lower()[:40]
    return {"html": html, "sort": sort}


def render_typed_cell(col, tc):
    """A dashboard cell for a college a student typed in (decision 75): Haiku's facts in the fact columns, "—" in the
    others (no vibe, no UGS results: these colleges are not on UGS's list)."""
    if col.kind in ("facts_tests", "facts_det"):
        html = render_to_string("colleges/staff/_cell.html", {"col": col, "facts": tc if tc.found else None,
                                                               "short": 140, "programs": {}})
    else:
        html = '<span class="muted">—</span>'
    sort = (tc.sat_p75 or 0) if col.kind == "facts_tests" else (tc.det_minimum or 0) if col.kind == "facts_det" else ""
    return {"html": html, "sort": sort, "col": col}


def _counts(request):
    """(applying: {unitid: students with a locked-in list}, listed: {unitid: submitted students with it on their list})."""
    return applying_counts(_among(request))[0], listed_counts(_among(request))


def dashboard(request):
    demo = _demo(request)
    colleges = list(_colleges(request).order_by("name"))
    facts = {f.college_id: f for f in CollegeFacts.objects.all()}
    programs = {}
    for p in CollegeProgram.objects.all():
        programs.setdefault(p.college_id, []).append(p)
    for c in colleges:   # the read-only fact columns, without a query per cell
        c._facts, c._programs = facts.get(c.unitid), programs.get(c.unitid, [])
    profiles = {p.college_id: p for p in CollegeProfile.objects.all()}
    for c in colleges:
        if c.unitid not in profiles:
            profiles[c.unitid] = get_profile(c)
    cols = _columns(request)
    visible = [(c, s) for c, s in cols if s.visible]
    provenance, counts, notes = latest_sources(), _counts(request), hubspot_items()
    rows = [{"college": c, "cells": [dict(render_cell(col, c, profiles[c.unitid], provenance, counts,
                                                      notes.get(c.unitid, [])), col=col)
                                     for col, _ in visible]} for c in colleges]
    # the colleges students typed in; the demo shows only its 15 (decision 77)
    typed_rows = [] if demo else [{"college": tc, "cells": [render_typed_cell(col, tc) for col, _ in visible]}
                                  for tc in TypedCollege.objects.all()]
    return render(request, "colleges/staff/dashboard.html", {
        "columns": visible, "hidden": [s for c, s in cols if not s.visible], "rows": rows, "typed_rows": typed_rows,
        "hidden_keys": json.dumps([s.key for c, s in cols if not s.visible]), "sources": SOURCE_LABELS,
    })


def cell_edit(request, unitid, key):
    college = get_object_or_404(_colleges(request), unitid=unitid)
    col = BY_KEY.get(key)
    if col is None or not col.fields or (_demo(request) and key in NOT_IN_DEMO):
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
            return JsonResponse(render_cell(col, college, profile, latest_sources([unitid]), _counts(request),
                                            hubspot_items(unitid).get(unitid, []),
                                            full=request.GET.get("full") == "1"))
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
    if key not in BY_KEY or (_demo(request) and key in NOT_IN_DEMO):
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
    """Save the column order after a drag-and-drop on the dashboard header: a JSON list of column keys (anything
    else is refused, not a crash)."""
    try:
        keys = json.loads(request.body or "[]")
    except ValueError:
        keys = None
    if not isinstance(keys, list):
        return JsonResponse({"ok": False}, status=400)
    save_order([k for k in keys if isinstance(k, str)])
    return JsonResponse({"ok": True})


def college_detail(request, unitid):
    college = get_object_or_404(_colleges(request), unitid=unitid)
    profile = get_profile(college)
    provenance, counts = latest_sources([unitid]), _counts(request)
    notes = hubspot_items(unitid).get(unitid, [])
    cells = [{"col": col, "setting": setting,
              **render_cell(col, college, profile, provenance, counts, notes, full=True)}
             for col, setting in _columns(request) if col.kind != "hubspot"]
    return render(request, "colleges/staff/college.html", {
        "college": college, "profile": profile, "cells": cells, "admits": sorted((profile.ugs_admits or {}).items()),
        "hubspot": notes,
        "ai_answers": AIAnswer.objects.filter(college=college)[:6],
        "history": FieldHistory.objects.filter(college=college, field__in=PROFILE_FIELDS)[:40],
        "sources": SOURCE_LABELS,
    })


# ---------------------------------------------------------------- students

ACADEMIC_ORDER = {"excellent_academically": 3, "solid_academically": 2, "weak_academically": 1}


def render_student_cell(col, st, full=False):
    applicant = None
    if col.kind in ("s_academic", "s_tests"):   # recomputed here when the answers changed (no AI)
        from sources import strength

        applicant = strength.refresh(st)
    html = render_to_string("colleges/staff/_student_cell.html", {
        "col": col, "s": st, "short": 100000 if full else 140, "long": 100000 if full else 260,
        "applicant": applicant, "full": full,
    })
    if col.kind == "s_academic":
        return {"html": html, "sort": ACADEMIC_ORDER.get(applicant.academic_level, "")}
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
    students = list(Student.objects.select_related("identity", "user", "applicant")
                    .annotate(n_files=Count("files", distinct=True)).prefetch_related("choices__college"))
    matches = _latest_matches(students)
    _mark_unresolved(students)
    rows = [{"s": st, "name": _student_name(st), "match": matches.get(st.pk), "choices": list(st.choices.all()),
             "kind": student_kind(st), "journey": student_journey(st),
             "cells": [dict(render_student_cell(c, st), col=c) for c in cols]}
            for st in students]
    rows.sort(key=lambda r: r["name"].lower())
    return render(request, "colleges/staff/students.html", {"rows": rows, "columns": cols,
                                                            "hide_beta": hide_beta(request)})


def student_kind(st):
    """For the Students tab's filter "Sort by role", as the status badge says it (_status.html): beta, tester or
    applicant."""
    return st.cohort if st.cohort in ("beta", "tester") else "applicant"


def student_journey(st):
    """For the Students tab's filter "Sort by user journey": not submitted, submitted (not locked in) or locked."""
    return "locked" if st.choices_locked_at else "submitted" if st.submitted_at else "none"


def _mark_unresolved(students):
    """st.sheet_unresolved: why the student's name matches no row (or two) of the team's Google Sheet, from its last
    sync (sources/sheets.py), for the red "Unresolved" badge; "" otherwise."""
    from sources import sheets
    reasons = sheets.unresolved()
    for st in students:
        st.sheet_unresolved = reasons.get(st.code, "")


def hide_beta(request):
    """The counselor's choice to hide the beta testers on the Students tab and from the Match tab's list."""
    return bool(request.session.get("hide_beta"))


@require_POST
def students_hide_beta(request):
    request.session["hide_beta"] = request.POST.get("hide") == "1"
    return JsonResponse({"hide_beta": hide_beta(request)})


DET_CHOICES = [("", "Decided by the rule"), ("yes", "Not needed (left out of the DET check)"),
               ("no", "Needed (checked)")]


def student_cell_edit(request, code, key):
    from colleges.columns import STUDENT_COLUMNS
    from sources import strength

    st = get_object_or_404(Student, code=code)
    col = STUDENT_COLUMNS.get(key)
    if col is None or not col.fields:
        raise Http404
    FormClass = forms.modelform_factory(
        Student, fields=list(col.fields),
        widgets={f: forms.Textarea(attrs={"rows": 5}) for f in col.fields
                 if Student._meta.get_field(f).get_internal_type() == "TextField"},
        field_classes={f: SubjectGradesField for f in col.fields if f in ("subject_grades", "subject_grades_prev")})
    initial = {}
    if col.kind == "s_tests":   # a counselor can say the student needs no DET (sources/strength.set_override)
        FormClass = type("TestsForm", (FormClass,), {"det_exempt": forms.ChoiceField(
            label="DET needed?", required=False, choices=DET_CHOICES,
            help_text="By the rule, a US high school, IB or A-levels student with no DET score needs none. The "
                      "matching's DET check follows this.")})
        value = (strength.refresh(st).overrides.get("det_exempt") or {}).get("value")
        initial["det_exempt"] = {True: "yes", False: "no"}.get(value, "")
    if request.method == "POST":
        form = FormClass(request.POST, instance=st, initial=initial)
        if form.is_valid():
            st = form.save()
            if "det_exempt" in form.changed_data:
                choice = form.cleaned_data["det_exempt"]
                strength.set_override(st, "det_exempt", (choice == "yes") if choice else None,
                                      request.user.get_username())
            return JsonResponse(render_student_cell(col, st, full=request.GET.get("full") == "1"))
        status = 400
    else:
        form = FormClass(instance=st, initial=initial)
        status = 200
    help_text = col.description + (" The AI evaluates the student again when they next open their colleges, or "
                                   "when you press Run again on the Match tab."
                                   if st.submitted_at and not _demo(request) else "")
    return render(request, "colleges/staff/_edit_form.html", {
        "form": form, "title": f"{_student_name(st) or st.code}: {col.label}", "help": help_text,
        "action": request.get_full_path(),
    }, status=status)


class StudentNameForm(forms.Form):
    name = forms.CharField(max_length=200, help_text="Stored encrypted and never sent to AI models.")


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
    _mark_unresolved([st])
    cells = [dict(render_student_cell(c, st, full=True), col=c) for c in student_columns()]
    return render(request, "colleges/staff/student.html", {
        "s": st, "name": _student_name(st), "cells": cells, "files": st.files.all(),
        "choices": st.choices.select_related("college"),
    })


def student_file(request, code, pk):
    """Serve a student's file to counselors (sources/students.file_response)."""
    from sources.students import file_response

    return file_response(get_object_or_404(StudentFile, pk=pk, student__code=code))


# ---------------------------------------------------------------- match

def match_page(request):
    """Each student's evaluation by the AI: their list as they see it, "Consider these", every college's rating and
    comment, the academic level, and exactly what was sent."""
    from colleges.views_portal import colleges_context
    from sources import achievements, ai_match_fit, claude, matching
    from sources.students import norm_name

    demo, pool = _demo(request), Student.objects.all()
    code = request.GET.get("student")
    if hide_beta(request):   # the Students tab's toggle; a beta tester asked for by a link still shows
        pool = pool.exclude(Q(cohort="beta") & ~Q(code=code))
    students = sorted(((st, _student_name(st)) for st in pool.filter(submitted_at__isnull=False)
                       .select_related("identity")), key=lambda x: x[1].lower())
    student = next((st for st, _ in students if st.code == code), None) or (students[0][0] if students else None)
    ctx = {"students": students, "student": student, "model": claude.model(), "demo": demo}
    if student:
        visible = None
        if demo:   # as on the student demo: its 15 colleges, the student's list and a few more suggestions
            visible = samples.demo_visible_ids(student)
        ctx.update(colleges_context(student, visible=visible, among=_among(request)))
        shown = ctx["shown"]
        ratings = [r for r in shown.ratings.select_related("college")
                   if visible is None or r.college_id is None or r.college_id in visible] if shown else []
        chosen = {matching.key(c) for c in student.choices.all()}
        ctx.update(student_name=_student_name(student),
                   all_ratings=sorted(ratings, key=lambda r: r.fit_rank or 999),
                   listed={r.pk for r in ratings if matching.key(r) in chosen}, runs=student.ai_matches.all()[:10],
                   available=matching.available(student) and not demo)
        if shown:
            # each college's fit and its parts, checks and notes; the profile (decisions 73-75)
            details = {matching.key(r): r for r in ctx["all_ratings"]}
            for r in ctx["all_ratings"]:
                r.label = matching.label(r)
                r.fit_value = ai_match_fit.fit_value(r)
            for x in ctx["mine"] + ctx["consider"]:
                x["d"] = details.get(("c", x["college_id"]) if x["college_id"] else ("o", norm_name(x["other"])))
            ctx["fit_run"] = shown.response or {}
            ctx["achievements"] = [{**a, **dict(zip(("level", "why"), achievements.level_of(a)))}
                                   for a in ctx["fit_run"].get("achievements") or []]
    return render(request, "colleges/staff/match.html", ctx)


@require_POST
def match_rerun(request, code):
    """Ask the AI again for one student (e.g. after an edit on the Students tab)."""
    from sources import matching

    student = get_object_or_404(Student, code=code)
    matching.start(student, "staff", force=True)
    return redirect(f"/match/?student={code}")


def ugs_results(request):
    """UGS's admissions results by college and year: our colleges and the others in the team's sheet (the demo: only
    its 15 colleges)."""
    from sources import college_data

    stored = college_data.stored_table()
    if not stored:
        return render(request, "colleges/staff/ugs_results.html", {"rows": [], "years": []})
    years = [str(y) for y in stored["years"]]
    ours = {c.unitid: c for c in _colleges(request)}
    applying = applying_counts(_among(request))[0]
    rows, seen = [], set()
    for name, admits in stored["colleges"].items():
        college = ours.get(stored["unitids"].get(name))
        if college:
            seen.add(college.unitid)
        elif _demo(request):
            continue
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


# ---------------------------------------------------------------- programs and the majors graph (back from the first
# version, read-only: the programs are imported from IPEDS and Niche and the matching's majors check uses them)

def _ranked_programs(programs):
    """A college's ranked list, strongest first: its Niche rankings, or else its IPEDS majors by graduates."""
    niche = sorted((p for p in programs if p.source == "niche" and p.niche_rank), key=lambda p: (p.niche_rank, p.name))
    ranked = niche or sorted((p for p in programs if p.source == "ipeds"), key=lambda p: -(p.graduates or 0))
    for i, p in enumerate(ranked, 1):
        p.position = i
    return ranked[:20]


def _program_similarity(a, b):
    """Cosine similarity (0-1) of two ranked program lists; the strongest program weighs most (20 for #1)."""
    wa = {p.name.lower(): 21 - p.position for p in a}
    wb = {p.name.lower(): 21 - p.position for p in b}
    dot = sum(wa[k] * wb[k] for k in wa.keys() & wb.keys())
    na, nb = sum(v * v for v in wa.values()) ** 0.5, sum(v * v for v in wb.values()) ** 0.5
    return dot / (na * nb) if na and nb else 0.0


def programs_grid(request):
    """One row per college; columns #1..#20 hold its programs from strongest to weakest."""
    similar_to = request.GET.get("similar")
    colleges = list(_colleges(request).order_by("name"))
    by_college = {}
    for p in CollegeProgram.objects.filter(college__in=colleges):
        by_college.setdefault(p.college_id, []).append(p)
    lists = {c.unitid: _ranked_programs(by_college.get(c.unitid, [])) for c in colleges}
    width = max((len(x) for x in lists.values()), default=0)
    sims = {}
    if similar_to and similar_to.isdigit() and int(similar_to) in lists:
        base = lists[int(similar_to)]
        sims = {u: _program_similarity(base, x) for u, x in lists.items()}
        colleges.sort(key=lambda c: -sims[c.unitid])
    rows = [{"college": c, "sim": sims.get(c.unitid),
             "cells": lists[c.unitid] + [None] * (width - len(lists[c.unitid]))} for c in colleges]
    return render(request, "colleges/staff/programs_grid.html", {
        "rows": rows, "positions": range(1, width + 1), "similar_to": similar_to or "",
        "all_colleges": sorted(colleges, key=lambda c: c.name),
        "program_names": sorted({p.name for x in lists.values() for p in x}),
    })


def programs_page(request):
    """Every program, one row each, with filters by college, source and name."""
    colleges = _colleges(request).order_by("name")
    qs = CollegeProgram.objects.filter(college__in=colleges).select_related("college").order_by(
        "college__name", "source", "niche_rank", "-graduates", "name")
    college_id, source, q = request.GET.get("college"), request.GET.get("source"), request.GET.get("q", "").strip()
    if college_id and college_id.isdigit():
        qs = qs.filter(college_id=college_id)
    if source:
        qs = qs.filter(source=source)
    if q:
        qs = qs.filter(name__icontains=q)
    return render(request, "colleges/staff/programs.html", {
        "programs": qs, "colleges": colleges, "sources": CollegeProgram.SOURCE_CHOICES,
        "college_id": college_id or "", "source": source or "", "q": q,
    })


def majors_graph(request):
    """The majors graph (sources/majors.py) the matching uses to compare a student's majors with a college's."""
    from collections import Counter

    from sources import majors

    wanted = Counter(majors.node(m) for st in Student.objects.all() for m in (st.major_1, st.major_2, st.major_3) if m)
    rows = [{"name": name, "family": family, "aliases": aliases, "subjects": subjects,
             "students": wanted.get(name, 0), "links": majors.neighbours(name)}
            for name, (family, aliases, subjects) in sorted(majors.MAJORS.items(), key=lambda x: (x[1][0], x[0]))]
    unplaced = sorted({n for n in CollegeProgram.objects.filter(source="niche", college__in=_colleges(request))
                       .values_list("name", flat=True) if majors.node(n) is None})
    return render(request, "colleges/staff/majors_graph.html", {"rows": rows, "unplaced": unplaced,
                                                                "same_family": majors.SAME_FAMILY})
