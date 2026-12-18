"""The Google Sheet sync (sources/sheets.py, decision 85): a fake Sheets API stands in for Google, so no test reaches
the team's Sheet. Run: python manage.py test colleges.test_sheets"""

import json
import os
import re
import tempfile
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

from cryptography.fernet import Fernet
from django.conf import settings
from django.contrib.auth.models import User
from django.test import override_settings
from django.utils import timezone

from colleges.models import CollegeChoice, Student, StudentFile, StudentIdentity
from colleges.tests import TestCase, make_colleges
from sources import sheets
from sources.students import email_fingerprint, encrypt

SHEET_ID = "test-sheet"
GREEN = {"rgbColor": {"red": 0.85, "green": 0.92, "blue": 0.83}}
HEADER_FMT = {"backgroundColorStyle": {"rgbColor": {"red": 0.07, "green": 0.33, "blue": 0.8}},
              "textFormat": {"fontFamily": "Arial", "bold": True}}
NAME_FMT = {"backgroundColorStyle": GREEN, "backgroundColor": GREEN["rgbColor"], "textFormat": {"fontFamily": "Montserrat"}}
OLD_HEADER = (["Last Name", "First Name", "Cohort", "College Counseling Lead", "ED Assignment"]
              + [f"RD Global {i}" for i in range(1, 6)] + [f"RD US {i}" for i in range(6, 21)])
NEW_HEADER = OLD_HEADER[:10] + sheets.US_COLUMNS


class Response:
    def __init__(self, data, status=200):
        self.status_code, self._data, self.text = status, data, json.dumps(data)

    def json(self):
        return self._data


class FakeGoogle:
    """The few Sheets API calls the module makes, on a Main tab held in memory; records every write."""

    def __init__(self, header, rows, columns=28, details_title="Web Data", title="Sheet A", main_title="Main"):
        self.values = [list(header)] + [list(r) for r in rows]
        self.details_title = details_title   # None: no such tab until addSheet
        self.columns = columns
        self.title, self.main_title = title, main_title
        self.posts = []

    @staticmethod
    def _path(url):
        """What follows the Sheet's id in the URL."""
        return unquote(re.sub(r"^[^/:]+", "", url.split("/spreadsheets/", 1)[1]))

    def get(self, url, params=None, timeout=None):
        path = self._path(url)
        params = params or {}
        if path == "/values/'Main'":
            return Response({"values": self.values})
        if path == "/values/'Main'!1:1":
            return Response({"values": [self.values[0]]})
        if "ranges" in params and "columnMetadata" in params["fields"]:
            return Response({"sheets": [{"data": [{"columnMetadata": [{"pixelSize": 227}]}]}]})
        if "ranges" in params:   # Main's name cells
            rows = [{"values": [HEADER_FMT, HEADER_FMT]}] + [{"values": [NAME_FMT, NAME_FMT]} for _ in self.values[1:]]
            return Response({"sheets": [{"data": [{"rowData": [
                {"values": [{"userEnteredFormat": f} for f in r["values"]]} for r in rows]}]}]})
        tabs = [{"properties": {"sheetId": 0, "title": self.main_title,
                                "gridProperties": {"rowCount": 1000, "columnCount": self.columns}},
                 "bandedRanges": [{"bandedRangeId": 1, "range": {"startRowIndex": 1}, "rowProperties": {
                     "firstBandColorStyle": {"rgbColor": {"red": 0.9}}, "secondBandColorStyle": {"rgbColor": {"red": 1}}}}]}]
        if self.details_title:
            tabs.append({"properties": {"sheetId": 7, "title": self.details_title,
                                        "gridProperties": {"rowCount": 1000, "columnCount": 26}},
                         "bandedRanges": [{"bandedRangeId": 99, "range": {}}]})
        return Response({"properties": {"title": self.title}, "sheets": tabs})

    def post(self, url, json=None, timeout=None):
        self.posts.append((self._path(url), json))
        for r in (json or {}).get("requests", []):
            if "addSheet" in r:
                self.details_title = r["addSheet"]["properties"]["title"]
        return Response({})

    def written_to_main(self):
        return [d for path, body in self.posts if path == "/values:batchUpdate" for d in body["data"]]

    def details(self, totals=False):
        """The details tab as written: rows of (value, format, note); the totals row under the students only if
        `totals`."""
        body = [b for path, b in self.posts if path == ":batchUpdate"][-1]
        cells = [r["updateCells"] for r in body["requests"] if "updateCells" in r and "rows" in r["updateCells"]][0]
        out = []
        for row in cells["rows"]:
            out.append([(next(iter(c["userEnteredValue"].values())) if "userEnteredValue" in c else "",
                         c.get("userEnteredFormat"), c.get("note"))
                        for c in row["values"]])
        return (out if totals else out[:-1]), body["requests"]


