"""The team's Google Sheets of applicants' colleges: the site keeps two tabs of each up to date (decision 85).

GOOGLE_SHEET_ID can name several Sheets, comma-separated (since 2026-12-03: the first Sheet and the counselors' own,
whose Main has more columns: UGS Email, SAT, ED preferences, notes). Each is synced on its own, the same way: a
problem with one (a tab renamed away, access removed) is an alert and the others still update.

- Main (the team's tab, one row per student: names, cohort, counseling lead, ED, RD Global 1-5, RD US 1-20). When a
  student locks in their choices, their colleges go into RD US 1-20 of their row, in their order. Nothing else in
  Main is written, and a row changes only while its student is locked in: after "Unlock", Main keeps the last
  locked-in list until they lock in again. The row is found by the student's email, where Main has a "UGS Email"
  column, else by their name as they signed up, compared with First Name + Last Name (capitals, accents,
  apostrophes, hyphens, extra spaces and the order of the names do not count), so counselors can sort and insert rows
  freely. Columns are found by their header, wherever they are. No row, or two rows: nothing is written.
- Web Data (the site's tab): one row per student in Main, and only those, with what the site knows
  (signed up, last signed in, submitted, transcript, the AI's review, the list, locked in). A student with no account
  on the site: names, cohort and lead only, and in Note an account with a near-identical name, if
  any (a typo at sign-up: correct the name on the site's Students tab and the next sync matches it). Rewritten whole
  at every sync in Main's look (its header, its name cells and their colours, its banding), in Main's order: grouped
  by Main's Cohort, the groups in the order they first appear in Main, by last name within a group. The accounts
  that match no row (or two) are not on it: the Students tab marks them "Unresolved", with why and in which Sheet
  (unresolved(), saved by each sync in data/sheet_state.json). A Sheet without a Web Data tab gets one. Under the last
  student, in the header's colours: how many signed up and how many are locked in (COUNTA formulas, so they also
  count right while someone filters or edits the tab). Changes typed into it are overwritten.

When: a few seconds after a student's data changes (soon(), from the signals in colleges/apps.py; changes in the
meantime go in the same sync), and every 10 minutes from cron (`python manage.py sync_sheet`) for what the signals
cannot see. A sync reads Main again each time and writes only cells that differ. Only current applicants are sent:
never the sample students, testers or beta testers (the accounts from before 2026-10-31).

Off without GOOGLE_SHEETS_KEY_FILE and GOOGLE_SHEET_ID in .env, and in tests. The key is a Google Cloud service
account's (docs/deploy.md); the Sheet must be shared with its email as an editor. A failed sync is logged as an error
(a Telegram alert on the server) and the site carries on. Main's RD US 1-20 columns are added once with
`sync_sheet --setup`: after RD Global 5 (or, in the first Sheet, in place of the old RD US 6-20).
"""

import logging
import os
import threading
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from django.conf import settings

log = logging.getLogger(__name__)

MAIN = "Main"
DETAILS = "Web Data"   # "RD Assignment Details" until 2026-11-23
N_US = 20
US_COLUMNS = [f"RD US {i}" for i in range(1, N_US + 1)]
LAST, FIRST = "Last Name", "First Name"
EMAIL = "UGS Email"                              # in Main, optional: matched before the name
COPIED = ("Cohort", "College Counseling Lead")   # copied from the student's Main row to the details tab
NOT_SENT = ("sample", "tester", "beta")          # fictional students, testers' accounts, the beta testers
SHOWN_IN = ZoneInfo("Europe/Kyiv")               # the times on the details tab
DELAY_SECONDS = 5
MAX_TYPOS = 2                                    # letters apart for "Maybe signed up with a typo"
TIMEOUT = 30
RETRY_SECONDS = 30   # a failed Sheet is tried once more after this, before an alert
API = "https://sheets.googleapis.com/v4/spreadsheets/{id}"
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]

# Main's header before `sync_sheet --setup`: RD US 6-20 after the five RD Global columns (the first Sheet), or no RD
# US column at all (then RD US 1-20 go after this one)
OLD_US_COLUMNS = [f"RD US {i}" for i in range(6, 21)]
AFTER = "RD Global 5"

