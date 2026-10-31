"""Everything about the college data: the list of colleges, each college's profile (what the AI is told: the vibe
and UGS's results), and UGS's past admissions results.

- The college list: the team's CSV (column "College") matched to IPEDS UNITIDs (import_colleges).
- Profile values: written with set_field(), which keeps a FieldHistory row for each value and never overwrites a value
  someone edited by hand on the dashboard.
- The vibe: what the college looks for in a student, written by Claude acting as its director of admissions
  (generate_college_answers).
- UGS's results: how many UGS students went to each college per year (import_ugs_history). The sheet "General" has
  one row per college and one column per year; the whole table is stored as a SourceRecord (also colleges that are not
  on our list) and each of our colleges gets `ugs_admits` ({year: students}). The AI is told these numbers for every
  college, and for a college a student types in when the sheet has it.
"""

import csv
import difflib
import json
import re
import time
from decimal import Decimal
from pathlib import Path

import openpyxl
import requests
from django.conf import settings
from django.db import transaction

from colleges.models import CollegeProfile, FieldHistory


# ---------------------------------------------------------------- the college list and IPEDS names

OVERRIDES_FILE = "college_name_overrides.json"
# In data/ (not in git), optional, for names in your list that do not match IPEDS:
#   {"names": {"MIT": "Massachusetts Institute of Technology", ...},   list name -> exact IPEDS name
#    "states": {"Trinity College": "CT", ...}}                         IPEDS name shared by several -> its state


def overrides():
    """(names, states) from data/college_name_overrides.json; empty without the file."""
    import json

    from django.conf import settings

    path = settings.DATA_DIR / OVERRIDES_FILE
    if not path.exists():
        return {}, {}
    data = json.loads(path.read_text())
    return data.get("names", {}), data.get("states", {})


def read_team_list(path):
    """The college names in the team's CSV (column "College"; other columns are ignored)."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            name = (row.get("College") or "").strip()
            if name:
                yield {"list_name": name}


def _list_norm(name):
    name = name.lower().replace("&", "and")
    name = re.sub(r"[^a-z0-9 ]", " ", name)
    return re.sub(r"\s+", " ", name).strip()


def match_unitid(list_name, directory):
    """Return (directory_row, how) for a team-list name, or (None, reason)."""
    names, states = overrides()
    target = names.get(list_name, list_name)
    state = states.get(target)
    candidates = [r for r in directory if not state or r.get("state_abbr") == state]
    exact = [r for r in candidates if _list_norm(r["inst_name"]) == _list_norm(target)]
    if len(exact) == 1:
        return exact[0], "exact"
    if len(exact) > 1:
        return None, f"ambiguous: {len(exact)} institutions named {target!r}"
    names = {_list_norm(r["inst_name"]): r for r in candidates}
    close = difflib.get_close_matches(_list_norm(target), names.keys(), n=1, cutoff=0.85)
    if close:
        return names[close[0]], f"fuzzy ({close[0]})"
    return None, "no match"


IPEDS_URL = "https://educationdata.urban.org/api/v1/college-university/ipeds"


def _get(url, params=None, retries=4):
    for attempt in range(retries):
        try:
            resp = requests.get(url, params=params, timeout=120)
        except (requests.Timeout, requests.ConnectionError):
            # The API is occasionally slow; back off and retry.
            if attempt == retries - 1:
                raise
            time.sleep(5 * (attempt + 1))
            continue
        if resp.status_code == 200:
            return resp.json()
        if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries - 1:
            time.sleep(2 * (attempt + 1))
            continue
        resp.raise_for_status()


def fetch_all(url, params=None):
    """Follow the API's pagination and return all result rows."""
    rows = []
    data = _get(url, params)
    rows.extend(data["results"])
    while data.get("next"):
        data = _get(data["next"])
        rows.extend(data["results"])
    return rows


def fetch_directory(year=2024):
    """All 4-year public and private nonprofit institutions (for name matching).

    Cached in data/ipeds/ because the full list is slow to download.
    """
    cache = settings.DATA_DIR / "ipeds" / f"directory_{year}.json"
    if cache.exists():
        return json.loads(cache.read_text())
    rows = []
    for sector in (1, 2):
        rows.extend(fetch_all(f"{IPEDS_URL}/directory/{year}/", {"sector": sector}))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(rows))
    return rows


# ---------------------------------------------------------------- profile values, with their history

def get_profile(college):
    profile, _ = CollegeProfile.objects.get_or_create(college=college)
    return profile


def latest_sources(college_ids=None):
    """{(unitid, field): FieldHistory} for the newest history row of each field."""
    qs = FieldHistory.objects.order_by("college_id", "field", "-created_at", "-id")
    if college_ids is not None:
        qs = qs.filter(college_id__in=college_ids)
    out = {}
    for h in qs:
        out.setdefault((h.college_id, h.field), h)
    return out


def is_manual(college, field):
    last = FieldHistory.objects.filter(college=college, field=field).order_by("-created_at", "-id").first()
    return bool(last and last.source == FieldHistory.SOURCE_MANUAL)


