"""Write each college's vibe (what it looks for in a student) with Claude: one request per college.

The AI compares the vibe with each student's application (sources/ai_match.py). Each request is stand-alone: the
model answers as the college's director of admissions, from its own knowledge, in 100 words or less.

Usage:
  python manage.py generate_college_answers --dry-run --only Harvard   # show the prompt, no API call
  python manage.py generate_college_answers --only Harvard             # one real request
  python manage.py generate_college_answers --missing                  # only colleges without a vibe yet
  python manage.py generate_college_answers                            # all colleges (one request each)

Options: --force overwrites vibes edited by hand; --rpm sets the request limit per minute (default LLM_RPM from .env,
else 50). Model: CLAUDE_MODEL from .env (Claude Haiku 5.5 by default). Every request and answer is saved in the
AIAnswer table and shown on the college page.
"""

import os
from concurrent.futures import ThreadPoolExecutor, as_completed

from django.core.management.base import BaseCommand, CommandError

from colleges.models import AIAnswer, College
from sources import claude, college_data
from sources.college_data import get_profile, set_field


class Command(BaseCommand):
    help = "Write each college's vibe with Claude (one request per college)"

    def add_arguments(self, parser):
        parser.add_argument("--only", help="Only colleges whose name contains this text")
        parser.add_argument("--missing", action="store_true", help="Only colleges without a vibe")
        parser.add_argument("--force", action="store_true", help="Overwrite vibes edited by hand")
        parser.add_argument("--dry-run", action="store_true", help="Print prompts instead of calling the API")
        parser.add_argument("--rpm", type=int, default=int(os.environ.get("LLM_RPM") or 50),
                            help="Maximum requests per minute")

    def handle(self, *args, **opts):
        colleges = College.objects.order_by("name")
        if opts["only"]:
            colleges = colleges.filter(name__icontains=opts["only"])
        colleges = [c for c in colleges if not opts["missing"] or not get_profile(c).vibe]
        if not colleges:
            raise CommandError("No college to answer for.")
        jobs = [(c, college_data.vibe_prompt(c)) for c in colleges]
        if opts["dry_run"]:
            for college, prompt in jobs:
                self.stdout.write(f"\n===== {college.name}\n{prompt}")
            self.stdout.write(f"\n{len(jobs)} request(s) would be sent (one per college).")
            return
        if not claude.enabled():
            raise CommandError("Set CLAUDE_API_KEY in .env")
        client, model = claude.make_client(), claude.model()
        limiter = claude.RateLimiter(opts["rpm"], 60)
        self.stdout.write(f"{len(jobs)} request(s) to {model}, max {opts['rpm']} per minute")

        def ask(prompt):
            limiter.wait()
            return claude.call(client, model, prompt, college_data.VIBE_SCHEMA)

        done = failed = 0
        with ThreadPoolExecutor(max_workers=min(opts["rpm"], 8)) as pool:
            futures = {pool.submit(ask, prompt): (college, prompt) for college, prompt in jobs}
            for fut in as_completed(futures):
                college, prompt = futures[fut]
                try:
                    parsed, usage, used = fut.result()
                except Exception as exc:  # keep going; report at the end
                    failed += 1
                    self.stderr.write(f"  !! {college.name}: {exc}")
                    continue
                AIAnswer.objects.create(college=college, question="vibe", prompt=prompt, model=used,
                                        response={"parsed": parsed, "usage": usage})
                set_field(college, "vibe", str(parsed.get("vibe", "")).strip(), "ai", f"Claude {used}",
                          force=opts["force"])
                done += 1
                self.stdout.write(f"  ok {college.name} ({claude.word_count(parsed.get('vibe', ''))} words)")
        self.stdout.write(self.style.SUCCESS(f"{done} colleges answered, {failed} failed"))
