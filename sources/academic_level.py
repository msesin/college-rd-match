"""The academic level (excellent / solid / weak academically), decided in code (decision 73), in two steps.

1. The transcript (decide()), from the form's grades, following the team's rule (decision 73) to the
   letter, with the grades of the two most recent school years, leaving out PE, art, music, labour/technology and
   Defence of Ukraine. It gives the transcript's points (sources/strength.py).
2. The overall level (overall()): the transcript's level, except that a student of the Ukrainian curriculum, whose
   transcript is never excellent, is excellent academically overall with a solid transcript, the SAT 1500+, the DET
   135+ and an international olympiad or research program (Mykhailo, 2026-10-30; data/applicant_strength.json
   "overall_excellent"). The overall level is the one shown and used by the limits and the AI.

The transcript rule:
- Ukrainian curriculum: weak with an 8 or lower, 9s in three or more subjects, or a 9 in a subject of the majors the
  student wants; solid otherwise (every grade 10 or higher, or at most two 9s outside the majors); never excellent.
- IB: the total of the six subjects of the latest year plus Core (TOK/EE, a bonus of 0-3) decides: 42+ excellent (with
  a higher-level course in the area of their majors), 36-41 solid, below 36 weak; an HL grade of 4 or lower is weak.
- A-levels: more A* than A and nothing below A (with a subject in the area of their majors) excellent; at most one B
  solid; two Bs, or a C or lower, weak.
- US high school: with AP or IB courses, a weighted GPA close to 5.0 (4.7+ of 5.0; estimated from the course grades
  when the form has none: AP/IB +1, Honors +0.5) with A or A- in every advanced course (one in the area of their
  majors) excellent, an unweighted GPA of 3.3+ solid, below it weak; without them,
  3.5+ solid, below it weak; C or lower in an advanced course, weak.
- Anything the rule cannot decide (no grades, another school system, grades on another scale): solid, "not decided by
  the rule".
Not checked in code, so not used: AP exam scores (not asked in the form), whether the school offers AP, IB or A-levels
the student did not take, and advanced courses only in a field far from the majors.
"""

import re

from sources import majors, matching_rules
from sources.transcripts import IB_CORE, course_level, grade_parts, us_points

EXCELLENT, SOLID, WEAK = "excellent_academically", "solid_academically", "weak_academically"
NOT_DECIDED = "not decided by the rule"

IB_EXCELLENT, IB_SOLID, IB_HL_WEAK = 42, 36, 4
US_EXCELLENT_WEIGHTED = 4.7   # of 5.0: "a weighted GPA close to 5.0"
US_SOLID_ADVANCED, US_SOLID = 3.3, 3.5
US_A_MINUS = 3.7              # A or A- in every advanced course
US_C = 2.3                    # C+ or lower: "Cs or equivalent"

LEFT_OUT = re.compile(r"physical (education|culture)|^pe\b|\bp\.e\.|^(fine |visual |studio )?arts?\b|\bmusic|"
                      r"labou?r|^technolog|technologies|defen[cs]e of ukraine|\bdrawing\b", re.I)
KEEP = re.compile(r"informat|comput|history|language", re.I)   # "Art history", "Information technology"


def left_out(subject):
    return bool(LEFT_OUT.search(subject or "")) and not KEEP.search(subject or "")


def _grades(value):
    """The grades that count for one subject in one year: the year grade if given, otherwise every term's grade."""
    parts = grade_parts(value)
    if parts.get("year") not in (None, ""):
        return [parts["year"]]
    return [g for k, g in parts.items() if k != "year" and g not in (None, "")]


def _int(grade):
    try:
        return int(str(grade).strip())
    except ValueError:
        return None


def major_groups(student):
    """The school-subject groups of the student's majors (math, physics...), and the majors that fit no node."""
    groups, unmatched = set(), []
    for m in (student.major_1, student.major_2, student.major_3):
        if not (m or "").strip():
            continue
        found = majors.relevant_subjects(m)
        groups.update(found) if found else unmatched.append(m.strip())
    return groups, unmatched


def _in_area(subject, groups):
    return majors.subject_group(re.sub(r"\b(HL|SL)\b", "", subject)) in groups


def _names(items):
    items = list(dict.fromkeys(items))
    return ", ".join(items[:-1]) + f" and {items[-1]}" if len(items) > 1 else (items[0] if items else "")


