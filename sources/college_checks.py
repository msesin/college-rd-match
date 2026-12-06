"""The checks of the "fit" engine, in plain Python (decision 73): which colleges a student can apply to, and why.

Every college gets: kept or not, the reasons, notes for the later steps (the comments), its tier and its major score.
- Gender: a male student is not given a college that admits only women (CollegeFacts.women_only, from IPEDS: Barnard,
  Bryn Mawr, Smith, Wellesley). Female or Other: kept.
- SAT: none or below 1400: colleges that require the SAT are dropped. 1400-1499: kept; "send the SAT" where it is
  required, "apply test-optional" elsewhere. 1500+: kept; "send the SAT". Test-blind colleges: no note.
- DET: the student is assumed to reach 135; no college on the list asks for more, so nothing is dropped (a college
  that asks for more gets a note). Below 135, or none: "raise the DET to 135"; none for a student exempt from it.
- Majors: each of major_1..3 is placed on the majors graph (sources/majors.py). If one of them fits no node, every
  college is kept for majors (and the notes say so). Otherwise a college is dropped when it offers none of the
  student's majors and none of their close neighbours (similarity of close_major_from or more). The major score of a
  kept college: first how many of the student's majors it offers, then the best Niche rank among them (ranked before
  unranked, lower first; major_1 before major_2 on a tie), then the colleges reached only through similar majors.
- A college the student chose is never removed from their list: it stays, with the reasons. A college they typed in
  has no facts: kept, "not on UGS's list".
- Tier, from the SAT 75th percentile of the college's admitted class (never the admit rate): matching_groups.json.
"""

from dataclasses import dataclass, field

from sources import majors

SAT_REQUIRED_FROM = 1400   # below: the colleges that require the SAT are dropped
SAT_SEND_FROM = 1500
DET_TARGET = 135


@dataclass
class Check:
    id: str                       # "c<unitid>" or "o<n>"
    name: str
    unitid: int = None            # None for a college the student typed in
    chosen: bool = False
    kept: bool = True             # False: dropped by a check (a chosen college stays on the list, with the reasons)
    reasons: list = field(default_factory=list)   # why it fails a check
    notes: list = field(default_factory=list)     # for the comments: "send the SAT"...
    tier: int = None
    offered: list = field(default_factory=list)   # the student's majors it offers: [(major, Niche rank or None)]
    similar: list = field(default_factory=list)   # [(student's major, the similar major offered, similarity)]
    major_key: tuple = ()                          # smaller is better
    major_place: int = None                        # 1 = the best major score among the kept colleges

    @property
    def fails(self):
        return bool(self.reasons)

    def major_text(self):
        """'offers 2 of 3 majors: Economics (Niche #12), Mathematics; similar: Political Science (via Public
        Policy)'."""
        if self.unitid is None:
            return "not on UGS's list: majors not known"
        parts = []
        if self.offered:
            parts.append(", ".join(f"{m} (Niche #{r})" if r else m for m, r in self.offered))
        if self.similar:
            parts.append("similar: " + ", ".join(f"{m} (via {n})" for m, n, _ in self.similar))
        return "; ".join(parts) or "none of the student's majors"


def median(facts):
    """The college's median SAT, estimated as the middle of its 25th-75th percentile range (to the nearest 10), or
    None."""
    if not facts or not facts.sat_p75:
        return None
    p25 = facts.sat_p25 if facts.sat_p25 and facts.sat_p25 < facts.sat_p75 else facts.sat_p75 - 100
    return int((p25 + facts.sat_p75) / 20 + 0.5) * 10   # half up: 1425 is 1430


def sends_sat(sat, facts):
    """UGS's advice: does the student send their SAT to this college? 1500 or more: everywhere it counts (not
    test-blind); 1400-1499: where it is required, or where the college's median is at or below the score (Mykhailo,
    2026-10-30); below 1400 or no score: nowhere."""
    if sat is None or sat < SAT_REQUIRED_FROM or not facts or facts.test_policy == "blind":
        return False
    if sat >= SAT_SEND_FROM:
        return True
    mid = median(facts)
    return facts.test_policy == "required" or (mid is not None and mid <= sat)


def tier_of(facts, unitid, rules):
    override = (rules.get("tier_of_college") or {}).get(str(unitid))
    if override:
        return int(override)
    p75 = facts.sat_p75 if facts else None
    if p75 is None:
        return rules["tier_without_sat"]
    return next(t["tier"] for t in rules["tiers"] if p75 >= t["sat_p75_from"])


def student_majors(student):
    """[(major as typed, graph node or None)] for major_1..3, in order."""
    return [(m.strip(), majors.node(m)) for m in (student.major_1, student.major_2, student.major_3)
            if (m or "").strip()]