# The details tab: (header, column width in pixels)
DETAILS_COLUMNS = [
    (LAST, 140), (FIRST, 160), ("Cohort", 220), ("College Counseling Lead", 170), ("Student code", 110),
    ("Note", 260), ("Signed up", 130), ("Last signed in", 130), ("Application submitted", 150),
    ("Application last updated", 160), ("Transcript", 130), ("AI review", 180), ("Colleges on list", 110),
    ('"Other" colleges', 120), ("Locked in", 130), ("Current list (not locked in yet)", 700),
]
# Main's look, when Main cannot be read for it (Main's own values on 2026-11-10)
BODY_FORMAT = {"textFormat": {"fontFamily": "Arial", "fontSize": 10}}
BANDS = {"firstBandColorStyle": {"rgbColor": {"red": 0.972549, "green": 0.9764706, "blue": 0.98039216}},
         "secondBandColorStyle": {"rgbColor": {"red": 1, "green": 1, "blue": 1}}}


class SheetError(Exception):
    """The Sheet is not as this module expects (a tab or a column missing): nothing was written."""


def enabled():
    return bool(getattr(settings, "SHEETS_SYNC", False) and os.environ.get("GOOGLE_SHEET_ID", "").strip()
                and os.environ.get("GOOGLE_SHEETS_KEY_FILE", "").strip())


def _configured():
    """{sheet id: its details tab's name, or None} from GOOGLE_SHEET_ID: comma-separated entries, each a Sheet's id,
    alone (only Main's RD US 1-20 are kept up to date) or followed by ":" and the tab the site rewrites with every
    student's progress (e.g. `1abc...:RD Source`). Sheet ids never contain ":"."""
    out = {}
    for entry in os.environ.get("GOOGLE_SHEET_ID", "").split(","):
        sheet_id, _, tab = entry.partition(":")
        if sheet_id.strip():
            out[sheet_id.strip()] = tab.strip() or None
    return out


def sheet_ids():
    """The Sheets to keep up to date, in GOOGLE_SHEET_ID's order."""
    return list(_configured())


def _key_file():
    path = os.environ["GOOGLE_SHEETS_KEY_FILE"].strip()
    return path if os.path.isabs(path) else str(settings.BASE_DIR / path)


class Sheet:
    """The Sheets API for one Sheet: `sheet_id`, else the first in GOOGLE_SHEET_ID. `session` replaces the signed-in
    one (tests)."""

    def __init__(self, session=None, sheet_id=None, details=False):
        if session is None:
            from google.auth.transport.requests import AuthorizedSession
            from google.oauth2 import service_account
            creds = service_account.Credentials.from_service_account_file(_key_file(), scopes=SCOPES)
            session = AuthorizedSession(creds)
        self.session = session
        self.id = sheet_id or sheet_ids()[0]
        self.details = _configured().get(self.id) if details is False else details   # the details tab, or None
        self.base = API.format(id=self.id)

    def _check(self, r):
        if r.status_code != 200:
            raise SheetError(f"Google Sheets answered {r.status_code}: {r.text[:300]}")
        return r.json()

    def get(self, path="", **params):
        return self._check(self.session.get(self.base + path, params=params, timeout=TIMEOUT))

    def post(self, path, body):
        return self._check(self.session.post(self.base + path, json=body, timeout=TIMEOUT))


# ---------------------------------------------------------------- reading Main


def name_key(name):
    """The words of a name, sorted, in plain lower-case letters: "Kateryna  Mar'yanenko" and "MARYANENKO kateryna"
    give the same key."""
    text = unicodedata.normalize("NFKD", name or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).casefold()
    text = "".join(ch for ch in text if ch not in "'’ʼ`´")
    text = "".join(ch if ch.isalnum() else " " for ch in text)
    return tuple(sorted(text.split()))


def letter(index):
    """0 -> A, 25 -> Z, 26 -> AA."""
    out = ""
    index += 1
    while index:
        index, rest = divmod(index - 1, 26)
        out = chr(65 + rest) + out
    return out


def quoted(title):
    return "'" + title.replace("'", "''") + "'"


