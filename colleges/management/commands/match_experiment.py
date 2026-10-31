"""The experimental matching (sources/ai_match_scale.py): rate every college on a fixed scale, sort in code.

Usage:
    python manage.py match_experiment --student S-ABC123            # the cost estimate only: nothing is sent
    python manage.py match_experiment --sample                      # the estimate for every sample student
    python manage.py match_experiment --student S-ABC123 --print    # also print every request it would send
    python manage.py match_experiment --student S-ABC123 --send     # run it (about 5 Claude Haiku requests)
    python manage.py match_experiment --student S-ABC123 --send --seed 1   # the colleges dealt differently
    python manage.py match_experiment --student S-ABC123 --send --save     # also the student's match (Match tab)
    python manage.py match_experiment ... --anchors c186131,c190415        # these colleges in every batch

Each run writes a report to data/experiments/scale/. Without --save nothing is saved in the database and the
student's page does not change; with --save the run becomes the student's match (reason "experiment"), shown on their
page and on the Match tab with the overview and each college's chance, fit and reason. Only sample students are sent
unless .env has ALLOW_STUDENT_DATA_TO_AI=1. Output lists students by code and colleges by name only.
"""

from django.core.management.base import BaseCommand, CommandError

from colleges.models import Student
from sources import ai_match, ai_match_scale as scale, claude