def main_row(last, first, us=()):
    return [last, first, "College Applicant", "Oleh", "Some ED College"] + ["Global"] * 5 + list(us)


class SheetsTest(TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["STUDENT_DATA_KEY"] = Fernet.generate_key().decode()
        super().setUpClass()

    def setUp(self):
        super().setUp()
        env = mock.patch.dict(os.environ, {"GOOGLE_SHEET_ID": SHEET_ID + ":Web Data", "GOOGLE_SHEETS_KEY_FILE": "data/key.json",
                                           "DJANGO_CSRF_TRUSTED_ORIGINS": "https://match.example.org"})
        env.start()
        self.addCleanup(env.stop)
        data_dir = override_settings(DATA_DIR=Path(tempfile.mkdtemp()))   # sheet_state.json: never the laptop's
        data_dir.enable()
        self.addCleanup(data_dir.disable)
        self.colleges = make_colleges(25)

    def student(self, name, cohort="", colleges=(), typed=(), locked=False, submitted=True, user=True, email="a@b.org"):
        st = Student.objects.create(cohort=cohort, submitted_at=timezone.now() if submitted else None,
                                    choices_locked_at=timezone.now() if locked else None,
                                    user=User.objects.create_user(f"u{Student.objects.count()}") if user else None)
        StudentIdentity.objects.create(student=st, name_encrypted=encrypt(name), email_encrypted=encrypt(email),
                                       email_hash=email_fingerprint(f"{st.code}@b.org"))
        rank = 0
        for c in colleges:
            rank += 1
            CollegeChoice.objects.create(student=st, college=c, rank=rank)
        for t in typed:
            rank += 1
            CollegeChoice.objects.create(student=st, other_name=t, rank=rank)
        return st

    def sync(self, rows, header=NEW_HEADER):
        google = FakeGoogle(header, rows)
        return google, sheets.sync(sheets.Sheet(session=google))

    def test_name_key_ignores_case_order_accents_and_apostrophes(self):
        self.assertEqual(sheets.name_key("Mar'yana  Kovalenko-Shevchuk"), sheets.name_key("KOVALENKO SHEVCHUK maryana"))
        self.assertEqual(sheets.name_key("Zoë Ivanenko"), sheets.name_key("zoe ivanenko"))
        self.assertNotEqual(sheets.name_key("Anna Ivanenko"), sheets.name_key("Hanna Ivanenko"))
        self.assertEqual(sheets.letter(0) + sheets.letter(25) + sheets.letter(26) + sheets.letter(29), "AZAAAD")

    def test_locked_in_list_goes_to_the_students_row_in_main(self):
        self.student("Olena Bondarenko", colleges=self.colleges[:3], typed=["Some College Abroad"], locked=True)
        google, done = self.sync([main_row("Melnyk", "Taras"), main_row("Bondarenko ", "olena")])
        (write,) = google.written_to_main()
        self.assertEqual(write["range"], "'Main'!K3:AD3")   # her row (row 3), RD US 1-20 only
        self.assertEqual(write["values"][0][:5], ["College 00", "College 01", "College 02", "Some College Abroad", ""])
        self.assertEqual(len(write["values"][0]), 20)
        self.assertEqual([path for path, _ in google.posts][0], "/values:batchUpdate")
        self.assertEqual(done["locked"], 1)
        self.assertEqual(len(done["written"]), 1)

    def test_twenty_colleges_fill_rd_us_1_to_20(self):
        self.student("Olena Bondarenko", colleges=self.colleges[:20], locked=True)
        google, _ = self.sync([main_row("Bondarenko", "Olena")])
        self.assertEqual(google.written_to_main()[0]["values"][0][-1], "College 19")

    def test_a_shorter_list_clears_the_cells_after_it(self):
        self.student("Olena Bondarenko", colleges=self.colleges[:2], locked=True)
        google, _ = self.sync([main_row("Bondarenko", "Olena", [f"Old {i}" for i in range(15)])])
        self.assertEqual(google.written_to_main()[0]["values"][0], ["College 00", "College 01"] + [""] * 18)

    def test_nothing_is_written_when_main_already_has_the_list(self):
        self.student("Olena Bondarenko", colleges=self.colleges[:2], locked=True)
        google, done = self.sync([main_row("Bondarenko", "Olena", ["College 00", "College 01"])])
        self.assertEqual(google.written_to_main(), [])
        self.assertEqual(done["written"], [])

    def test_unlocked_student_keeps_their_last_list_in_main(self):
        self.student("Olena Bondarenko", colleges=self.colleges[5:7], locked=False)
        google, _ = self.sync([main_row("Bondarenko", "Olena", ["College 00", "College 01"])])
        self.assertEqual(google.written_to_main(), [])
        rows, _ = google.details()
        header = [v for v, _, _ in rows[0]]
        row = dict(zip(header, [v for v, _, _ in rows[1]]))
        self.assertEqual(row["Current list (not locked in yet)"], "1. College 05; 2. College 06")

    def test_not_found_or_two_rows_writes_nothing_and_says_so(self):
        self.student("Olena Bondarenko", colleges=self.colleges[:2], locked=True)
        self.student("Iryna Tkachenko", colleges=self.colleges[:2], locked=True)
        google, done = self.sync([main_row("Bondarenko", "Olena"), main_row("Bondarenko", "Olena"),
                                  main_row("Melnyk", "Taras")])
        self.assertEqual(google.written_to_main(), [])
        rows, _ = google.details()
        header = [v for v, _, _ in rows[0]]
        self.assertEqual([r[0][0] for r in rows[1:]], ["Bondarenko", "Bondarenko", "Melnyk"])   # Main's rows only
        notes = [r[header.index("Note")][0] for r in rows[1:]]
        self.assertIn("so does another row in Main", notes[0])
        self.assertEqual(notes[2], "")
        self.assertEqual(len(done["not_found"]), 2)

    def test_details_tab_rows_and_look(self):
        st = self.student("Olena Bondarenko", colleges=self.colleges[:2], locked=True)
        StudentFile.objects.create(student=st, file_path="x.pdf")
        self.student("Not Submitted", submitted=False, user=False)
        self.student("Sample Student", cohort="sample", locked=True)
        self.student("Tester Account", cohort="tester")
        self.student("Beta Tester", cohort="beta", locked=True)
        google, done = self.sync([main_row("Bondarenko", "Olena")])
        rows, requests = google.details()
        header = [v for v, _, _ in rows[0]]
        self.assertEqual(header, [h for h, _ in sheets.DETAILS_COLUMNS])
        self.assertEqual(len(rows), 2)   # the header and Bondarenko: only Main's students
        self.assertEqual(done["students"], 1)
        olena = dict(zip(header, rows[1]))
        self.assertEqual(olena["Cohort"][0], "College Applicant")      # from Main
        self.assertEqual(olena["College Counseling Lead"][0], "Oleh")
        self.assertNotIn("Choices", olena)
        self.assertEqual(olena["Transcript"][0], "Yes (1 file)")
        self.assertEqual(olena["Colleges on list"][0], 2)
        self.assertEqual(olena["Current list (not locked in yet)"][0], "")   # locked in: the list is in Main
        self.assertEqual(olena["Last Name"][1], NAME_FMT)                   # her name cells as in Main, green
        self.assertEqual(olena["Student code"][1]["textFormat"]["link"]["uri"],
                         f"https://match.example.org/students/{st.code}/")
        self.assertEqual(rows[0][0][1]["backgroundColorStyle"], HEADER_FMT["backgroundColorStyle"])
        self.assertIn("overwritten", rows[0][0][2])
        self.assertEqual(done["not_found"], [s.code for s in Student.objects.filter(cohort="")
                                             if s.code != st.code])           # "Not Submitted": not in Main
        kinds = [next(iter(r)) for r in requests]
        self.assertEqual(kinds[0], "deleteBanding")                         # the old banding goes first
        band = [r for r in requests if "addBanding" in r][0]["addBanding"]["bandedRange"]
        self.assertEqual(band["rowProperties"]["firstBandColorStyle"], {"rgbColor": {"red": 0.9}})   # Main's
        self.assertEqual(band["range"]["startColumnIndex"], 2)   # the names keep their cohort colour

    def test_details_tab_follows_mains_cohort_groups(self):
        for name in ("Ann Yarema", "Bohdan Antonenko", "Chrystia Kovalenko", "Dmytro Babenko", "Zinoviy Unknown"):
            self.student(name)
        bs, re_ = "BS student (College applicant)", "College applicant (reapplicant)"
        rows = [main_row("Yarema", "Ann"), ["Kovalenko", "Chrystia", re_], ["Antonenko", "Bohdan", bs],
                ["Babenko", "Dmytro", "college applicant "]]
        google, _ = self.sync(rows)
        details, _ = google.details()
        self.assertEqual([r[0][0] for r in details[1:]], ["Babenko", "Yarema", "Kovalenko", "Antonenko"])

    def test_mains_students_without_an_account_get_a_row_with_no(self):
        self.student("Olena Bondarenko", colleges=self.colleges[:2], locked=True)
        google, done = self.sync([main_row("Bondarenko", "Olena"), main_row("Melnyk", "Taras"), ["", ""]])
        details, _ = google.details()
        header = [v for v, _, _ in details[0]]
        self.assertEqual(len(details), 3)   # the header, Bondarenko, Melnyk (the empty row left out)
        taras = dict(zip(header, [v for v, _, _ in details[2]]))
        self.assertEqual((taras.pop("Last Name"), taras.pop("First Name"), taras.pop("Cohort"),
                          taras.pop("College Counseling Lead")), ("Melnyk", "Taras", "College Applicant", "Oleh"))
        self.assertEqual(set(taras.values()), {""})
        self.assertNotIn("link", json.dumps(details[2][4][1]))
        self.assertEqual((done["students"], done["not_signed_up"]), (1, 1))
        self.assertEqual(len(google.written_to_main()), 1)

    def test_an_account_with_a_typo_is_named_on_the_students_row(self):
        typo = self.student("Olena Bondarenk", colleges=self.colleges[:2], locked=True)
        self.student("Hanna Ivanenko")
        google, done = self.sync([main_row("Bondarenko", "Olena"), main_row("Ivanenko", "Anna"),
                                  main_row("Melnyk", "Taras")])
        self.assertEqual(google.written_to_main(), [])   # a hint only: nothing goes to Main until the name is fixed
        details, _ = google.details()
        header = [v for v, _, _ in details[0]]
        by_last = {r[0][0]: dict(zip(header, [v for v, _, _ in r])) for r in details[1:]}
        self.assertEqual(len(details), 4)                # Main's three students, no row for the accounts themselves
        self.assertEqual(by_last["Bondarenko"]["Signed up"], "")
        self.assertIn(f'{typo.code} ("Olena Bondarenk")', by_last["Bondarenko"]["Note"])
        self.assertIn("Hanna Ivanenko", by_last["Ivanenko"]["Note"])   # Anna / Hanna: one letter, so it asks
        self.assertEqual(by_last["Melnyk"]["Note"], "")
        self.assertEqual(len(done["not_found"]), 2)
        self.assertTrue(sheets.similar("Olena Bondarenko", "Bondarenk Olena"))
        self.assertFalse(sheets.similar("Olena Bondarenko", "Taras Melnyk"))

    def test_two_accounts_on_one_row_show_the_locked_one(self):
        self.student("Olena Bondarenko", colleges=self.colleges[:1])
        locked = self.student("olena bondarenko", colleges=self.colleges[1:2], locked=True)
        google, _ = self.sync([main_row("Bondarenko", "Olena")])
        details, _ = google.details()
        header = [v for v, _, _ in details[0]]
        row = dict(zip(header, [v for v, _, _ in details[1]]))
        self.assertEqual(row["Student code"], locked.code)
        self.assertIn("Also an account with this name", row["Note"])
        self.assertEqual(google.written_to_main()[0]["values"][0][0], "College 01")

    def test_totals_under_signed_up_and_locked_in(self):
        self.student("Olena Bondarenko", colleges=self.colleges[:2], typed=["A College Abroad"], locked=True)
        self.student("Taras Melnyk")
        self.student("Not In Main", locked=True)
        google, _ = self.sync([main_row("Bondarenko", "Olena"), main_row("Melnyk", "Taras"), main_row("Shevchenko", "Ira")])
        rows, _ = google.details(totals=True)
        header = [v for v, _, _ in rows[0]]
        self.assertEqual(len(rows), 5)   # the header, three students, the totals
        self.assertIn('"Other" colleges', header)
        self.assertNotIn("Typed in by the student", header)
        olena = dict(zip(header, [v for v, _, _ in rows[1]]))
        self.assertEqual(olena['"Other" colleges'], 1)
        totals = dict(zip(header, rows[4]))
        g, l = sheets.letter(header.index("Signed up")), sheets.letter(header.index("Locked in"))
        self.assertEqual(totals["Signed up"][0], f"=COUNTA({g}2:{g}4)")
        self.assertEqual(totals["Locked in"][0], f"=COUNTA({l}2:{l}4)")
        self.assertEqual(totals["Signed up"][1]["horizontalAlignment"], "LEFT")
        self.assertEqual(totals["Signed up"][1]["backgroundColorStyle"], HEADER_FMT["backgroundColorStyle"])
        self.assertEqual({v for h, (v, _, _) in totals.items() if h not in sheets.TOTALS}, {""})
        body = [b for p, b in google.posts if p == ":batchUpdate"][-1]
        self.assertNotIn('"stringValue": ""', json.dumps(body))   # empty cells are blank, or COUNTA counts them
        # what the formulas will count: Bondarenko and Melnyk signed up (Shevchenko has no account), Bondarenko locked in
        self.assertEqual([r[header.index("Signed up")][0] != "" for r in rows[1:4]], [True, True, False])
        self.assertEqual([r[header.index("Locked in")][0] != "" for r in rows[1:4]], [True, False, False])

    def test_unresolved_accounts_are_marked_on_the_students_tab(self):
        typo = self.student("Olena Bondarenk", locked=True)
        twice = self.student("Ivan Petrenko")
        fine = self.student("Taras Melnyk")
        tester = self.student("Some Tester", cohort="tester")
        with override_settings(DATA_DIR=Path(tempfile.mkdtemp())):
            self.sync([main_row("Bondarenko", "Olena"), main_row("Petrenko", "Ivan"), main_row("Petrenko", "Ivan"),
                       main_row("Melnyk", "Taras")])
            with override_settings(SHEETS_SYNC=True):
                reasons = sheets.unresolved()
                self.assertEqual(set(reasons), {typo.code, twice.code})
                self.assertIn("row 2 has a near-identical one", reasons[typo.code])
                self.assertIn("2 rows in Main", reasons[twice.code])
                admin = User.objects.create_user("staff1", is_staff=True)
                self.client.force_login(admin)
                page = self.client.get("/students/").content.decode()
                detail = self.client.get(f"/students/{typo.code}/").content.decode()
            self.assertFalse(sheets.unresolved())   # the Sheet off: no labels
        self.assertEqual(page.count('class="badge unresolved"'), 3)   # the explanation above the table, and two students
        self.assertIn('<option value="unresolved">Unresolved</option>', page)
        self.assertIn("Sort by role", page)
        self.assertIn('<option value="submitted">Submitted but not locked in</option>', page)
        self.assertIn("Sort by user journey", page)
        self.assertNotIn("Add a student", page)
        self.assertIn('data-journey="locked" data-unresolved="1"', page)
        self.assertIn('class="badge unresolved"', detail)
        self.assertNotIn(fine.code + "", [c for c in reasons])
        self.assertNotIn(tester.code, reasons)

    def test_admin_can_make_a_student_a_tester(self):
        st = self.student("Olena Bondarenko")
        admin = User.objects.create_superuser("root1", password="x")
        self.client.force_login(admin)
        page = self.client.get(f"/admin/colleges/student/{st.pk}/change/").content.decode()
        self.assertIn('<option value="tester">Tester</option>', page)
        from colleges.admin import StudentAdminForm
        sample = Student.objects.create(cohort="sample")
        self.assertIn(("sample", "sample"), StudentAdminForm(instance=sample).fields["cohort"].choices)

    def test_a_renamed_details_tab_is_found_by_its_id(self):
        self.student("Olena Bondarenko")
        with override_settings(DATA_DIR=Path(tempfile.mkdtemp())):
            self.sync([main_row("Bondarenko", "Olena")])   # remembers the tabs' ids
            google = FakeGoogle(NEW_HEADER, [main_row("Bondarenko", "Olena")], details_title="Students")
            sheets.sync(sheets.Sheet(session=google))
        rows, _ = google.details()
        self.assertEqual(rows[1][0][0], "Bondarenko")

    def test_a_missing_web_data_tab_is_added(self):
        self.student("Olena Bondarenko")
        google = FakeGoogle(NEW_HEADER, [main_row("Bondarenko", "Olena")], details_title=None)
        sheets.sync(sheets.Sheet(session=google))
        self.assertEqual(google.posts[0], (":batchUpdate", {"requests": [{"addSheet": {"properties": {"title": "Web Data"}}}]}))
        rows, _ = google.details()
        self.assertEqual(rows[1][0][0], "Bondarenko")

    def test_ugs_email_matches_before_the_name(self):
        header = ["Last Name", "First Name", "Year", "UGS Email", "Cohort"] + [f"RD Global {i}" for i in range(1, 6)] \
            + sheets.US_COLUMNS
        def row(last, first, email):
            return [last, first, "26", email, "College Applicant"] + [""] * 5
        typo = self.student("Olena Bondarenk", colleges=self.colleges[:2], locked=True, email="OBondarenko@ugs.foundation")
        by_name = self.student("Taras Melnyk", colleges=self.colleges[2:3], locked=True, email="personal@gmail.com")
        google = FakeGoogle(header, [row("Bondarenko", "Olena", "obondarenko@ugs.foundation"),
                                     row("Melnyk", "Taras", "tmelnyk@ugs.foundation")])
        main = sheets.Main(sheets.Sheet(session=google))
        everyone, unresolved = sheets.people(main)
        self.assertEqual(unresolved, {})
        self.assertEqual({p["code"]: p["matched_by"] for p in everyone}, {typo.code: "email", by_name.code: "name"})
        writes = sheets.main_writes(main, everyone)
        self.assertEqual(writes[typo.code]["range"], "'Main'!K2:AD2")   # RD US 1-20 found by header, wherever they are
        self.assertEqual(writes[typo.code]["values"][0][:2], ["College 00", "College 01"])

    def test_setup_inserts_rd_us_after_rd_global_5(self):
        header = (["Last Name", "First Name", "Year", "UGS Email", "Cohort", "SAT", "DET", "Draft ED Assignment",
                   "CoPilot Suggestion", "ED Assignment"] + [f"ED Pref {i}" for i in range(1, 6)]
                  + ["Counseling notes", "College Counseling Lead"] + [f"RD Global {i}" for i in range(1, 6)])
        google = FakeGoogle(header, [], columns=26, title="Counselors")
        text = sheets.setup(sheets.Sheet(session=google))
        self.assertEqual(text, "Counselors: RD US 1-20 added as W-AP, after RD Global 5.")
        (_, body), = google.posts
        insert = body["requests"][0]["insertDimension"]["range"]
        self.assertEqual((insert["startIndex"], insert["endIndex"]), (22, 42))   # after V, nothing overwritten
        names = [c["userEnteredValue"]["stringValue"] for c in body["requests"][2]["updateCells"]["rows"][0]["values"]]
        self.assertEqual(names, sheets.US_COLUMNS)
        width = body["requests"][3]["updateDimensionProperties"]["range"]
        self.assertEqual((width["startIndex"], width["endIndex"]), (22, 42))
        with self.assertRaisesRegex(sheets.SheetError, "RD Global 5"):
            sheets.setup(sheets.Sheet(session=FakeGoogle(header[:-1], [])))
        broken = header + ["RD US 1=IFERROR(...)"] + sheets.US_COLUMNS[1:]   # a formula pasted into the header
        with self.assertRaisesRegex(sheets.SheetError, r"missing: RD US 1\)"):
            sheets.setup(sheets.Sheet(session=FakeGoogle(broken, [], columns=50)))

    def test_every_sheet_is_synced_and_one_failing_does_not_stop_the_others(self):
        self.student("Olena Bondarenko", colleges=self.colleges[:1], locked=True)
        missing = self.student("Taras Melnyk")
        first = FakeGoogle(NEW_HEADER, [main_row("Bondarenko", "Olena"), main_row("Melnyk", "Taras")], title="First")
        second = FakeGoogle(NEW_HEADER, [main_row("Bondarenko", "Olena")], title="Counselors")
        broken = FakeGoogle(NEW_HEADER, [], main_title="Students")   # no tab named Main
        with mock.patch.dict(os.environ, {"GOOGLE_SHEET_ID": "id-1, id-2:RD Source,id-3:Web Data"}), override_settings(SHEETS_SYNC=True), \
                self.assertLogs("sources.sheets", "ERROR"), mock.patch("sources.sheets.time.sleep") as sleep:
            results = dict(sheets.sync_all({"id-1": first, "id-2": second, "id-3": broken}))
            sleep.assert_called_once_with(sheets.RETRY_SECONDS)   # the broken one was tried twice
            self.assertEqual(results["id-1"]["title"], "First")
            self.assertEqual(results["id-2"]["not_found"], [missing.code])
            self.assertIsInstance(results["id-3"], sheets.SheetError)
            self.assertEqual(len(first.written_to_main()) + len(second.written_to_main()), 2)   # both Mains
            self.assertEqual([p for p, _ in first.posts], ["/values:batchUpdate"])   # Main only: no progress tab
            self.assertEqual(second.posts[0][1]["requests"][0]["addSheet"]["properties"]["title"], "RD Source")
            self.assertEqual(sheets.unresolved(), {missing.code: "Counselors: No row in Main has this name: rename them "
                                                                 "to the name in Main, or add them to Main"})

    def test_a_failure_that_passes_on_retry_is_no_alert(self):
        """Google briefly unavailable (503), or a sync that ran at the same moment: tried again, no ERROR."""
        with mock.patch.dict(os.environ, {"GOOGLE_SHEET_ID": "id-1"}), override_settings(SHEETS_SYNC=True), \
                mock.patch("sources.sheets.time.sleep") as sleep, \
                mock.patch("sources.sheets.sync", side_effect=[sheets.SheetError("Google Sheets answered 503"),
                                                               {"title": "First"}]), \
                self.assertLogs("sources.sheets", "WARNING") as logs:
            results = dict(sheets.sync_all({"id-1": FakeGoogle(NEW_HEADER, [])}))
        self.assertEqual(results["id-1"], {"title": "First"})
        sleep.assert_called_once_with(sheets.RETRY_SECONDS)
        self.assertEqual([r.levelname for r in logs.records], ["WARNING"])

    def test_syncs_take_turns_through_a_lock_file(self):
        with sheets._one_at_a_time():
            self.assertTrue((settings.DATA_DIR / "sheet_sync.lock").exists())

    def test_students_text_is_never_a_formula(self):
        self.student("Olena Bondarenko", typed=['=IMPORTXML("http://x","//a")'], locked=False)
        google, _ = self.sync([main_row("Bondarenko", "Olena")])
        rows, _ = google.details()
        body = [b for p, b in google.posts if p == ":batchUpdate"][-1]
        formulas = [c["userEnteredValue"]["formulaValue"] for r in body["requests"] if "rows" in r.get("updateCells", {})
                    for row in r["updateCells"]["rows"] for c in row["values"]
                    if "formulaValue" in c.get("userEnteredValue", {})]
        self.assertEqual(len(formulas), 2)   # the totals, nothing else
        self.assertTrue(all(f.startswith("=COUNTA(") for f in formulas))
        self.assertIn("IMPORTXML", rows[1][-1][0])

    def test_main_without_rd_us_1_20_is_refused(self):
        self.student("Olena Bondarenko", colleges=self.colleges[:2], locked=True)
        with self.assertRaisesRegex(sheets.SheetError, "sync_sheet --setup"):
            self.sync([main_row("Bondarenko", "Olena")], header=OLD_HEADER)

    def test_setup_renames_and_adds_columns(self):
        google = FakeGoogle(OLD_HEADER, [main_row("Bondarenko", "Olena")])
        text = sheets.setup(sheets.Sheet(session=google))
        self.assertIn("K-Y renamed to RD US 1-15, Z-AD added", text)
        (path, body), = google.posts
        kinds = [next(iter(r)) for r in body["requests"]]
        self.assertEqual(kinds, ["appendDimension", "copyPaste", "updateCells", "updateDimensionProperties"])
        self.assertEqual(body["requests"][0]["appendDimension"]["length"], 2)   # 28 columns -> 30 (A-AD)
        names = [c["userEnteredValue"]["stringValue"] for c in body["requests"][2]["updateCells"]["rows"][0]["values"]]
        self.assertEqual(names, sheets.US_COLUMNS)
        self.assertEqual(body["requests"][2]["updateCells"]["start"]["columnIndex"], 10)   # K
        google2 = FakeGoogle(NEW_HEADER, [])
        self.assertIn("nothing to do", sheets.setup(sheets.Sheet(session=google2)))
        self.assertEqual(google2.posts, [])
        with self.assertRaises(sheets.SheetError):
            sheets.setup(sheets.Sheet(session=FakeGoogle(OLD_HEADER[:12], [])))

    def test_changes_sync_soon_except_samples_and_other_databases(self):
        with override_settings(SHEETS_SYNC=True), mock.patch.object(sheets, "soon") as soon:
            real = self.student("Olena Bondarenko")
            sample = self.student("Sample Student", cohort="sample")
            soon.reset_mock()
            sheets.changed(real)
            sheets.changed(CollegeChoice(student=real, rank=1))
            self.assertEqual(soon.call_count, 2)
            soon.reset_mock()
            sheets.changed(sample)
            sheets.changed(real, using="other")
            self.assertEqual(soon.call_count, 0)
            real.save()   # through the signal in colleges/apps.py
            self.assertEqual(soon.call_count, 1)

    def test_off_in_tests_and_without_settings(self):
        self.assertFalse(sheets.enabled())   # SHEETS_SYNC is off in tests
        with override_settings(SHEETS_SYNC=True):
            self.assertTrue(sheets.enabled())
            with mock.patch.dict(os.environ, {"GOOGLE_SHEET_ID": ""}):
                self.assertFalse(sheets.enabled())