class Main:
    """Main as read at the start of a sync: its header, its rows, and the look the details tab copies."""

    def __init__(self, sheet):
        meta = sheet.get(fields="properties(title),"
                                "sheets(properties(sheetId,title,gridProperties(rowCount,columnCount)),bandedRanges)")
        self.sheet_title = meta.get("properties", {}).get("title", sheet.id)
        by_title = {s["properties"]["title"]: s for s in meta.get("sheets", [])}
        by_id = {s["properties"]["sheetId"]: s for s in meta.get("sheets", [])}
        known = _state(sheet.id).get("tabs", {})
        self.tabs = {}
        for name, title in ((MAIN, MAIN), (DETAILS, sheet.details)):
            # by its name, else by the id the last sync saw (Google keeps a tab's id when it is renamed); the details
            # tab is None when this Sheet has none, or it is missing (sync() adds it)
            if title is None:
                self.tabs[name] = None
                continue
            tab = by_title.get(title) or by_id.get(known.get(name))
            if tab is None and name == MAIN:
                raise SheetError(f"{self.sheet_title}: no tab named {MAIN!r} (renamed? change MAIN in sources/sheets.py)")
            self.tabs[name] = tab
        self.title = self.tabs[MAIN]["properties"]["title"]   # Main's name now
        values = sheet.get(f"/values/{quoted(self.title)}").get("values", [])
        self.header = [h.strip() for h in values[0]] if values else []
        self.rows = values[1:]   # self.rows[i] is the Sheet's row i + 2
        self.col = {h: i for i, h in enumerate(self.header) if h}
        missing = [h for h in (LAST, FIRST, *US_COLUMNS) if h not in self.col]
        if missing:
            raise SheetError(f"{self.sheet_title}: Main has no column {missing[0]!r}"
                             + (" (run `python manage.py sync_sheet --setup` once)" if missing[0] in US_COLUMNS else ""))
        us = [self.col[h] for h in US_COLUMNS]
        if us != list(range(us[0], us[0] + N_US)):
            raise SheetError(f"{self.sheet_title}: Main's RD US 1-20 columns are not next to each other, in order")
        self.us_first = us[0]
        self.by_name, self.by_email = {}, {}
        for i, row in enumerate(self.rows):
            key = name_key(f"{self.cell(i, FIRST)} {self.cell(i, LAST)}")
            if key:
                self.by_name.setdefault(key, []).append(i)
            email = self.cell(i, EMAIL).casefold()
            if email:
                self.by_email.setdefault(email, []).append(i)
        # The look: the header cell and each row's name cells (their colour follows the student's cohort)
        names = sorted((self.col[LAST], self.col[FIRST]))
        grid = sheet.get(ranges=f"{quoted(self.title)}!{letter(names[0])}1:{letter(names[1])}{len(values) or 1}",
                         includeGridData="true", fields="sheets(data(rowData(values(userEnteredFormat))))")
        rows = grid["sheets"][0]["data"][0].get("rowData", [])

        def fmt(r, column):
            cells = rows[r].get("values", []) if r < len(rows) else []
            k = self.col[column] - names[0]
            return cells[k].get("userEnteredFormat") if k < len(cells) else None

        self.header_format = fmt(0, LAST) or {}
        self.name_formats = {i: (fmt(i + 1, LAST), fmt(i + 1, FIRST)) for i in range(len(self.rows))}
        bands = [b for b in self.tabs[MAIN].get("bandedRanges", []) if b["range"].get("startRowIndex", 0) >= 1]
        props = bands[0].get("rowProperties", {}) if bands else {}
        self.bands = {k: props[k] for k in BANDS if k in props} or BANDS

    def cell(self, i, column):
        row = self.rows[i]
        k = self.col.get(column)
        return row[k].strip() if k is not None and k < len(row) else ""

    def us(self, i):
        """The row's RD US 1-20, as 20 strings."""
        row = self.rows[i]
        return [(row[k].strip() if k < len(row) else "") for k in range(self.us_first, self.us_first + N_US)]

    def group(self, i):
        """The place of the row's Cohort among Main's cohorts, in the order they first appear ("College Applicant" and
        "college applicant " are one group)."""
        if not hasattr(self, "_groups"):
            self._groups = {}
            for r in range(len(self.rows)):
                self._groups.setdefault(" ".join(self.cell(r, "Cohort").casefold().split()), len(self._groups))
        return self._groups[" ".join(self.cell(i, "Cohort").casefold().split())]

    def find(self, name):
        """The rows (indexes into self.rows) whose First Name + Last Name is `name`."""
        key = name_key(name)
        return self.by_name.get(key, []) if key else []

    def match(self, email, name):
        """(the rows of the student with this email and name, "email" or "name"): by UGS Email when Main has the
        column and exactly one row has it, else by name."""
        rows = self.by_email.get((email or "").strip().casefold(), []) if EMAIL in self.col and email else []
        return (rows, "email") if len(rows) == 1 else (self.find(name), "name")


# ---------------------------------------------------------------- what the site knows


def students():
    """The students whose data goes to the Sheet: the current applicants (not NOT_SENT)."""
    from colleges.models import Student
    return list(Student.objects.exclude(cohort__in=NOT_SENT).select_related("user", "identity")
                .prefetch_related("choices__college", "files"))


def _when(dt):
    return dt.astimezone(SHOWN_IN).strftime("%Y-%m-%d %H:%M") if dt else ""


def _last_update(student):
    times = [t for t in (student.attributes or {}).get("updates") or [] if isinstance(t, str)]
    try:
        return _when(datetime.fromisoformat(max(times))) if times else ""
    except ValueError:
        return ""


