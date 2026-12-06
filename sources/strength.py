"""The applicant strength (strong / medium / weak), in code (decision 73): it sets the groups and the quotas of the fit
engine's "Consider these".

Points from four inputs (data/applicant_strength.json; the team edits them):
    transcript (its level, sources/academic_level.decide; a Ukrainian one is never excellent): excellent 4 | solid 2 |
        weak 0
    SAT: 1500 or higher 3 | 1400-1499 2 | below 1400 or none 0
    DET: 135 or higher 2 | 130 1 | 125 or lower, or none 0
    achievement (the best one, sources/achievements.py): international 3 | national 2 | regional or lower 0
A missing score counts 0; it never subtracts. A student of an English curriculum (US high school, IB, A-levels) with no
DET score needs none: the DET is left out of their points and of the maximum (10 instead of 12). Strength = points /
maximum: strong 65% or more, weak 25% or less, medium in between. Whatever the points, excellent academics overall
(academic_level.overall: also a Ukrainian student with a solid transcript, SAT 1500+, DET 135+ and an international
olympiad or research program) is never below medium, and weak academics never above medium. Counselors can
override whether the DET is left out and the achievement level (who and when are kept).
"""

import hashlib
import json

from django.utils import timezone

from colleges.models import ApplicantProfile
from sources import academic_level, achievements, matching_rules

STRENGTHS = ("weak", "medium", "strong")
LEVEL_WORD = {"excellent_academically": "excellent", "solid_academically": "solid", "weak_academically": "weak"}


def _tiered(score, tiers):
    return next((t["points"] for t in tiers if score is not None and score >= t["from"]), 0)


def compute(student, items=None, overrides=None, rules=None):
    """Everything the profile holds, from the answers, the achievements (items: Haiku's list, or None if not read)
    and counselors' overrides. Saves nothing."""
    rules = rules or matching_rules.load("applicant_strength")
    pts = rules["points"]
    overrides = overrides or {}
    olympiads = matching_rules.load("international_olympiads")
    levels = [(i["kind"], achievements.level_of(i, olympiads)[0]) for i in items or []]
    transcript, transcript_reason = academic_level.decide(student)
    level, level_reason = academic_level.overall(student, transcript, transcript_reason, levels)

    ach_level, ach_item, ach_why = achievements.best(items, olympiads)
    if items is None and achievements.has_text(student):
        ach_why = "not read yet"
    ach_by = ""
    if (overrides.get("achievement_level") or {}).get("value") in achievements.LEVELS:
        o = overrides["achievement_level"]
        ach_level, ach_why, ach_by = o["value"], f"set by {o.get('by') or 'a counselor'}", o.get("by", "")
    exempt = (student.curriculum in rules["english_curricula"]) and not student.det_score
    if (overrides.get("det_exempt") or {}).get("value") in (True, False):
        exempt = overrides["det_exempt"]["value"]

    points = {"transcript": pts["transcript"].get(transcript, 0), "sat": _tiered(student.sat_score, pts["sat"]),
              "det": None if exempt else _tiered(student.det_score, pts["det"]),
              "achievement": pts["achievement"].get(ach_level, 0)}
    top = {"transcript": max(pts["transcript"].values()), "sat": max(t["points"] for t in pts["sat"]),
           "det": max(t["points"] for t in pts["det"]), "achievement": max(pts["achievement"].values())}
    maximum = sum(v for k, v in top.items() if not (k == "det" and exempt))
    total = sum(v for v in points.values() if v is not None)
    percent = round(100 * total / maximum, 1) if maximum else 0
    strength = "strong" if percent >= rules["strong_from_percent"] else \
        "weak" if percent <= rules["weak_up_to_percent"] else "medium"
    by_points = strength
    floor, ceiling = rules.get("never_below", {}).get(level), rules.get("never_above", {}).get(level)
    if floor and STRENGTHS.index(strength) < STRENGTHS.index(floor):
        strength = floor
    if ceiling and STRENGTHS.index(strength) > STRENGTHS.index(ceiling):
        strength = ceiling

    parts = [f"transcript {points['transcript']} ({LEVEL_WORD[transcript]})",
             f"SAT {student.sat_score or 'none'}: {points['sat']}",
             "DET left out (English curriculum)" if exempt else f"DET {student.det_score or 'none'}: {points['det']}",
             f"achievement {ach_level}: {points['achievement']}"
             + (f" ({ach_item['result'] + ', ' if ach_item and ach_item['result'] else ''}{ach_item['name']})"
                if ach_item and not ach_by else f" ({ach_why})")]
    reason = f"{total} of {maximum} points ({percent:g}%): {'; '.join(parts)}."
    if strength != by_points:
        reason += f" {by_points.capitalize()} by points; {LEVEL_WORD[level]} academics make it {strength}."
    return {"academic_level": level, "academic_reason": level_reason, "det_exempt": exempt,
            "points": {**points, "total": total, "maximum": maximum, "percent": percent,
                       "achievement_level": ach_level, "achievement_why": ach_why, "transcript_level": transcript},
            "strength": strength, "strength_reason": reason}


def profile(student):
    """The student's ApplicantProfile (created empty if missing; not saved until refresh())."""
    try:
        return student.applicant
    except ApplicantProfile.DoesNotExist:
        return ApplicantProfile(student=student)


def _hash(student, items, overrides):
    fields = ("curriculum", "subject_grades", "subject_grades_prev", "gpa", "gpa_weighted", "gpa_weighted_scale",
              "major_1", "major_2", "major_3", "sat_score", "det_score", "academic_note", "activities",
              "work_experience")
    data = {f: getattr(student, f) for f in fields}
    return hashlib.sha256(json.dumps([data, items, overrides, matching_rules.fingerprint()], sort_keys=True,
                                     default=str).encode()).hexdigest()


def refresh(student, items=None, save=True):
    """Recompute the profile from the current answers (and new achievements, if given), saving it when something
    changed. Achievements read for older texts are not used (counted as not read). Returns the ApplicantProfile."""
    ap = profile(student)
    if items is not None:
        ap.achievements = items
    current = ap.achievements if ap.achievements_hash == achievements.input_hash(student) or items is not None \
        else None
    h = _hash(student, current, ap.overrides)
    if ap.pk and ap.input_hash == h and ap.computed_at:
        return ap
    for k, v in compute(student, current, ap.overrides).items():
        setattr(ap, k, v)
    ap.input_hash, ap.computed_at = h, timezone.now()
    if save:
        ap.save()
    return ap


def save_achievements(student, items, usage, model):
    ap = profile(student)
    ap.achievements, ap.achievements_hash = items, achievements.input_hash(student)
    ap.achievements_at, ap.achievements_model, ap.achievements_usage = timezone.now(), model, usage
    ap.save()
    return refresh(student, items)


def set_override(student, field, value, user):
    """A counselor's choice: field "det_exempt" (True / False / None = decided by the rule) or "achievement_level"
    (international / national / regional / None). Who and when are kept, with a log of every change."""
    ap = profile(student)
    overrides = dict(ap.overrides or {})
    now = timezone.now().isoformat(timespec="seconds")
    if value is None:
        overrides.pop(field, None)
    else:
        overrides[field] = {"value": value, "by": user, "at": now}
    overrides["log"] = (overrides.get("log") or []) + [{"field": field, "value": value, "by": user, "at": now}]
    ap.overrides = overrides
    ap.save()
    return refresh(student)
