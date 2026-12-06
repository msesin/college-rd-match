"""Ask the AI to evaluate students now, one at a time, with the fit engine (sources/ai_match_fit.py).

Usage:
    python manage.py run_matching --sample               # the fictional sample students
    python manage.py run_matching --student S-ABC123     # one student (repeatable)
    python manage.py run_matching                        # every submitted student whose answers changed
    python manage.py run_matching --force ...            # ask again even if nothing changed

Only sample students are sent unless .env has ALLOW_STUDENT_DATA_TO_AI=1. Each run costs about $0.02 (Claude Haiku
5.5). Output lists students by code only. For a run's requests and cost without sending anything, and for experiments
(seeds, reports): python manage.py match_fit.
"""

from django.core.management.base import BaseCommand, CommandError

from colleges.models import Student
from sources import ai_common, ai_match_fit, claude


class Command(BaseCommand):
    help = "Evaluate students against every college with the AI (the fit engine)"

    def add_arguments(self, parser):
        parser.add_argument("--sample", action="store_true", help="The fictional sample students")
        parser.add_argument("--student", action="append", help="Student code (repeatable)")
        parser.add_argument("--force", action="store_true", help="Ask again even if nothing changed")

    def handle(self, *args, **opts):
        if opts["student"]:
            students = list(Student.objects.filter(code__in=opts["student"]))
            missing = set(opts["student"]) - {s.code for s in students}
            if missing:
                raise CommandError(f"Unknown student code(s): {', '.join(sorted(missing))}")
        elif opts["sample"]:
            students = list(Student.objects.filter(cohort="sample"))
        else:
            students = list(Student.objects.filter(submitted_at__isnull=False))
        if not students:
            raise CommandError("No students to evaluate.")
        if not claude.enabled():
            raise CommandError("Set CLAUDE_API_KEY in .env")
        refused = [s.code for s in students if not ai_common.allowed(s)]
        if refused:
            raise CommandError(f"Not sent (real students; ALLOW_STUDENT_DATA_TO_AI is not 1): {', '.join(refused)}")

        total = 0.0
        for st in students:
            if not opts["force"] and st.ai_matches.filter(status="done", engine=ai_match_fit.ENGINE,
                                                          input_hash=ai_match_fit.current_hash(st)).exists():
                self.stdout.write(f"  {st.code}: unchanged, skipped")
                continue
            self.stdout.write(f"  {st.code}: asking {claude.model()}…")
            match = ai_match_fit.run(ai_match_fit.create(st, "command").pk)
            if match.status != "done":
                self.stderr.write(f"  !! {st.code}: {match.error}")
                continue
            cost = match.usage.get("cost_usd", 0)
            total += cost
            self.stdout.write(f"     {match.get_academic_level_display()}; {match.ratings.filter(suggested__isnull=False).count()} "
                              f"suggested; {match.usage.get('requests')} requests, {match.usage.get('seconds')} s, "
                              f"${cost:.4f}" + (f"; {match.error}" if match.error else ""))
        self.stdout.write(self.style.SUCCESS(f"Done. Total about ${total:.4f}"))