def _newest_runs(ids):
    from colleges.models import AIMatch
    newest = {}
    for run in (AIMatch.objects.filter(student_id__in=ids).order_by("student_id", "-created_at", "-id")
                .values("student_id", "status", "created_at", "finished_at")):
        newest.setdefault(run["student_id"], run)
    return newest


def _review(run):
    if not run:
        return ""
    if run["status"] == "pending":
        return f"Running since {_when(run['created_at'])}"
    return f"{'Done' if run['status'] == 'done' else 'Failed'} {_when(run['finished_at'] or run['created_at'])}"


def _student_link(code):
    """The student's page on the counselors' Students tab, on the site's address (DJANGO_CSRF_TRUSTED_ORIGINS);
    None on a laptop."""
    origins = [o.strip() for o in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]
    return f"{origins[0].rstrip('/')}/students/{code}/" if origins else None


def similar(a, b):
    """True when two names differ by at most MAX_TYPOS letters (added, missing or changed), in any order of the words:
    "Olena Bondarenko" and "Bondarenk Olena". Only ever a hint for counselors: nothing is written because of it."""
    from itertools import permutations
    ka, kb = name_key(a), name_key(b)
    if not ka or len(ka) != len(kb) or len(ka) > 4:
        return False
    return min(sum(_typos(x, y) for x, y in zip(ka, order)) for order in permutations(kb)) <= MAX_TYPOS


def _typos(a, b):
    """The edit distance between two words."""
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _account_details(st, run, others):
    choices = sorted(st.choices.all(), key=lambda c: c.rank)
    locked = bool(st.choices_locked_at)
    transcripts = sum(1 for f in st.files.all() if f.kind == "transcript")
    return choices, {
        "Student code": st.code,
        "Note": (f"Also an account with this name: {', '.join(others)} (this row shows {st.code}, "
                 f"{'locked in' if locked else 'updated last'})" if others else ""),
        "Signed up": _when(st.user.date_joined) if st.user else "",
        "Last signed in": _when(st.user.last_login) if st.user else "",
        "Application submitted": _when(st.submitted_at),
        "Application last updated": _last_update(st),
        "Transcript": f"Yes ({transcripts} file{'s' if transcripts != 1 else ''})" if transcripts else "No",
        "AI review": _review(run),
        "Colleges on list": len(choices),
        '"Other" colleges': sum(1 for c in choices if not c.college_id),   # typed in by the student
        "Locked in": _when(st.choices_locked_at),
        "Current list (not locked in yet)": (
            "; ".join(f"{c.rank}. {c.name}{'' if c.college_id else ' (typed in)'}" for c in choices)
            if st.submitted_at and not locked else ""),
    }


def people(main):
    """(one dict per student in Main, in Main's order: what both tabs need; {code: why} of the accounts that match no
    row of Main, or two: the Students tab's "Unresolved"). The details tab has Main's students only; an account matches
    a row by email (Main.match), else by name. A row with no account is empty but for the names, cohort and lead, and
    its Note names an account with a near-identical name if there is one (a typo at sign-up: a counselor corrects the
    name on the site's Students tab, and the next sync matches it)."""
    from sources import accounts
    from sources.students import decrypt
    sts = students()
    runs = _newest_runs([st.pk for st in sts])
    by_row, unmatched, shared, how = {}, [], {}, {}
    for st in sts:
        name = accounts.stored_name(st)
        identity = getattr(st, "identity", None)
        rows, how[st.pk] = main.match(decrypt(identity.email_encrypted) if identity else "", name)
        if len(rows) == 1:
            by_row.setdefault(rows[0], []).append(st)
        else:
            unmatched.append((st, name))
            for r in rows:
                shared.setdefault(r, []).append(st.code)
    out = []
    for i in range(len(main.rows)):
        last, first = main.cell(i, LAST), main.cell(i, FIRST)
        if not (last or first):
            continue
        details = dict.fromkeys((h for h, _ in DETAILS_COLUMNS), "")
        details.update({LAST: last, FIRST: first, **{c: main.cell(i, c) for c in COPIED}})
        person = {"student": None, "code": "", "row": i, "locked": False, "first": first, "last": last,
                  "group": main.group(i), "colleges": [], "details": details}
        accs = sorted(by_row.get(i, []), key=lambda s: (bool(s.choices_locked_at), s.updated_at), reverse=True)
        if accs:
            st = accs[0]
            choices, more = _account_details(st, runs.get(st.pk), [s.code for s in accs[1:]])
            details.update(more)
            person.update(student=st, code=st.code, locked=bool(st.choices_locked_at),
                          colleges=[c.name for c in choices][:N_US], matched_by=how[st.pk])
        else:   # no account: Signed up and the rest stay empty
            if i in shared:
                details["Note"] = (f"Account {', '.join(shared[i])} has this name, but so does another row in Main: "
                                   "keep one row")
            else:
                near = [f'{st.code} ("{name.strip()}")' for st, name in unmatched if similar(name, f"{first} {last}")]
                if near:
                    details["Note"] = (f"Maybe signed up with a typo: {', '.join(near)}. If it is this student, "
                                       "correct the name on the site's Students tab")
        out.append(person)
    out.sort(key=lambda p: (p["group"], p["last"].casefold(), p["first"].casefold()))
    reasons = {}
    for st, name in unmatched:
        rows = main.find(name)
        if rows:
            reasons[st.code] = f"{len(rows)} rows in Main have this name: keep one"
        else:
            near = [i + 2 for i in range(len(main.rows))
                    if similar(name, f"{main.cell(i, FIRST)} {main.cell(i, LAST)}")]
            reasons[st.code] = (f"No row in Main has this {'email or ' if EMAIL in main.col else ''}name" + (
                f"; row {', '.join(map(str, near))} has a near-identical one: if it is this student, rename them to "
                "the name in Main" if near else ": rename them to the name in Main, or add them to Main"))
    return out, reasons


