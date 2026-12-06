"""Take the demo's sample profiles, with their saved results, from the laptop to the server (decision 76).

Usage:
    python manage.py copy_demo_students --export data/demo_students.json    # on the laptop
    python manage.py copy_demo_students --import data/demo_students.json    # on the server (copy the file there first)

The file holds the five fictional students of create_experiment_students (cohort "sample", invented names): their
answers, their college lists, their newest finished fit run with its ratings, and the facts looked up for the colleges
they typed in. Only those students can be exported. Nothing is sent to the AI. The import is safe to re-run: a profile
already there (found by its key) is updated and its runs are replaced by the file's; then the demo is reset to its
default profile (create_sample_students --demo-only, which logs out anyone using the demo).
"""

import json

from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction

from colleges.models import AIMatch, College, CollegeRating, Student, TypedCollege
from sources import accounts, samples
from sources.students import norm_name

CONVERTED = ("DateTimeField", "DecimalField")


def _dump(obj, skip=("id",)):
    return {f.attname: getattr(obj, f.attname) for f in obj._meta.concrete_fields if f.name not in skip}


def _load(model, values):
    """Field values from the file, as the model stores them (dates and decimals come as text)."""
    fields = {f.attname: f for f in model._meta.concrete_fields}
    return {k: fields[k].to_python(v) if fields[k].get_internal_type() in CONVERTED else v
            for k, v in values.items() if k in fields}


class Command(BaseCommand):
    help = "Export the demo's sample profiles with their saved results, or import them (laptop -> server)"

    def add_arguments(self, parser):
        group = parser.add_mutually_exclusive_group(required=True)
        group.add_argument("--export", metavar="FILE", help="Write the profiles and their results to this file")
        group.add_argument("--import", dest="source", metavar="FILE", help="Read them from this file")

    def handle(self, *args, **opts):
        if opts["export"]:
            self.export(opts["export"])
        else:
            self.load(opts["source"])

    def export(self, path):
        out = []
        for st in samples.profile_students():
            if st.cohort != "sample":
                raise CommandError(f"{st.code} is not a sample student: not exported")
            run = st.ai_matches.filter(status="done", engine="fit").order_by("-created_at", "-id").first()
            if run is None:
                self.stderr.write(f"  !! {st.code}: no finished fit run, skipped")
                continue
            choices = list(st.choices.order_by("rank").values("rank", "college_id", "other_name"))
            typed = {norm_name(c["other_name"]) for c in choices if c["other_name"]}
            out.append({
                "code": st.code, "name": accounts.stored_name(st),
                "student": {**{f: getattr(st, f) for f in samples.PROFILE_FIELDS}, "submitted_at": st.submitted_at,
                            "attributes": {k: v for k, v in st.attributes.items()
                                           if k in ("experiment", "demo_key", "demo_card", "demo_order")}},
                "choices": choices,
                "run": _dump(run, skip=("id", "student")),
                "ratings": [_dump(r, skip=("id", "match")) for r in run.ratings.all()],
                "typed": [_dump(t) for t in TypedCollege.objects.filter(name_key__in=typed)],
            })
            self.stdout.write(f"  {st.code} ({st.attributes['demo_key']}): fit run of {run.created_at:%Y-%m-%d %H:%M}, "
                              f"{len(out[-1]['ratings'])} ratings")
        if not out:
            raise CommandError("No demo profile with a finished fit run (create_experiment_students, then match_fit)")
        with open(path, "w") as f:
            json.dump({"profiles": out}, f, cls=DjangoJSONEncoder, indent=1)
        self.stdout.write(self.style.SUCCESS(f"{len(out)} profiles written to {path}"))

    def load(self, path):
        try:
            with open(path) as f:
                profiles = json.load(f)["profiles"]
        except (OSError, ValueError, KeyError) as exc:
            raise CommandError(f"Cannot read {path}: {exc}")
        ours = College.objects.in_bulk()
        existing = {s.attributes["demo_key"]: s for s in samples.profile_students()}
        for p in profiles:
            key = p["student"]["attributes"]["demo_key"]
            with transaction.atomic():
                st = existing.get(key)
                if st is None:
                    taken = Student.objects.filter(code=p["code"]).exists()
                    st = Student(cohort="sample") if taken else Student(code=p["code"], cohort="sample")
                for k, v in _load(Student, {k: v for k, v in p["student"].items() if k != "attributes"}).items():
                    setattr(st, k, v)
                st.attributes = {**(st.attributes or {}), **p["student"]["attributes"]}
                st.save()
                samples._identity(st, p["name"], f"{key}.experiment@example.com")
                rows = [(ours.get(c["college_id"]),
                         "" if c["college_id"] in ours else (c["other_name"] or f"college {c['college_id']}"))
                        for c in p["choices"]]
                samples._replace_list(st, rows)
                samples._new_transcript(st)

                st.ai_matches.all().delete()
                run_values = _load(AIMatch, p["run"])
                created = run_values.pop("created_at")
                run = AIMatch.objects.create(student=st, **run_values)
                AIMatch.objects.filter(pk=run.pk).update(created_at=created)   # created_at is set on create
                missing = [r["college_id"] for r in p["ratings"] if r["college_id"] and r["college_id"] not in ours]
                CollegeRating.objects.bulk_create(CollegeRating(match=run, **_load(CollegeRating, r))
                                                  for r in p["ratings"] if not r["college_id"] or r["college_id"] in ours)
                for t in p["typed"]:
                    values = _load(TypedCollege, t)
                    TypedCollege.objects.update_or_create(name_key=values.pop("name_key"), defaults=values)
            self.stdout.write(f"  {st.code} ({key}): {len(p['ratings']) - len(missing)} ratings"
                              + (f"; colleges not on this list, left out: {missing}" if missing else ""))
        if Student.objects.filter(user__username=accounts.DEMO_USERNAME).exists():
            call_command("create_sample_students", demo_only=True, stdout=self.stdout)
        self.stdout.write(self.style.SUCCESS(f"{len(profiles)} demo profiles imported"))