def decide(student):
    """The transcript's level: (level, reason for counselors)."""
    years = [g for g in (student.subject_grades or {}, student.subject_grades_prev or {}) if g]
    if not years:
        return SOLID, f"No grades given: {NOT_DECIDED}."
    groups, unmatched = major_groups(student)
    curriculum = student.curriculum or "no"
    if curriculum == "no":
        return _ukrainian(years, groups)
    if curriculum == "ib":
        return _ib(years, groups, unmatched)
    if curriculum == "alevels":
        return _alevels(years, groups, unmatched)
    if curriculum == "ap":
        return _us(student, years, groups, unmatched)
    return SOLID, f"Another school system: {NOT_DECIDED}."


def _ukrainian(years, groups):
    by_subject = {}
    for grades in years:
        for subject, value in grades.items():
            if left_out(subject):
                continue
            numbers = [_int(g) for g in _grades(value)]
            if any(n is None or not 1 <= n <= 12 for n in numbers):
                return SOLID, f"Grades that are not on the 1-12 scale ({subject}): {NOT_DECIDED}."
            by_subject.setdefault(subject, []).extend(numbers)
    if not any(by_subject.values()):
        return SOLID, f"No grades that count: {NOT_DECIDED}."
    low = [s for s, ns in by_subject.items() if min(ns, default=12) <= 8]
    nines = [s for s, ns in by_subject.items() if 9 in ns]
    in_majors = [s for s in nines if _in_area(s, groups)]
    if low:
        return WEAK, f"Ukrainian transcript with 8 or lower in {_names(low)} in the two most recent years."
    if in_majors:
        return WEAK, f"A 9 in {_names(in_majors)}, a subject of the majors the student wants."
    if len(nines) >= 3:
        return WEAK, f"9s in {len(nines)} subjects ({_names(nines)})."
    if nines:
        return SOLID, f"Ukrainian transcript: 9s only in {_names(nines)}, outside the majors the student wants."
    return SOLID, "Ukrainian transcript with every grade 10 or higher."


def overall(student, level, reason, achievement_levels=()):
    """(the overall academic level, its reason): the transcript's level (decide()), or excellent for a student of a
    curriculum whose transcript cannot be excellent (the Ukrainian one) with a solid transcript, the SAT and DET
    scores and an international olympiad or research program (achievement_levels: [(kind, level)], as decided by
    sources/achievements.py)."""
    rule = matching_rules.load("applicant_strength").get("overall_excellent") or {}
    if not rule or (student.curriculum or "no") not in rule["curricula"] or level != rule["transcript"]:
        return level, reason
    top = [k for k, lv in achievement_levels or () if lv == rule["achievement_level"] and k in rule["achievement_kinds"]]
    checks = ((f"SAT {rule['sat_from']}+", (student.sat_score or 0) >= rule["sat_from"]),
              (f"DET {rule['det_from']}+", (student.det_score or 0) >= rule["det_from"]),
              ("an international olympiad or research program", bool(top)))
    if all(ok for _, ok in checks):
        return EXCELLENT, (f"{reason} Excellent academically overall: SAT {student.sat_score}, DET "
                           f"{student.det_score} and an international {top[0]} (the transcript itself counts as "
                           "solid).")
    return level, f"{reason} Excellent overall would need {_names([x for x, ok in checks if not ok])}."


def _ib(years, groups, unmatched):
    latest = years[0]
    core = next((v for s, v in latest.items() if s.strip().lower() == IB_CORE), None)
    subjects = {s: v for s, v in latest.items() if s.strip().lower() != IB_CORE and not left_out(s)}
    scores = {s: [_int(g) for g in _grades(v)] for s, v in subjects.items()}
    if len(scores) != 6 or any(not ns or any(n is None or not 1 <= n <= 7 for n in ns) for ns in scores.values()):
        return SOLID, f"IB grades that are not six subjects on the 1-7 scale: {NOT_DECIDED}."
    hl = lambda s, v: "HL" in f"{s} {course_level(v)}".upper().split() or "HIGHER" in course_level(v).upper()
    weak_hl = [s for grades in years for s, v in grades.items() if hl(s, v) and s.strip().lower() != IB_CORE
               and any((_int(g) or 7) <= IB_HL_WEAK for g in _grades(v))]
    if weak_hl:
        return WEAK, f"IB grade of {IB_HL_WEAK} or lower in a higher-level course ({_names(weak_hl)})."
    core_points = _int(_grades(core)[0]) if core is not None and _grades(core) else 0
    total = sum(round(sum(ns) / len(ns)) for ns in scores.values()) + max(0, min(3, core_points or 0))
    if total < IB_SOLID:
        return WEAK, f"IB total {total} of 45 (below {IB_SOLID})."
    if total < IB_EXCELLENT:
        return SOLID, f"IB total {total} of 45 (36-41)."
    area = [s for s, v in subjects.items() if hl(s, v) and _in_area(s, groups)]
    if area or (unmatched and not groups):
        why = f"higher level in {_names(area)}" if area else "the majors could not be matched to school subjects"
        return EXCELLENT, f"IB total {total} of 45 (Core counted as a bonus; {why})."
    return SOLID, f"IB total {total} of 45, but no higher-level course in the area of the majors the student wants."