# ---------------------------------------------------------------- writing


def main_writes(main, everyone):
    """{student code: value range} to write to Main: RD US 1-20 of each locked-in student found there, if they
    differ."""
    data = {}
    for p in everyone:
        if p["row"] is None or not p["locked"]:
            continue
        new = (p["colleges"] + [""] * N_US)[:N_US]
        if new != main.us(p["row"]):
            n = p["row"] + 2
            data[p["code"]] = {"range": f"{quoted(main.title)}!{letter(main.us_first)}{n}:"
                                        f"{letter(main.us_first + N_US - 1)}{n}", "values": [new]}
    return data


def _value(v):
    if isinstance(v, (int, float)):
        return {"numberValue": v}
    return {"stringValue": str(v)}   # never a formula: names and typed-in colleges are the students' text


def _no_fill(fmt):
    return {k: v for k, v in (fmt or {}).items() if k not in ("backgroundColor", "backgroundColorStyle")}


TOTALS = ("Signed up", "Locked in")   # counted in the row under the last student


def details_requests(main, everyone, now=None):
    """The batchUpdate requests that rewrite the details tab whole, in Main's look."""
    tab = main.tabs[DETAILS]
    sid = tab["properties"]["sheetId"]
    grid = tab["properties"].get("gridProperties", {})
    width, height = len(DETAILS_COLUMNS), len(everyone) + 2   # the header, the students, the totals
    reqs = [{"deleteBanding": {"bandedRangeId": b["bandedRangeId"]}} for b in tab.get("bandedRanges", [])]
    if grid.get("columnCount", 0) < width:
        reqs.append({"appendDimension": {"sheetId": sid, "dimension": "COLUMNS",
                                         "length": width - grid.get("columnCount", 0)}})
    if grid.get("rowCount", 0) < height:
        reqs.append({"appendDimension": {"sheetId": sid, "dimension": "ROWS", "length": height - grid.get("rowCount", 0)}})
    reqs.append({"updateCells": {"range": {"sheetId": sid}, "fields": "userEnteredValue,userEnteredFormat,note"}})

    header = dict(main.header_format, wrapStrategy="WRAP")
    stamp = _when(now or datetime.now(SHOWN_IN))
    rows = [{"values": [{"userEnteredValue": {"stringValue": h}, "userEnteredFormat": header} for h, _ in DETAILS_COLUMNS]}]
    rows[0]["values"][0]["note"] = (f"Written by the college match site at {stamp} (Kyiv time; every time is Kyiv "
                                    "time). The site rewrites this tab: changes typed here are overwritten.")
    plain_names = [_no_fill(f) for f in main.name_formats.get(0, (None, None))]
    for p in everyone:
        names = main.name_formats.get(p["row"]) if p["row"] is not None else plain_names
        cells = []
        for h, _ in DETAILS_COLUMNS:
            fmt = (names[0] if h == LAST else names[1] if h == FIRST else None) or BODY_FORMAT
            cell = {"userEnteredFormat": fmt}
            if p["details"][h] != "":   # an empty cell stays blank: COUNTA would count empty text
                cell["userEnteredValue"] = _value(p["details"][h])
            link = _student_link(p["code"]) if h == "Student code" and p["code"] else None
            if link:
                cell["userEnteredFormat"] = dict(fmt, textFormat=dict(fmt.get("textFormat", {}), link={"uri": link}))
            cells.append(cell)
        rows.append({"values": cells})
    # The totals: how many cells under Signed up and Locked in are filled (a time each), as formulas the Sheet keeps
    # counting; the site's own text, never a student's.
    total = dict(main.header_format, horizontalAlignment="LEFT", wrapStrategy="OVERFLOW_CELL")
    headers = [h for h, _ in DETAILS_COLUMNS]
    last_row = len(everyone) + 1
    rows.append({"values": [
        {"userEnteredValue": {"formulaValue": f"=COUNTA({letter(k)}2:{letter(k)}{last_row})"}, "userEnteredFormat": total}
        if h in TOTALS else {"userEnteredFormat": BODY_FORMAT}
        for k, h in enumerate(headers)]})
    reqs.append({"updateCells": {"start": {"sheetId": sid, "rowIndex": 0, "columnIndex": 0}, "rows": rows,
                                 "fields": "userEnteredValue,userEnteredFormat,note"}})
    if everyone:
        reqs.append({"addBanding": {"bandedRange": {
            # not over the name cells: banding hides a cell's own colour, and theirs is the cohort's, from Main
            "range": {"sheetId": sid, "startRowIndex": 1, "endRowIndex": len(everyone) + 1, "startColumnIndex": 2,
                      "endColumnIndex": width},
            "rowProperties": main.bands}}})
    widths = [px for _, px in DETAILS_COLUMNS] + [100] * max(0, grid.get("columnCount", 0) - width)   # the rest: default
    for i, px in enumerate(widths):
        reqs.append({"updateDimensionProperties": {
            "range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": i, "endIndex": i + 1},
            "properties": {"pixelSize": px}, "fields": "pixelSize"}})
    reqs.append({"updateSheetProperties": {"properties": {"sheetId": sid, "gridProperties": {"frozenRowCount": 1}},
                                           "fields": "gridProperties.frozenRowCount"}})
    return reqs


