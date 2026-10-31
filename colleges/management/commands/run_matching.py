"""Ask the AI (Claude Haiku, sources/ai_match.py) to evaluate students against every college, now, one at a time.

Usage:
    python manage.py run_matching --sample --dry-run     # print the request for one sample student and count its
                                                        # tokens (free: no answer is generated)
    python manage.py run_matching --sample               # the fictional sample students (the demo shows its saved one)
    python manage.py run_matching --student S-ABC123     # one student (repeatable)
    python manage.py run_matching                        # every submitted student whose answers changed
    python manage.py run_matching --force ...            # ask again even if nothing changed

Only sample students are sent unless .env has ALLOW_STUDENT_DATA_TO_AI=1. Each run costs about one US cent
(Claude Haiku 5.5). Output lists students by code only.
"""

from django.core.management.base import BaseCommand, CommandError

from colleges.models import Student
from sources import ai_match, claude


class Command(BaseCommand):
    help = "Evaluate students against every college with the AI (one request per student)"

    def add_arguments(self, parser):
        parser.add_argument("--sample", action="store_true", help="The fictional sample students")
        parser.add_argument("--student", action="append", help="Student code (repeatable)")
        parser.add_argument("--force", action="store_true", help="Ask again even if nothing changed")
        parser.add_argument("--dry-run", action="store_true",
                            help="Print the request for the first student and count its tokens; no answer")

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
        refused = [s.code for s in students if not ai_match.allowed(s)]
        if refused:
            raise CommandError(f"Not sent (real students; ALLOW_STUDENT_DATA_TO_AI is not 1): {', '.join(refused)}")

        if opts["dry_run"]:
            request = ai_match.build(students[0])
            self.stdout.write(f"===== SYSTEM (the same for every student)\n{request.system}\n\n===== USER ({students[0].code})\n"
                              f"{request.user}\n")
            counted = claude.make_client().messages.count_tokens(
                model=claude.model(), system=request.system, messages=[{"role": "user", "content": request.user}])
            tokens = counted.input_tokens
            self.stdout.write(self.style.SUCCESS(
                f"{tokens} input tokens (without the answer's schema) for {len(request.ids)} colleges, about "
                f"${tokens * 0.10 / 1e6:.4f}; the answer adds about 11,000-20,000 output tokens with the thinking "
                "(about $0.006-0.01). Nothing was generated."))
            return

        total = 0.0
        for st in students:
            if not opts["force"] and st.ai_matches.filter(status="done", input_hash=ai_match.current_hash(st),
                                                          prompt_version=ai_match.PROMPT_VERSION).exists():
                self.stdout.write(f"  {st.code}: unchanged, skipped")
                continue
            self.stdout.write(f"  {st.code}: asking {claude.model()}…")
            match = ai_match.run(ai_match.create(st, "command").pk)
            if match.status != "done":
                self.stderr.write(f"  !! {st.code}: {match.error}")
                continue
            cost = match.usage.get("cost_usd", 0)
            total += cost
            levels = {k: match.ratings.filter(likelihood=k).count() for k in ("high", "medium", "low")}
            self.stdout.write(f"     {match.get_academic_level_display()}; high {levels['high']}, medium "
                              f"{levels['medium']}, low {levels['low']}; {match.ratings.filter(excluded=True).count()} "
                              f"excluded; {match.usage.get('input_tokens')} in / {match.usage.get('output_tokens')} out "
                              f"tokens, {match.usage.get('seconds')} s, ${cost:.4f}"
                              + (f"; {match.error}" if match.error else ""))
        self.stdout.write(self.style.SUCCESS(f"Done. Total about ${total:.4f}"))