def _alevels(years, groups, unmatched):
    latest = {s: v for s, v in years[0].items() if not left_out(s)}
    letters = {s: [str(g).strip().upper().replace(" ", "") for g in _grades(v)] for s, v in latest.items()}
    known = {"A*", "A", "B", "C", "D", "E", "U"}
    if not letters or any(not gs or any(g not in known for g in gs) for gs in letters.values()):
        return SOLID, f"A-level grades that are not A*-U: {NOT_DECIDED}."
    every = [g for gs in letters.values() for g in gs]
    low = [s for s, gs in letters.items() if any(g in ("C", "D", "E", "U") for g in gs)]
    if low:
        return WEAK, f"A-levels with C or lower in {_names(low)}."
    bs = every.count("B")
    if bs >= 2:
        return WEAK, f"A-levels with {bs} Bs."
    if bs == 1:
        return SOLID, "A-levels with one B."
    stars, as_ = every.count("A*"), every.count("A")
    area = [s for s in letters if _in_area(s, groups)]
    if stars > as_ and (area or (unmatched and not groups)):
        return EXCELLENT, f"A-levels: {stars} A* and {as_} A, nothing below A."
    return SOLID, f"A-levels: {stars} A* and {as_} A" + ("" if stars > as_ else " (not more A* than A)") + \
        ("" if area or stars <= as_ else ", but none in the area of the majors the student wants") + "."


def estimate_weighted(years):
    """A weighted GPA on 5.0 from the course grades of both years, when the student gives none: each grade's 4.0
    points plus 1.0 for an AP or IB course and 0.5 for Honors (the usual US weighting), left-out subjects aside; None
    if no grade can be read."""
    points = []
    for grades in years:
        for s, v in grades.items():
            if left_out(s):
                continue
            text = f"{s} {course_level(v)}".upper()
            bonus = 1.0 if re.search(r"\bAP\b|\bIB\b|\bHL\b", text) else 0.5 if "HONORS" in text else 0.0
            points += [min(5.0, p + bonus) for p in (us_points(g) for g in _grades(v)) if p is not None]
    return round(sum(points) / len(points), 2) if points else None


def _us(student, years, groups, unmatched):
    advanced = {}
    for grades in years:
        for s, v in grades.items():
            if left_out(s):
                continue
            text = f"{s} {course_level(v)}".upper()
            if re.search(r"\bAP\b|\bIB\b|\bHL\b", text):
                advanced.setdefault(s, []).extend(us_points(g) for g in _grades(v))
    low = [s for s, ps in advanced.items() if any(p is not None and p <= US_C for p in ps)]
    if low:
        return WEAK, f"C or lower in an advanced course ({_names(low)})."
    if student.gpa is None:
        return SOLID, f"No unweighted GPA: {NOT_DECIDED}."
    gpa = float(student.gpa)
    if not advanced:
        if gpa < US_SOLID:
            return WEAK, f"US GPA {gpa:.2f} without AP or IB courses (below {US_SOLID})."
        return SOLID, f"US GPA {gpa:.2f} without AP or IB courses."
    if gpa < US_SOLID_ADVANCED:
        return WEAK, f"US GPA {gpa:.2f} with AP or IB courses (below {US_SOLID_ADVANCED})."
    weighted = float(student.gpa_weighted) if student.gpa_weighted is not None else None
    out_of = float(student.gpa_weighted_scale) if student.gpa_weighted_scale else None
    estimated = ""
    if weighted is None:   # not given: estimated from the course grades, at most the unweighted GPA + the AP bonus
        weighted = min(estimate_weighted(years) or 0, gpa + 1.0)
        out_of, estimated = 5.0, " (estimated from the course grades)"
    all_a = all(p is not None and p >= US_A_MINUS for ps in advanced.values() for p in ps)
    area = [s for s in advanced if _in_area(s, groups)] or (unmatched and not groups)
    if weighted and out_of == 5.0 and weighted >= US_EXCELLENT_WEIGHTED and all_a and area:
        return EXCELLENT, (f"Weighted GPA {weighted:.2f} of 5.0{estimated} with A or A- in every advanced course "
                           f"({len(advanced)} AP or IB courses).")
    return SOLID, (f"US GPA {gpa:.2f} with AP or IB courses (excellent needs a weighted GPA of "
                   f"{US_EXCELLENT_WEIGHTED}+ of 5.0 and A or A- in every advanced course; AP exam scores are not in "
                   "the form).")