_sync_lock = threading.Lock()


@contextmanager
def _one_at_a_time():
    """One sync at a time, across threads and also across processes (the site's two gunicorn workers and the cron
    job), by a lock file in data/. Two syncs at once read the same row stripes, the first replaces them and the
    second's request to delete them fails (a 400 alert on 2026-12-08)."""
    with _sync_lock:
        try:
            import fcntl
        except ImportError:   # not on Linux or macOS: threads only
            fcntl = None
        with open(settings.DATA_DIR / "sheet_sync.lock", "a") as f:
            if fcntl:
                fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                if fcntl:
                    fcntl.flock(f, fcntl.LOCK_UN)


def sync(sheet=None):
    """Update both tabs of one Sheet now (the first one without `sheet`). Returns what was done (counts and student
    codes only, no names) for sync_sheet."""
    with _one_at_a_time():
        sheet = sheet or Sheet()
        main = Main(sheet)
        if sheet.details and main.tabs[DETAILS] is None:
            sheet.post(":batchUpdate", {"requests": [{"addSheet": {"properties": {"title": sheet.details}}}]})
            main = Main(sheet)
        everyone, not_found = people(main)
        writes = main_writes(main, everyone)
        if writes:
            sheet.post("/values:batchUpdate", {"valueInputOption": "RAW", "data": list(writes.values())})
        if sheet.details:
            sheet.post(":batchUpdate", {"requests": details_requests(main, everyone)})
        save_state(sheet.id, main.sheet_title, not_found,
                   {name: tab["properties"]["sheetId"] for name, tab in main.tabs.items() if tab})
        return {"title": main.sheet_title, "students": sum(1 for p in everyone if p["code"]),
                "not_signed_up": sum(1 for p in everyone if not p["code"]),
                "locked": sum(p["locked"] for p in everyone), "written": list(writes),
                "not_found": list(not_found)}


def sync_all(sessions=None):
    """sync() every Sheet in GOOGLE_SHEET_ID, each on its own: [(sheet id, its result or the exception)]. A failure is
    logged as an error (an alert) and the next Sheet is still synced. A failure is first retried once after
    RETRY_SECONDS, from a fresh read of the Sheet, and only a second failure is an alert: Google is sometimes briefly
    unavailable (a 503 alert on 2026-12-08). `sessions`: {sheet id: session} (tests)."""
    out = []
    for sheet_id in sheet_ids():
        for attempt in (1, 2):
            try:
                result = sync(Sheet(session=(sessions or {}).get(sheet_id), sheet_id=sheet_id))
                break
            except Exception as e:
                result = e
                if attempt == 1:
                    log.warning("Could not update the Google Sheet %s, trying again in %s seconds: %s",
                                sheet_id, RETRY_SECONDS, str(e)[:200])
                    time.sleep(RETRY_SECONDS)
                else:
                    log.exception("Could not update the Google Sheet %s", sheet_id)
        out.append((sheet_id, result))
    return out