def _same(a, b):
    if isinstance(a, Decimal) or isinstance(b, Decimal):
        try:
            return Decimal(str(a)) == Decimal(str(b))
        except Exception:
            return False
    return a == b


@transaction.atomic
def set_field(college, field, value, source, detail="", user="", force=False):
    """Set one profile field. Returns True if written, False if skipped.

    Skipped when the current value was entered by hand and force is False, or
    when the value and source are unchanged.
    """
    profile = get_profile(college)
    if source != FieldHistory.SOURCE_MANUAL and not force and is_manual(college, field):
        return False
    if value is None and CollegeProfile._meta.get_field(field).get_internal_type() in ("CharField", "TextField"):
        value = ""
    last = FieldHistory.objects.filter(college=college, field=field).order_by("-created_at", "-id").first()
    if _same(getattr(profile, field), value) and last and last.source == source and last.detail == detail:
        return False
    setattr(profile, field, value)
    profile.save(update_fields=[field, "updated_at"])
    FieldHistory.objects.create(
        college=college, field=field, value="" if value is None else str(value),
        source=source, detail=detail[:2000], user=user,
    )
    return True


# ---------------------------------------------------------------- the vibe

# Names that read better in a prompt than the IPEDS name.
DISPLAY_NAMES = {
    190150: "Columbia University (Columbia College and Columbia Engineering)",
    221519: "Sewanee: The University of the South",
    160755: "Tulane University",
    130590: "Trinity College (Hartford, Connecticut)",
}

VIBE_PROMPT = (
    "You are director of undergraduate admissions at {name}. What are the key traits of a student we are looking to "
    "admit? Make an informed response by considering everything you know about the university. Limit the response to "
    "100 words or less."
)
VIBE_SCHEMA = {"type": "object", "properties": {"vibe": {"type": "string", "description": "100 words or less"}},
               "required": ["vibe"], "additionalProperties": False}


def display_name(college):
    return DISPLAY_NAMES.get(college.unitid, college.name)


def vibe_prompt(college):
    return VIBE_PROMPT.format(name=display_name(college))


# ---------------------------------------------------------------- UGS's admissions results

NAMES_FILE = "ugs_history_names.json"   # in data/: {"names": {sheet name: unitid}} for names that need it
RECORD_ID = "admissions_results"   # one SourceRecord, replaced by each import


def read_results(path):
    """(years, {name in the sheet: {year: students}}) from the sheet "General"."""
    rows = list(openpyxl.load_workbook(Path(path), read_only=True, data_only=True)["General"].iter_rows(values_only=True))
    header = rows[0]
    cols = {int(h): i for i, h in enumerate(header) if isinstance(h, int) or (isinstance(h, str) and h.isdigit())}
    years = sorted(cols)
    table = {}
    for row in rows[1:]:
        name = str(row[0] or "").strip()
        if name:
            table[name] = {str(y): int(row[cols[y]] or 0) for y in years}
    return years, table


def norm(name):
    return re.sub(r"[^a-z0-9]+", " ", name.lower().replace("&", "and").replace("*", "")).replace(" the ", " ").strip()


def name_map(sheet_names):
    """{sheet name: unitid} for the colleges on our list: from data/ugs_history_names.json when the file has the name,
    otherwise by matching the name to a college's name or its name in the college list (case and punctuation ignored).
    Names that match nothing are not on our list (or need a line in the file)."""
    from django.conf import settings

    from colleges.models import College

    path = settings.DATA_DIR / NAMES_FILE
    given = json.loads(path.read_text()).get("names", {}) if path.exists() else {}
    known = {}
    for c in College.objects.all():
        for n in (c.name, c.list_name):
            if n:
                known.setdefault(norm(n), c.unitid)
    ids = set(known.values())
    return {n: given[n] if given.get(n) in ids else known[norm(n)]
            for n in sheet_names if given.get(n) in ids or norm(n) in known}


def stored_table():
    """The last imported results: {"file", "years", "colleges": {name: {year: n}}, "unitids": {name: unitid}}."""
    from colleges.models import SourceRecord

    rec = SourceRecord.objects.filter(source="ugs", external_id=RECORD_ID).first()
    return rec.raw_json if rec else None


def _short(name):
    return " ".join(w for w in norm(name).split() if w not in ("university", "college", "of", "the"))


def match_name(typed, names):
    """The one name in `names` that a college name typed by a student means: the same name with case and punctuation
    ignored, or else the only one that is the same without "University", "College", "of" and "the" ("Rice" = "Rice
    University", "Oxford" = "University of Oxford"). None when nothing (or more than one) matches."""
    if not typed or not norm(typed):
        return None
    exact = [n for n in names if norm(n) == norm(typed)]
    if exact:
        return exact[0]
    close = [n for n in names if _short(n) and _short(n) == _short(typed)]
    return close[0] if len(close) == 1 else None


def admits_for_name(name):
    """{year: students} for a college name typed by a student, from the sheet's row with that name (match_name);
    None when the sheet has no such row."""
    stored = stored_table()
    if not stored:
        return None
    found = match_name(name, stored["colleges"])
    return stored["colleges"][found] if found else None
