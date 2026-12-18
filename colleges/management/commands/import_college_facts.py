"""Import the college facts the "fit" engine checks (decision 73; sources/college_facts.py).

Usage:
    python manage.py import_college_facts --from data/server_upload/facts

--from is a folder holding the first version's data/ files (or its data/db.sqlite3). data/server_upload/facts has
exactly the ones needed. Safe to re-run: updates the rows, never duplicates.
"""

from django.core.management.base import BaseCommand, CommandError

from sources import college_facts


class Command(BaseCommand):
    help = "Import test policies, SAT and DET facts, majors offered and Niche ranks from the first version"

    def add_arguments(self, parser):
        parser.add_argument("--from", dest="source", required=True,
                            help="The first version's folder (or its data/db.sqlite3)")

    def handle(self, *args, **opts):
        try:
            counts = college_facts.import_facts(opts["source"])
        except FileNotFoundError as exc:
            raise CommandError(str(exc))
        self.stdout.write(self.style.SUCCESS(
            f"Facts for {counts['facts']} colleges; {counts['ipeds']} IPEDS majors, {counts['niche']} Niche rankings"
            f"; {counts['removed']} programs no longer listed removed."))
        if counts["no_facts"]:
            self.stdout.write(f"Not in the first version (no test or DET facts): {', '.join(counts['no_facts'])}")