# ---------------------------------------------------------------- "Unresolved" on the Students tab


def _state_file():
    return settings.DATA_DIR / "sheet_state.json"


def _read_state():
    import json
    try:
        return json.loads(_state_file().read_text())
    except (OSError, ValueError):
        return {}


def save_state(sheet_id, title, reasons, tabs):
    """What the last sync of a Sheet found: its title, the accounts it could not match to one row of Main ({code:
    why}), for the Students tab, and its two tabs' ids ({name: id}), to find them after a rename. A file, not the
    database: saving a student would start another sync."""
    import json
    data = _read_state()
    sheets = data.get("sheets", {})
    sheets[sheet_id] = {"title": title, "checked_at": datetime.now(SHOWN_IN).isoformat(), "unresolved": reasons,
                        "tabs": tabs}
    path = _state_file()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"sheets": sheets}))
    os.replace(tmp, path)


def _state(sheet_id):
    data = _read_state()
    if "sheets" not in data and "tabs" in data:   # the file from before several Sheets: the first Sheet's
        return data if sheet_id == (sheet_ids() or [None])[0] else {}
    return data.get("sheets", {}).get(sheet_id, {})


def unresolved():
    """{code: why} from the last sync of every Sheet in GOOGLE_SHEET_ID: unresolved if any Sheet could not match
    them, each Sheet named; {} when the Sheets are off or have never been synced."""
    if not enabled():
        return {}
    out = {}
    for sheet_id in sheet_ids():
        state = _state(sheet_id)
        title = state.get("title", "the Google Sheet")
        for code, why in state.get("unresolved", {}).items():
            out.setdefault(code, []).append(f"{title}: {why}")
    return {code: "; ".join(whys) for code, whys in out.items()}


# ---------------------------------------------------------------- when


_pending = threading.Lock()
_waiting = False


def soon():
    """sync() in a background thread DELAY_SECONDS from now; changes in the meantime go in the same sync."""
    global _waiting
    if not enabled():
        return
    with _pending:
        if _waiting:
            return
        _waiting = True
    timer = threading.Timer(DELAY_SECONDS, _run)
    timer.daemon = True
    timer.start()


def _run():
    global _waiting
    from django.db import connection
    with _pending:
        _waiting = False
    try:
        sync_all()   # logs each Sheet's failure itself
    except Exception:
        log.exception("Could not update the Google Sheets")
    finally:
        connection.close()


def changed(instance, using="default"):
    """A student's data changed (a signal in colleges/apps.py): sync soon, unless the change is in another database
    than the site's or the student is never sent."""
    if using != "default" or not enabled():
        return
    from colleges.models import Student
    if isinstance(instance, Student):
        cohort = instance.cohort
    else:
        cohort = Student.objects.filter(pk=getattr(instance, "student_id", None)).values_list("cohort", flat=True).first()
    if cohort not in NOT_SENT:
        soon()


# ---------------------------------------------------------------- setting up Main (once)


def setup_requests(main_meta, header):
    """(the batchUpdate requests that turn Main's RD US 6-20 into RD US 1-20, five columns more in the header's look;
    (first renamed column, the last, one past RD US 20)), or ([], None) when it is done already. Refuses any other
    header."""
    names = [h.strip() for h in header]
    if all(h in names for h in US_COLUMNS):
        return [], None
    if not any(h.startswith("RD US") for h in names):
        return _insert_requests(main_meta, names)
    if not all(h in names for h in OLD_US_COLUMNS) or any(f"RD US {i}" in names for i in range(2, 6)):
        missing = ", ".join(h for h in US_COLUMNS if h not in names)
        raise SheetError(f"Main has some RD US columns but not all of RD US 1-20 (missing: {missing}): fix the "
                         "header by hand")
    start = names.index(OLD_US_COLUMNS[0])
    if names[start:start + len(OLD_US_COLUMNS)] != OLD_US_COLUMNS:
        raise SheetError("Main's RD US 6-20 columns are not next to each other, in order")
    end = start + N_US   # one past RD US 20
    if any(h for h in names[start + len(OLD_US_COLUMNS):end]):
        raise SheetError(f"Main's columns {letter(start + len(OLD_US_COLUMNS))}-{letter(end - 1)} are not empty")
    sid = main_meta["properties"]["sheetId"]
    have = main_meta["properties"].get("gridProperties", {}).get("columnCount", 0)
    last_old = start + len(OLD_US_COLUMNS) - 1
    reqs = []
    if have < end:
        reqs.append({"appendDimension": {"sheetId": sid, "dimension": "COLUMNS", "length": end - have}})
    reqs.append({"copyPaste": {   # the header's look and the column's width, from RD US 20 (now RD US 15)
        "source": {"sheetId": sid, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": last_old,
                   "endColumnIndex": last_old + 1},
        "destination": {"sheetId": sid, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": last_old + 1,
                        "endColumnIndex": end},
        "pasteType": "PASTE_FORMAT"}})
    reqs.append({"updateCells": {"start": {"sheetId": sid, "rowIndex": 0, "columnIndex": start},
                                 "rows": [{"values": [{"userEnteredValue": {"stringValue": h}} for h in US_COLUMNS]}],
                                 "fields": "userEnteredValue"}})
    return reqs, (start, last_old, end)