def general_notes(student):
    """Notes about the student's majors, for the AI and the counselors."""
    wanted = student_majors(student)
    notes = [f"{m} could not be matched to a major on our list: no college was dropped for majors"
             for m, n in wanted if n is None]
    nodes = [n for _, n in wanted if n]
    for n in dict.fromkeys(nodes):
        same = [m for m, x in wanted if x == n]
        if len(same) > 1:
            notes.append(f"{' and '.join(same)} count as one major ({n})")
    return notes


def _admission_checks(ch, f, student, det_exempt):
    """The gender, SAT and DET checks of one college (f: its CollegeFacts or TypedCollege, or None)."""
    sat, det = student.sat_score, student.det_score
    policy = f.test_policy if f else ""
    if student.gender == "male" and f and f.women_only:
        ch.reasons.append("admits only women")

    mid = median(f)
    if sat is None or sat < SAT_REQUIRED_FROM:
        if policy == "required":
            ch.reasons.append(f"requires the SAT ({'no score' if sat is None else f'a score of {sat}'}, and UGS "
                              f"advises applying only with {SAT_REQUIRED_FROM} or more)")
        elif policy in ("optional", "preferred"):
            ch.notes.append("apply test-optional (without the SAT)")
    elif policy == "blind":
        pass
    elif sends_sat(sat, f):
        ch.notes.append("send the SAT" + (" (required here)" if policy == "required" else "")
                        + (f"; its median is {mid}" if mid else ""))
    elif policy in ("optional", "preferred"):
        ch.notes.append("apply test-optional (without the SAT)" + (f": its median, {mid}, is above the score" if mid
                                                                    else ""))

    if f and f.det_minimum and f.det_minimum > DET_TARGET and not (det and det >= f.det_minimum):
        ch.notes.append(f"asks for a DET of at least {f.det_minimum}")
    elif not det_exempt and (det is None or det < DET_TARGET):
        ch.notes.append(f"raise the DET to {DET_TARGET}")


def check_all(student, colleges, facts, offered, rules, typed=(), chosen=(), det_exempt=False, typed_facts=None):
    """{id: Check} for every college on UGS's list (colleges, with facts: {unitid: CollegeFacts} and offered:
    college_facts.offered()) and every typed-in name (typed: [(id, name)]; typed_facts: {id: TypedCollege}, Haiku's
    facts, checked the same way). chosen: the ids on the student's list."""
    wanted = student_majors(student)
    unmatched = any(n is None for _, n in wanted)
    close = rules["close_major_from"]
    out = {}
    for c in colleges:
        key = f"c{c.unitid}"
        f = facts.get(c.unitid)
        ch = Check(id=key, name=c.name, unitid=c.unitid, chosen=key in chosen, tier=tier_of(f, c.unitid, rules))
        _admission_checks(ch, f, student, det_exempt)

        entry = offered.get(c.unitid) or {"nodes": {}, "ranks": {}}
        nodes = entry["nodes"]
        exact = []
        for i, (m, n) in enumerate(wanted):
            if n and n in nodes:
                exact.append(i)
                ch.offered.append((m, entry["ranks"].get(n)))
            elif n:
                best = max(((o, majors.similarity(n, o)) for o in nodes), key=lambda x: x[1], default=(None, 0))
                if best[1] >= close:
                    ch.similar.append((m, best[0], best[1]))
        ranked = sorted((entry["ranks"][wanted[i][1]], i) for i in exact if entry["ranks"].get(wanted[i][1]))
        rank_key = (0, *ranked[0]) if ranked else (1, 0, 0) if exact else (2, 0, 0)
        ch.major_key = (-len(exact), rank_key, -max((s for _, _, s in ch.similar), default=0))
        if wanted and not unmatched and not exact and not ch.similar:
            ch.reasons.append("offers none of the student's majors or a close one")

        ch.kept = not ch.reasons
        out[key] = ch

    for oid, name in typed:
        ch = Check(id=oid, name=name, chosen=oid in chosen, major_key=(1, (3, 0, 0), 0))
        tf = (typed_facts or {}).get(oid)
        if not tf or not tf.found:
            ch.notes.append("not on UGS's list, and UGS could not identify it: no facts")
        else:
            ch.notes.append("not on UGS's list: its facts are UGS's AI estimates, to verify")
            _admission_checks(ch, tf, student, det_exempt)
            if not tf.sat_p75 and tf.test_policy != "blind":
                ch.notes.append("UGS could not find its SAT scores: the SAT does not count in its fit")
        ch.kept = not ch.reasons
        out[oid] = ch

    places = sorted({ch.major_key for ch in out.values() if ch.kept and ch.unitid})
    for ch in out.values():
        if ch.kept and ch.unitid:
            ch.major_place = places.index(ch.major_key) + 1
    return out
