"""The fit engine (sources/ai_match_fit.py, decisions 73-75; "experiment algo 2.0"): checks in code, a fit out of 10.

Usage:
    python manage.py match_fit --student S-ABC123            # what the code decides and the cost estimate: nothing sent
    python manage.py match_fit --sample                      # the same for every sample student
    python manage.py match_fit --student S-ABC123 --print    # also print every request it would send
    python manage.py match_fit --student S-ABC123 --send     # run it (about 5 Claude Haiku requests)
    python manage.py match_fit --student S-ABC123 --send --seed 1    # the colleges dealt differently into batches
    python manage.py match_fit --student S-ABC123 --send --save      # also the student's match (their page, Match tab)
    python manage.py match_fit ... --anchors c186131,c190415         # these colleges in every batch
    python manage.py match_fit --write-rules                 # write the rules files to data/ (existing files kept)

Each run writes a report to data/experiments/fit/. Without --save nothing is saved in the database (the achievements
Haiku lists are in the report only); with --save the run becomes the student's match (engine "fit", reason
"experiment"). The site runs the fit engine for every student. Only sample students are sent unless .env
has ALLOW_STUDENT_DATA_TO_AI=1. Output lists students by code and colleges by name only.
"""

from django.core.management.base import BaseCommand, CommandError

from colleges.models import Student
from sources import ai_common, ai_match_fit as fit, claude, matching_rules

REASON = "experiment"