def _insert_requests(main_meta, names):
    """The requests that insert RD US 1-20 right after RD Global 5 (Main with no RD US column yet), in its header's
    look: every column after it moves 20 to the right, with its comments. ((requests), (first, the anchor, one past
    RD US 20))."""
    if AFTER not in names:
        raise SheetError(f"Main has no RD US columns and no {AFTER!r} column to put them after: set its header by hand")
    sid = main_meta["properties"]["sheetId"]
    anchor = names.index(AFTER)
    start, end = anchor + 1, anchor + 1 + N_US
    reqs = [
        {"insertDimension": {"range": {"sheetId": sid, "dimension": "COLUMNS", "startIndex": start, "endIndex": end},
                             "inheritFromBefore": True}},
        {"copyPaste": {   # the header's look, from RD Global 5
            "source": {"sheetId": sid, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": anchor,
                       "endColumnIndex": anchor + 1},
            "destination": {"sheetId": sid, "startRowIndex": 0, "endRowIndex": 1, "startColumnIndex": start,
                            "endColumnIndex": end},
            "pasteType": "PASTE_FORMAT"}},
        {"updateCells": {"start": {"sheetId": sid, "rowIndex": 0, "columnIndex": start},
                         "rows": [{"values": [{"userEnteredValue": {"stringValue": h}} for h in US_COLUMNS]}],
                         "fields": "userEnteredValue"}},
    ]
    return reqs, (start, anchor, end)


def setup(sheet=None):
    """Give one Sheet's Main RD US 1-20: rename RD US 6-20 to RD US 1-15 and add RD US 16-20, or insert all 20 after
    RD Global 5. Returns what it did, as text."""
    sheet = sheet or Sheet()
    meta = sheet.get(fields="properties(title),sheets(properties(sheetId,title,gridProperties(rowCount,columnCount)))")
    title = meta.get("properties", {}).get("title", sheet.id)
    tabs = {s["properties"]["title"]: s for s in meta.get("sheets", [])}
    if MAIN not in tabs:
        raise SheetError(f"{title}: no tab named {MAIN!r}")
    header = (sheet.get(f"/values/{quoted(MAIN)}!1:1").get("values") or [[]])[0]
    reqs, columns = setup_requests(tabs[MAIN], header)
    if not reqs:
        return f"{title}: Main already has RD US 1-20: nothing to do."
    start, last_old, end = columns   # last_old: RD US 20 of the old layout, or RD Global 5
    inserted = "insertDimension" in reqs[0]
    widths = sheet.get(ranges=f"{quoted(MAIN)}!{letter(last_old)}1", includeGridData="true",
                       fields="sheets(data(columnMetadata(pixelSize)))")
    px = (widths["sheets"][0]["data"][0].get("columnMetadata") or [{}])[0].get("pixelSize")
    if px:   # the new columns as wide as the one they follow
        reqs.append({"updateDimensionProperties": {
            "range": {"sheetId": tabs[MAIN]["properties"]["sheetId"], "dimension": "COLUMNS",
                      "startIndex": last_old + 1, "endIndex": end},
            "properties": {"pixelSize": px}, "fields": "pixelSize"}})
    sheet.post(":batchUpdate", {"requests": reqs})
    if inserted:
        return f"{title}: RD US 1-20 added as {letter(start)}-{letter(end - 1)}, after {AFTER}."
    return (f"{title}: Main {letter(start)}-{letter(last_old)} renamed to RD US 1-15, "
            f"{letter(last_old + 1)}-{letter(end - 1)} added as RD US 16-20.")


def setup_all():
    """setup() every Sheet in GOOGLE_SHEET_ID: [text per Sheet]."""
    out = []
    for sheet_id in sheet_ids():
        try:
            out.append(setup(Sheet(sheet_id=sheet_id)))
        except SheetError as e:
            out.append(f"{sheet_id}: not set up: {e}")
    return out