class Command(BaseCommand):
    help = "The experimental matching: estimate its cost, or run it with --send (writes a report; --save: the match)"

    def add_arguments(self, parser):
        parser.add_argument("--student", action="append", help="Student code (repeatable)")
        parser.add_argument("--sample", action="store_true", help="The fictional sample students")
        parser.add_argument("--send", action="store_true", help="Send the requests (costs money); without it, "
                                                                "only the estimate")
        parser.add_argument("--save", action="store_true", help="With --send: save the run as the student's match")
        parser.add_argument("--seed", type=int, default=0, help="How the colleges are dealt into batches")
        parser.add_argument("--anchors", help="Colleges rated in every batch, e.g. c186131,c190415 (default: three "
                                              "spread over the list by name)")
        parser.add_argument("--print", action="store_true", help="Print every request the run would send")

    def handle(self, *args, **opts):
        if opts["student"]:
            students = list(Student.objects.filter(code__in=opts["student"]))
            missing = set(opts["student"]) - {s.code for s in students}
            if missing:
                raise CommandError(f"Unknown student code(s): {', '.join(sorted(missing))}")
        elif opts["sample"]:
            students = list(Student.objects.filter(cohort="sample").order_by("code"))
        else:
            raise CommandError("Give --student CODE or --sample")
        refused = [s.code for s in students if not ai_match.allowed(s)]
        if opts["send"] and refused:
            raise CommandError(f"Not sent (real students; ALLOW_STUDENT_DATA_TO_AI is not 1): {', '.join(refused)}")
        if opts["send"] and not claude.enabled():
            raise CommandError("Set CLAUDE_API_KEY in .env")

        for st in students:
            anchors = opts["anchors"].split(",") if opts["anchors"] else None
            if opts["send"]:
                try:
                    report = scale.run(st, seed=opts["seed"], anchors=anchors)
                except Exception as exc:   # e.g. a read timeout: report it and go on with the next student
                    self.stderr.write(f"  !! {st.code}: {type(exc).__name__}: {exc}")
                    continue
                self.show_run(st, report)
                if opts["save"]:
                    match = scale.save_match(st, report)
                    self.stdout.write(f"  saved as the student's match: /match/?student={st.code} (run {match.pk})")
            else:
                self.show_estimate(st, scale.estimate(st, seed=opts["seed"], anchors=anchors), opts["print"])

    def show_estimate(self, st, est, show_requests):
        p = est["plan"]
        self.stdout.write(f"\n{st.code}: {len(p.ids)} colleges ({len(p.chosen)} on their list), "
                          f"{len(p.batches)} batches of {', '.join(str(len(b)) for b in p.batches)} "
                          f"(anchors in every batch: {', '.join(p.ids[k].name for k in p.anchors)})")
        for r in est["rows"]:
            self.stdout.write(f"  {r['step']:<32} {r['input_tokens']:>6} in  {r['output_tokens'][0]:>6}-"
                              f"{r['output_tokens'][1]:<6} out   ${r['cost_usd'][0]:.4f}-{r['cost_usd'][1]:.4f}")
        low, high = est["cost_usd"]
        self.stdout.write(self.style.SUCCESS(
            f"  total: {est['input_tokens']} in, {est['output_tokens'][0]}-{est['output_tokens'][1]} out: "
            f"${low:.4f}-{high:.4f} for one run (about {1 / high:.0f}-{1 / low:.0f} runs per dollar). Nothing was sent."))
        live = st.ai_matches.filter(status="done").exclude(usage={}).first()
        if live and live.usage.get("cost_usd"):
            self.stdout.write(f"  the live matching's last run for {st.code}: ${live.usage['cost_usd']:.4f} "
                              f"({live.usage.get('output_tokens')} output tokens, {live.usage.get('seconds')} s)")
        if show_requests:
            fake = {"academic_level": "(decided by the profile request)", "academic_reason": ""}
            self.stdout.write(f"\n===== PROFILE: system\n{scale.PROFILE_PROMPT}\n\n===== PROFILE: user\n"
                              f"{scale.profile_user(p)}\n\n===== RATE: system (the same for every batch)\n"
                              f"{scale.RATE_PROMPT}")
            for i, batch in enumerate(p.batches, start=1):
                self.stdout.write(f"\n===== RATE batch {i}: user\n{scale.rate_user(p, fake, batch)}")
            self.stdout.write(f"\n===== COMMENTS: system\n{scale.COMMENT_PROMPT}\n(the user message lists the "
                              "colleges the student sees, each with its rating and reason)")

    def show_run(self, st, report):
        ratings = report["ratings"]
        levels = {k: sum(1 for r in ratings.values() if r["likelihood"] == k and not r["excluded"])
                  for k in ("high", "medium", "low")}
        u = report["usage"]
        self.stdout.write(f"\n{st.code}: {report['academic_level']}; high {levels['high']}, medium {levels['medium']}, "
                          f"low {levels['low']}; {sum(r['excluded'] for r in ratings.values())} excluded; "
                          f"{len(report['unrated'])} not rated")
        b = report["balance"]
        self.stdout.write(f"  Consider these: {b['likely']} likely, {b['match']} match, {b['reach']} reach"
                          + (f", {b['long shot']} long shot" if b["long shot"] else "")
                          + (" (strong applicant: more reaches)" if b["strong"] else ""))
        self.stdout.write(f"  overview: {report.get('overview') or '(none)'}")
        for key, chances in report["anchors"].items():
            self.stdout.write(f"  anchor {ratings[key]['name']}: chance {chances} in the {len(chances)} batches")

        def row(place, r):
            lowered = " (moved)" if r.get("moved") else ""
            return (f"  {place:>3}. {r.get('name', r['id'])[:44]:<44} {r.get('band', '-'):<9}{r.get('likelihood', '-'):<6}"
                    f"{lowered:<9} chance {r.get('chance', '-'):>2}  fit {r.get('fit', '-'):>2}  "
                    f"UGS 2022-25 {r.get('ugs_admits', '-'):>2}"
                    f"{'  EXCLUDED (women only)' if r.get('excluded') else ''}{'' if r.get('comment') else '  (no comment)'}")
        self.stdout.write("  Consider these:")
        for i, r in enumerate(report["consider"], start=1):
            self.stdout.write(row(i, r))
        self.stdout.write("  Their list:")
        for i, r in enumerate(report["chosen"], start=1):
            self.stdout.write(row(i, r))
        live = st.ai_matches.filter(status="done").exclude(reason=scale.REASON).first()
        if live:
            before = set(live.ratings.filter(suggested__isnull=False).values_list("college_id", flat=True))
            now = {int(r["id"][1:]) for r in report["consider"] if r["id"].startswith("c")}
            self.stdout.write(f"  {len(before & now)} of these {len(now)} were also in the live matching's Consider "
                              f"these ({live.created_at:%Y-%m-%d})")
        self.stdout.write(self.style.SUCCESS(
            f"  {u['requests']} requests, {u['input_tokens'] + u['cache_read_input_tokens'] + u['cache_creation_input_tokens']} "
            f"in / {u['output_tokens']} out tokens, {u['seconds']} s, ${u['cost_usd']:.4f}. Report: {report['path']}"))