class Command(BaseCommand):
    help = "The fit engine: what the code decides and the cost estimate, or run it with --send (--save: the match)"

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
        parser.add_argument("--write-rules", action="store_true",
                            help="Write the rules files (applicant_strength.json...) to data/ with their defaults")

    def handle(self, *args, **opts):
        if opts["write_rules"]:
            written = matching_rules.write_defaults()
            self.stdout.write("\n".join(f"  wrote {p}" for p in written) or "  every rules file exists: kept")
            if not (opts["student"] or opts["sample"]):
                return
        if opts["student"]:
            students = list(Student.objects.filter(code__in=opts["student"]))
            missing = set(opts["student"]) - {s.code for s in students}
            if missing:
                raise CommandError(f"Unknown student code(s): {', '.join(sorted(missing))}")
        elif opts["sample"]:
            students = list(Student.objects.filter(cohort="sample").order_by("code"))
        else:
            raise CommandError("Give --student CODE or --sample")
        refused = [s.code for s in students if not ai_common.allowed(s)]
        if opts["send"] and refused:
            raise CommandError(f"Not sent (real students; ALLOW_STUDENT_DATA_TO_AI is not 1): {', '.join(refused)}")
        if opts["send"] and not claude.enabled():
            raise CommandError("Set CLAUDE_API_KEY in .env")

        anchors = opts["anchors"].split(",") if opts["anchors"] else None
        total = 0.0
        for st in students:
            if opts["send"]:
                try:
                    rep = fit.evaluate(st, seed=opts["seed"], anchors=anchors)
                except Exception as exc:   # e.g. a read timeout: report it and go on with the next student
                    self.stderr.write(f"  !! {st.code}: {type(exc).__name__}: {exc}")
                    continue
                fit.write_report(rep)
                total += rep["usage"]["cost_usd"]
                self.show_run(st, rep)
                if opts["save"]:
                    match = fit.create(st, REASON, fit.current_hash(st))
                    fit.save(match, rep)
                    self.stdout.write(f"  saved as the student's match: /match/?student={st.code} (run {match.pk})")
            else:
                self.show_estimate(st, fit.estimate(st, seed=opts["seed"], anchors=anchors), opts["print"])
        if opts["send"]:
            self.stdout.write(self.style.SUCCESS(f"Total ${total:.4f} for {len(students)} student(s)."))

    def show_profile(self, st, p):
        pr = p.profile
        self.stdout.write(f"\n{st.code}: {pr['strength']} applicant. {pr['strength_reason']}")
        self.stdout.write(f"  academic level: {pr['academic_level']}: {pr['academic_reason']}")
        for note in p.notes:
            self.stdout.write(f"  note: {note}")
        dropped = [ch for ch in p.checks.values() if not ch.kept]
        self.stdout.write(f"  checks: {len(p.checks) - len(dropped)} kept, {len(dropped)} dropped"
                          + "".join(f"\n    - {ch.name}: {'; '.join(ch.reasons)}{' (ON THEIR LIST: stays)' if ch.chosen else ''}"
                                    for ch in dropped))
        rules = matching_rules.load("matching_groups")["fit"]
        sat = [(ch.name, fit.sat_points(p.sat, p.facts.get(ch.unitid), rules)) for ch in p.checks.values()
               if ch.kept and ch.unitid]
        counted = sorted((x for x in sat if x[1] is not None), key=lambda x: -x[1])
        self.stdout.write(f"  SAT part (of 100%, SAT {p.sat or 'none'}): best "
                          + ", ".join(f"{n[:24]} {v:.0f}" for n, v in counted[:3]) + "; lowest "
                          + ", ".join(f"{n[:24]} {v:.0f}" for n, v in counted[-3:])
                          + f"; not counted at {len(sat) - len(counted)}")

    def show_estimate(self, st, est, show_requests):
        p = est["plan"]
        self.show_profile(st, p)
        if p.items:
            self.stdout.write(f"  achievements already read: {len(p.items)}")
        self.stdout.write(f"  {len(p.rated)} colleges to rate ({len(p.chosen)} on their list), {len(p.batches)} batches "
                          f"of {', '.join(str(len(b)) for b in p.batches)} (anchors: "
                          f"{', '.join(p.ids[k].name for k in p.anchors)})")
        for r in est["rows"]:
            self.stdout.write(f"  {r['step']:<32} {r['input_tokens']:>6} in  {r['output_tokens'][0]:>6}-"
                              f"{r['output_tokens'][1]:<6} out   ${r['cost_usd'][0]:.4f}-{r['cost_usd'][1]:.4f}")
        low, high = est["cost_usd"]
        self.stdout.write(self.style.SUCCESS(
            f"  total: {est['input_tokens']} in, {est['output_tokens'][0]}-{est['output_tokens'][1]} out: "
            f"${low:.4f}-{high:.4f} for one run. Nothing was sent."))
        if show_requests:
            from sources import achievements

            self.stdout.write(f"\n===== ACHIEVEMENTS: system\n{achievements.PROMPT}\n\n===== ACHIEVEMENTS: user\n"
                              f"{achievements.text(st)}\n\n===== FIT: system (the same for every batch)\n{fit.FIT_PROMPT}")
            for i, batch in enumerate(p.batches, start=1):
                self.stdout.write(f"\n===== FIT batch {i}: user\n{fit.fit_user(p, batch)}")
            self.stdout.write(f"\n===== COMMENTS: system\n{fit.COMMENT_PROMPT}\n(the user message: the whole "
                              "application, the profile, the balance advice and the colleges the student sees, each "
                              "with its group, fit and notes)")

    def show_run(self, st, rep):
        pr = rep["profile"]
        self.stdout.write(f"\n{st.code}: SAT {rep['sat'] or 'none'}; majors {', '.join(rep['majors'])}; "
                          f"{pr['academic_level']}, {pr['strength']} (for counselors)")
        self.stdout.write(f"  overview: {rep['overview'] or '(none)'}")
        for key, fits in rep["anchors"].items():
            self.stdout.write(f"  anchor {rep['colleges'][key]['name']}: fit {fits} in the batches")
        cols = rep["colleges"]

        def row(i, r):
            ps = r["parts"] or {}
            sat = "-" if ps.get("sat") is None else f"{ps['sat']:.1f}"
            fit_ = "  -" if r["fit"] is None else f"{r['fit']:>4}"
            return (f"  {i:>3}. {r['name'][:40]:<40} fit {fit_}  (maj {ps.get('major', 0):.1f} vibe "
                    f"{ps.get('vibe', 0):.1f} sat {sat})  UGS {r['ugs_admits']:>2}"
                    f"{'  moved: not top 10' if r['moved'] else ''}"
                    f"{'  FAILS: ' + '; '.join(r['reasons']) if r['reasons'] else ''}{'' if r['comment'] else '  (no comment)'}")
        self.stdout.write("  Consider these:")
        for i, k in enumerate(rep["consider"], start=1):
            self.stdout.write(row(i, cols[k]))
        self.stdout.write("  Their list:")
        for i, k in enumerate(rep["chosen"], start=1):
            self.stdout.write(row(i, cols[k]))
        u = rep["usage"]
        self.stdout.write(self.style.SUCCESS(
            f"  {u['requests']} requests, {u['input_tokens'] + u['cache_read_input_tokens'] + u['cache_creation_input_tokens']} "
            f"in / {u['output_tokens']} out tokens, {u['seconds']} s, ${u['cost_usd']:.4f}. Report: {rep['path']}"))
