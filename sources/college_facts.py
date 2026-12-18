"""College facts for the "fit" engine (decision 73): imported from the first version's research, read by the checks.

Where they come from (the first version's files, `import_college_facts --from data/server_upload/facts`):
- data/db.sqlite3: each college's test policy, SAT 25th and 75th percentiles, DET minimum, recommended score and note,
  with the source of each value (its newest FieldHistory row: the college's site, its Common Data Set, IPEDS, UGS);
- data/ipeds/completions_cip6_2023_bachelors.json and CIPCode2020.csv: every major with bachelor's degrees awarded in
  2023 (first majors), named by its CIP title; the majors a college offers;
- data/programs/niche_program_rankings.json: Niche's national rank of each college's strongest programs;
- data/ipeds/single_sex_2020.json: IPEDS's flag for colleges that admit only women.
Safe to re-run: rows are updated, programs a source no longer lists are removed, nothing is duplicated.
"""

import csv
import json
import re
import sqlite3
from collections import defaultdict
from pathlib import Path

from django.db import transaction
from django.utils import timezone

from colleges.models import College, CollegeFacts, CollegeProgram
from sources import majors

FACT_FIELDS = ("test_policy", "sat_p25", "sat_p75", "det_minimum", "det_recommended", "det_note")
IPEDS_YEAR = 2023
SKIP_CIP = {99, -1, -2, -3}   # totals and "not applicable" in IPEDS


def paths(source):
    """The files of the first version, from its folder or its database file."""
    source = Path(source).expanduser()
    root = source.parent.parent if source.suffix == ".sqlite3" else source
    data = root / "data"
    return {"db": source if source.suffix == ".sqlite3" else data / "db.sqlite3",
            "completions": data / "ipeds" / f"completions_cip6_{IPEDS_YEAR}_bachelors.json",
            "cip": data / "ipeds" / "CIPCode2020.csv",
            "niche": data / "programs" / "niche_program_rankings.json",
            "single_sex": data / "ipeds" / "single_sex_2020.json"}


def cip_titles(csv_path):
    """{'11.0701': 'Computer Science'} from the NCES CIP 2020 file (", General" dropped)."""
    titles = {}
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            title = row["CIPTitle"].strip().rstrip(".")
            titles[row["CIPCode"].strip('="')] = re.sub(r",\s*General$", "", title)
    return titles


def cip_code(n):
    s = f"{int(n):06d}"
    return f"{s[:2]}.{s[2:]}"


def _results(path):
    data = json.loads(Path(path).read_text())
    return data["results"] if isinstance(data, dict) else data


def read_v3(p):
    """{unitid: {"facts": {field: value}, "raw": {field: {value, source, detail}}}} from the first version's
    database (read-only)."""
    db = sqlite3.connect(f"file:{p['db']}?mode=ro", uri=True)
    out = {}
    cols = ", ".join(FACT_FIELDS)
    for row in db.execute(f"select college_id, {cols} from colleges_collegeprofile"):
        out[row[0]] = {"facts": dict(zip(FACT_FIELDS, row[1:])), "raw": {}}
    for unitid, field, value, source, detail in db.execute(
            "select college_id, field, value, source, detail from colleges_fieldhistory where field in "
            f"({','.join('?' * len(FACT_FIELDS))}) order by created_at, id", FACT_FIELDS):
        if unitid in out:   # the newest row wins
            out[unitid]["raw"][field] = {"value": value, "source": source, "detail": detail}
    db.close()
    return out


def import_facts(source):
    """Import every file for the colleges on UGS's list. Returns counts."""
    p = paths(source)
    missing = [str(f) for f in p.values() if not f.exists()]
    if missing:
        raise FileNotFoundError(f"Not found: {', '.join(missing)}")
    now = timezone.now()
    ours = {c.unitid: c for c in College.objects.all()}
    v3 = read_v3(p)
    women = {r["unitid"]: bool(r.get("womenonly")) for r in _results(p["single_sex"])}
    titles = cip_titles(p["cip"])
    ipeds = defaultdict(dict)
    for r in _results(p["completions"]):
        code = r.get("cipcode_6digit")
        if r["unitid"] not in ours or code in SKIP_CIP or r.get("majornum") != 1:
            continue
        name = titles.get(cip_code(code), f"CIP {cip_code(code)}")
        item = ipeds[r["unitid"]].setdefault(name, {"cip": cip_code(code), "graduates": 0, "raw": []})
        item["graduates"] += int(r.get("awards_6digit") or 0)
        item["raw"].append(r)
    niche = defaultdict(list)
    for c in json.loads(p["niche"].read_text()):
        if int(c["unitid"]) in ours:
            niche[int(c["unitid"])].extend(c.get("programs") or [])

    counts = {"facts": 0, "ipeds": 0, "niche": 0, "removed": 0, "no_facts": []}
    with transaction.atomic():
        for unitid, college in ours.items():
            found = v3.get(unitid)
            if not found:
                counts["no_facts"].append(college.name)
            facts = (found or {}).get("facts", {})
            raw = dict((found or {}).get("raw", {}))
            if unitid in women:
                raw["women_only"] = {"value": women[unitid], "source": "ipeds", "detail": "IPEDS 2020: womenonly"}
            CollegeFacts.objects.update_or_create(college=college, defaults={
                **{f: facts.get(f) if facts.get(f) not in ("",) else None for f in FACT_FIELDS if f != "det_note"},
                "test_policy": facts.get("test_policy") or "", "det_note": facts.get("det_note") or "",
                "women_only": women.get(unitid), "raw": raw, "fetched_at": now,
                "source": f"First version's research ({p['db']}); IPEDS {IPEDS_YEAR} completions; Niche rankings"})
            counts["facts"] += 1
            for src, rows in (("ipeds", [
                    {"name": name, "cip_code": item["cip"], "graduates": item["graduates"], "raw": {"rows": item["raw"]},
                     "source_url": "https://educationdata.urban.org (IPEDS completions)"}
                    for name, item in ipeds[unitid].items()]),
                              ("niche", [{"name": x["name"][:200], "niche_rank": x.get("rank"),
                                          "niche_ranking": (x.get("ranking") or "")[:200],
                                          "source_url": (x.get("url") or "")[:300], "raw": x}
                                         for x in niche[unitid]])):
                names = set()
                for row in rows:
                    if row["name"] in names:
                        continue
                    names.add(row["name"])
                    CollegeProgram.objects.update_or_create(
                        college=college, source=src, name=row["name"],
                        defaults={**{k: v for k, v in row.items() if k != "name"}, "fetched_at": now})
                    counts[src] += 1
                stale = CollegeProgram.objects.filter(college=college, source=src).exclude(name__in=names)
                counts["removed"] += stale.count()
                stale.delete()
    return counts


# ---------------------------------------------------------------- what the checks read

def facts_by_college():
    """{unitid: CollegeFacts}."""
    return {f.college_id: f for f in CollegeFacts.objects.all()}


def offered(programs=None):
    """{unitid: {"nodes": {graph node: [program names]}, "ranks": {graph node: best Niche rank}}}: the majors each
    college offers (IPEDS and Niche names placed on the majors graph; names that fit no node are left out)."""
    programs = programs if programs is not None else CollegeProgram.objects.all()
    out = defaultdict(lambda: {"nodes": defaultdict(list), "ranks": {}})
    for p in programs:
        n = majors.node(p.name)
        if n is None:
            continue
        entry = out[p.college_id]
        entry["nodes"][n].append(p.name)
        if p.source == "niche" and p.niche_rank:
            entry["ranks"][n] = min(p.niche_rank, entry["ranks"].get(n, p.niche_rank))
    return out
