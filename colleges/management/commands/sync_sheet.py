"""Update the team's Google Sheets now (sources/sheets.py): the locked-in lists in Main, and the Web Data tab, in
every Sheet of GOOGLE_SHEET_ID. The site does it by itself a few seconds after a change; cron runs this every 10
minutes for what it misses.

Usage:
    python manage.py sync_sheet            # update both tabs of every Sheet
    python manage.py sync_sheet --dry-run  # read each Sheet and say what would change; nothing is written
    python manage.py sync_sheet --setup    # once per Sheet: give Main RD US 1-20 (does nothing where it has them)
    python manage.py sync_sheet --quiet    # cron: print nothing unless it fails

Output names students by code only. If one Sheet fails, the others are still updated, and the command ends with an
error.
"""

import logging

from django.core.management.base import BaseCommand, CommandError

from sources import sheets

log = logging.getLogger("sources.sheets")


class Command(BaseCommand):
    help = "Update the team's Google Sheets (Main's RD US columns and the Web Data tab)"

    def add_arguments(self, parser):
        parser.add_argument("--setup", action="store_true", help="Once per Sheet: give Main RD US 1-20")
        parser.add_argument("--dry-run", action="store_true", help="Say what would change; write nothing")
        parser.add_argument("--quiet", action="store_true", help="Print nothing unless it fails (cron)")

    def handle(self, *args, **opts):
        if not sheets.enabled():
            raise CommandError("Set GOOGLE_SHEETS_KEY_FILE and GOOGLE_SHEET_ID in .env")
        if opts["setup"]:
            for line in sheets.setup_all():
                self.stdout.write(line)
            return
        if opts["dry_run"]:
            for sheet_id in sheets.sheet_ids():
                try:
                    self.dry_run(sheets.Sheet(sheet_id=sheet_id))
                except Exception as e:
                    self.stdout.write(f"{sheet_id}: could not be read: {e}")
            return
        failed = []
        for sheet_id, done in sheets.sync_all():   # logs each failure itself (an alert on the server)
            if isinstance(done, Exception):
                failed.append(f"{sheet_id}: {done}")
                continue
            if not opts["quiet"]:
                self.stdout.write(
                    f"{done['title']}: {done['students']} students on the site ({done['locked']} locked "
                    f"in) and {done['not_signed_up']} not signed up. Main: {len(done['written'])} rows written"
                    + (f" ({', '.join(done['written'])})" if done["written"] else "") + ".")
                if done["not_found"]:
                    self.stdout.write(f"  Unresolved (no row, or two, in its Main): {', '.join(done['not_found'])}")
        if failed:
            raise CommandError("Not updated: " + "; ".join(failed))

    def dry_run(self, sheet):
        main = sheets.Main(sheet)
        everyone, missing = sheets.people(main)
        writes = sheets.main_writes(main, everyone)
        matched = [p for p in everyone if p["code"]]
        by_email = sum(1 for p in matched if p.get("matched_by") == "email")
        self.stdout.write(f"{main.sheet_title}: Main has {len(main.rows)} rows. {len(matched)} students on the site "
                          f"match a row ({by_email} by email, {len(matched) - by_email} by name); "
                          f"{len(everyone) - len(matched)} not signed up."
                          + ("" if not sheet.details or main.tabs[sheets.DETAILS]
                             else f" A {sheet.details!r} tab would be added.")
                          + (f" Its {sheet.details!r} tab is rewritten with every student's progress." if sheet.details
                             else " No progress tab (only Main's RD US 1-20)."))
        for code, w in writes.items():
            filled = sum(1 for v in w["values"][0] if v)
            self.stdout.write(f"  {code}: would write {filled} colleges to {w['range']}")
        if not writes:
            self.stdout.write("  Nothing to write to Main.")
        if missing:
            self.stdout.write(f"  Unresolved: {', '.join(missing)}")
