"""The rules of the "fit" engine the team can edit (decision 73), as JSON files in data/ (settings.MATCHING_RULES_DIR):

- applicant_strength.json: the points of each input, the strength levels, the limits, and the academic level's
  Ukrainian "excellent" rule (sources/strength.py, sources/academic_level.py);
- matching_groups.json: the closeness of a similar major and the college tiers (sources/college_checks.py; the tiers
  are shown to counselors only), and the fit: its points, the weights of the majors, the SAT part
  (sources/ai_match_fit.py);
- international_olympiads.json: the olympiads where a member of Ukraine's team counts as international.

A file that is missing uses the defaults below; `python manage.py match_fit --write-rules` writes them to data/ for
the team to edit. data/ is not in git: copy the files to the server with the database (docs/deploy.md).
"""

import copy
import hashlib
import json
import logging

from django.conf import settings

log = logging.getLogger(__name__)

DEFAULTS = {
    "applicant_strength": {
        "points": {
            "transcript": {"excellent_academically": 4, "solid_academically": 2, "weak_academically": 0},
            "sat": [{"from": 1500, "points": 3}, {"from": 1400, "points": 2}],
            "det": [{"from": 135, "points": 2}, {"from": 130, "points": 1}],
            "achievement": {"international": 3, "national": 2, "regional": 0},
        },
        "_points": "A score below the last 'from', or none, is 0 points; a missing score never subtracts.",
        "english_curricula": ["ap", "ib", "alevels"],
        "_english_curricula": "School systems taught in English (US high school, IB, A-levels): with no DET score, "
                              "the DET is left out of the points and of the maximum.",
        "strong_from_percent": 65,
        "weak_up_to_percent": 25,
        "never_below": {"excellent_academically": "medium"},
        "never_above": {"weak_academically": "medium"},
        "overall_excellent": {"curricula": ["no"], "transcript": "solid_academically", "sat_from": 1500,
                              "det_from": 135, "achievement_level": "international",
                              "achievement_kinds": ["olympiad", "research"]},
        "_overall_excellent": "A Ukrainian-curriculum transcript is never excellent (the team's rule) and earns at most "
                              "the solid points; the student is still excellent academically overall with a solid "
                              "transcript, the SAT and the DET at these scores, and an international olympiad or "
                              "research program (Mykhailo, 2026-10-30). The overall level sets the limits below.",
    },
    "matching_groups": {
        "tiers": [{"tier": 1, "sat_p75_from": 1540}, {"tier": 2, "sat_p75_from": 1500},
                  {"tier": 3, "sat_p75_from": 0}],
        "tier_without_sat": 3,
        "tier_of_college": {},
        "_tier_of_college": "{unitid: tier} for a college whose tier the team sets by hand",
        "close_major_from": 0.6,
        "fit": {
            "points": {"major": 3, "vibe": 4, "sat": 3},
            "_points": "The fit out of 10 (Mykhailo, 2026-10-30): majors 3 points and vibe 4 (rated by Claude on "
                       "detailed rubrics), SAT 3 (in code); at a test-blind college the SAT does not count and the "
                       "other two are scaled to 10",
            "major_weights": {"1": [1.0], "2": [0.7, 0.3], "3": [0.6, 0.25, 0.15]},
            "_major_weights": "How much each of the student's majors counts, in their order",
            "sat": {"at_p25": 50, "below_p25_per_point": 0.5, "above_p75_free": 30,
                    "above_p75_per_point": 0.25, "above_p75_floor": 60},
            "_sat": "The SAT part, 0-100% of its points: 100 at or above the college's 75th percentile, at_p25 at its "
                    "25th, a straight line in between; below the 25th, minus below_p25_per_point a point (0 at 100 "
                    "points below); more than above_p75_free points above the 75th, minus above_p75_per_point a "
                    "point, down to above_p75_floor. Counted only where the student sends the SAT by UGS's advice "
                    "(1500+: everywhere but test-blind colleges; 1400-1499: where it is required or the college's "
                    "median is at or below the score; else nowhere); elsewhere the other parts are scaled to 10",
        },
        "weaker_fit_up_to": 4,
    },
    "international_olympiads": [
        {"name": "International Mathematical Olympiad", "aliases": ["IMO"]},
        {"name": "International Olympiad in Informatics", "aliases": ["IOI"]},
        {"name": "International Physics Olympiad", "aliases": ["IPhO"]},
        {"name": "International Chemistry Olympiad", "aliases": ["IChO"]},
        {"name": "International Biology Olympiad", "aliases": ["IBO"]},
        {"name": "International Astronomy Olympiad", "aliases": ["IAO", "IOAA",
                                                                 "International Olympiad on Astronomy and Astrophysics"]},
        {"name": "International Geography Olympiad", "aliases": ["IGeO", "iGeo"]},
        {"name": "International Linguistics Olympiad", "aliases": ["IOL"]},
        {"name": "International Junior Science Olympiad", "aliases": ["IJSO"]},
        {"name": "European Girls' Mathematical Olympiad", "aliases": ["EGMO"]},
    ],
}


def path(name):
    return settings.MATCHING_RULES_DIR / f"{name}.json"


def load(name):
    """The rules in data/<name>.json, or the defaults when the file is missing or unreadable."""
    p = path(name)
    if p.exists():
        try:
            return json.loads(p.read_text())
        except ValueError:
            log.error("%s is not valid JSON: using the defaults", p)
    return copy.deepcopy(DEFAULTS[name])


def write_defaults():
    """Write each missing rules file with its defaults. Returns the paths written (existing files are kept)."""
    written = []
    for name, value in DEFAULTS.items():
        p = path(name)
        if not p.exists():
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
            written.append(p)
    return written


def fingerprint():
    """Changes when any of the rules changes: part of the fit engine's input hash."""
    text = json.dumps({name: load(name) for name in DEFAULTS}, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:16]
