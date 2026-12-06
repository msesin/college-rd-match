"""Data model.

- College: one row per college on UGS's list, keyed by IPEDS UNITID.
- CollegeProfile: what the AI is told about a college: its vibe (what it looks for in a student) and UGS's admissions
  results there. FieldHistory records where each value came from.
- SourceRecord: one raw item from a source, stored as fetched (UGS's admissions results sheet), so it can be read
  again when the schema changes.
- Student, with an encrypted identity, transcript files and college choices; AIMatch and CollegeRating: the AI's
  evaluation of the student against every college (sources/ai_match_fit.py). Runs of the first engine (decision 61,
  removed by decision 86) keep engine "ai_match" and their likelihoods; no page shows them.
- CollegeFacts, CollegeProgram and ApplicantProfile: the facts and the student's profile the fit engine checks in
  code (decision 73).
"""

from django.core.exceptions import ValidationError
from django.db import models


class College(models.Model):
    unitid = models.IntegerField(primary_key=True, help_text="IPEDS UNITID")
    name = models.CharField(max_length=200, help_text="Official IPEDS name")
    list_name = models.CharField(max_length=200, help_text="Name as written in the team's college list")
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField(max_length=2, blank=True)
    website = models.CharField(max_length=200, blank=True)
    notes = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class SourceRecord(models.Model):
    """One raw item from a source, stored as fetched."""

    source = models.CharField(max_length=32, db_index=True, help_text="ugs, ...")
    kind = models.CharField(max_length=64, db_index=True, help_text="e.g. ugs_admissions_results")
    external_id = models.CharField(max_length=255, help_text="Stable ID within the source")
    college = models.ForeignKey(
        College, null=True, blank=True, on_delete=models.CASCADE, related_name="records",
        help_text="Empty when the record is not about one college",
    )
    title = models.CharField(max_length=300, blank=True)
    period = models.CharField(max_length=16, blank=True, help_text="Data year, e.g. 2025-26 or 2024")
    is_primary = models.BooleanField(default=True)
    file_path = models.CharField(max_length=500, blank=True, help_text="Path relative to data/")
    checksum = models.CharField(max_length=64, blank=True)
    raw_text = models.TextField(blank=True)
    raw_json = models.JSONField(null=True, blank=True)
    parse_method = models.CharField(max_length=32, blank=True)
    parse_status = models.CharField(max_length=32, blank=True, help_text="ok, partial, failed")
    parse_log = models.TextField(blank=True)
    fetched_at = models.DateTimeField()
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["source", "external_id"], name="unique_source_record"),
        ]
        ordering = ["source", "kind", "title"]

    def __str__(self):
        return f"{self.source}: {self.title or self.external_id}"


# ---------------------------------------------------------------- college profile (dashboard)
#
# What the AI is told about each college, besides its name: the vibe and UGS's results there. Values are filled by
# commands (generate_college_answers, import_ugs_history) and can be edited on the dashboard; FieldHistory records
# where every value came from, and imports never overwrite an edit.


class CollegeProfile(models.Model):
    APIB_CHOICES = [
        ("strong_preference", "Strong preference for IB/AP"),
        ("some_preference", "Some preference for IB/AP"),
        ("no_preference", "No preference (national curriculum fine)"),
    ]
    OLYMPIAD_CHOICES = [
        ("academic_excellence", "Academic stars (olympiads, research)"),
        ("balanced", "Balanced"),
        ("holistic", "Holistic (impact, activism fine)"),
    ]

    college = models.OneToOneField(College, primary_key=True, on_delete=models.CASCADE, related_name="profile")

    vibe = models.TextField("College vibe", blank=True,
                            help_text="What the college looks for in a student (100 words or less)")
    ugs_admits = models.JSONField("UGS admits by year", default=dict, blank=True,
                                  help_text="{year: UGS students admitted}, from UGS's admissions results")

    # For counselors only: shown on the dashboard, never sent to the AI that matches students.
    apib_preference = models.CharField("AP/IB preference", max_length=24, choices=APIB_CHOICES, blank=True)
    apib_rationale = models.TextField("AP/IB rationale", blank=True)
    olympiad_preference = models.CharField("Olympiad/research preference", max_length=24, choices=OLYMPIAD_CHOICES,
                                           blank=True)
    olympiad_rationale = models.TextField("Olympiad/research rationale", blank=True)
    hubspot_feedback = models.TextField(
        "HubSpot feedback", blank=True,
        help_text="The model's fact-check of the HubSpot notes: which claims hold up, which don't, and why")

    updated_at = models.DateTimeField(auto_now=True)

    @property
    def ugs_record(self):
        """UGS's track record here: {"total": students since the first year, "since": first year, "latest": the latest
        year one went}, from UGS's results."""
        admits = self.ugs_admits or {}
        return {"total": sum(admits.values()), "since": min(admits) if admits else None,
                "latest": max((y for y, n in admits.items() if n), default=None)}

    def __str__(self):
        return f"Profile: {self.college}"


class FieldHistory(models.Model):
    """Append-only log of every value written to a CollegeProfile field.

    The newest row for (college, field) says where the current value came from.
    Imports skip fields whose newest row has source "manual".
    """

    SOURCE_MANUAL = "manual"

    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="field_history")
    field = models.CharField(max_length=64, db_index=True)
    value = models.TextField(blank=True)
    source = models.CharField(max_length=32, help_text="ai, ugs, manual")
    detail = models.TextField(blank=True, help_text="Which document, model or person")
    user = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["college", "field", "-created_at"])]

    def __str__(self):
        return f"{self.college_id}.{self.field} <- {self.source}"


class ColumnSetting(models.Model):
    """Dashboard column labels and visibility, editable from the dashboard header."""

    key = models.CharField(max_length=64, primary_key=True)
    label = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    position = models.PositiveSmallIntegerField(default=0)
    visible = models.BooleanField(default=True)

    class Meta:
        ordering = ["position"]

    def __str__(self):
        return self.label


class CollegeFacts(models.Model):
    """Facts about a college the "fit" engine checks in code (decision 73): its test policy, SAT range, DET
    requirements and whether it admits only women. Imported from the first version's research
    (import_college_facts); read-only on the dashboard."""

    TEST_POLICY_CHOICES = [("required", "Required"), ("preferred", "Preferred"), ("optional", "Optional"),
                           ("blind", "Blind")]

    college = models.OneToOneField(College, primary_key=True, on_delete=models.CASCADE, related_name="facts")
    test_policy = models.CharField("SAT policy", max_length=12, choices=TEST_POLICY_CHOICES, blank=True)
    sat_p25 = models.PositiveSmallIntegerField("SAT 25th percentile", null=True, blank=True)
    sat_p75 = models.PositiveSmallIntegerField("SAT 75th percentile", null=True, blank=True)
    det_minimum = models.PositiveSmallIntegerField("DET minimum", null=True, blank=True)
    det_recommended = models.PositiveSmallIntegerField("DET recommended", null=True, blank=True)
    det_note = models.TextField("DET note", blank=True)
    women_only = models.BooleanField("Women only", null=True, blank=True, help_text="IPEDS: admits only women")
    source = models.CharField(max_length=300, blank=True, help_text="Where the facts were imported from")
    fetched_at = models.DateTimeField(null=True, blank=True)
    raw = models.JSONField(default=dict, blank=True,
                           help_text="Each value as imported, with its own source: {field: {value, source, detail}}")
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Facts: {self.college}"


class CollegeProgram(models.Model):
    """One major a college offers (IPEDS: bachelor's degrees awarded in a year) or one of its Niche program
    rankings (decision 73)."""

    SOURCE_CHOICES = [("ipeds", "IPEDS completions"), ("niche", "Niche ranking")]

    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="programs")
    source = models.CharField(max_length=8, choices=SOURCE_CHOICES)
    name = models.CharField(max_length=200)
    cip_code = models.CharField("CIP code", max_length=8, blank=True)
    graduates = models.PositiveIntegerField(null=True, blank=True, help_text="IPEDS: bachelor's degrees awarded")
    niche_rank = models.PositiveSmallIntegerField(null=True, blank=True, help_text="Niche: national rank")
    niche_ranking = models.CharField(max_length=200, blank=True)
    source_url = models.CharField(max_length=300, blank=True)
    fetched_at = models.DateTimeField()
    raw = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["college", "source", "niche_rank", "-graduates", "name"]
        constraints = [models.UniqueConstraint(fields=["college", "source", "name"], name="one_program_per_source")]

    def __str__(self):
        return f"{self.college_id} {self.source}: {self.name}"


class TypedCollege(models.Model):
    """A college a student typed in ("Other"), not on UGS's list, with basic facts from Claude Haiku's own knowledge
    (decision 75; sources/typed_colleges.py): looked up once per name, then used by the fit engine's checks and SAT part
    for the students who typed it. Shown on the dashboard after UGS's colleges; never suggested to other students.
    Facts Haiku could not find stay empty (they then do not count)."""

    TEST_POLICY_CHOICES = CollegeFacts.TEST_POLICY_CHOICES

    name_key = models.CharField(max_length=200, unique=True, help_text="The typed name, normalised (students.norm_name)")
    typed_name = models.CharField(max_length=200)
    found = models.BooleanField(default=False, help_text="Haiku knew which college it is")
    official_name = models.CharField(max_length=200, blank=True)
    unitid = models.IntegerField("IPEDS UNITID", null=True, blank=True, help_text="When the IPEDS directory has it")
    city = models.CharField(max_length=100, blank=True)
    state = models.CharField("State or country", max_length=100, blank=True)
    test_policy = models.CharField("SAT policy", max_length=12, choices=TEST_POLICY_CHOICES, blank=True)
    sat_p25 = models.PositiveSmallIntegerField("SAT 25th percentile", null=True, blank=True)
    sat_p75 = models.PositiveSmallIntegerField("SAT 75th percentile", null=True, blank=True)
    det_minimum = models.PositiveSmallIntegerField("DET minimum", null=True, blank=True)
    women_only = models.BooleanField("Women only", null=True, blank=True)
    note = models.TextField(blank=True, help_text="Haiku's note: what it was unsure of")
    source = models.CharField(max_length=32, default="ai", help_text="ai (Claude Haiku's knowledge, to verify)")
    model = models.CharField(max_length=64, blank=True)
    fetched_at = models.DateTimeField(null=True, blank=True)
    raw = models.JSONField(default=dict, blank=True, help_text="Haiku's answer, as it came")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["official_name", "typed_name"]

    @property
    def name(self):
        return self.official_name or self.typed_name

    def __str__(self):
        return f"Typed in: {self.name}"


class AIAnswer(models.Model):
    """Raw record of one model call that wrote a college's vibe (generate_college_answers)."""

    college = models.ForeignKey(College, on_delete=models.CASCADE, related_name="ai_answers")
    question = models.CharField(max_length=32, help_text="vibe")
    prompt = models.TextField()
    model = models.CharField(max_length=64)
    response = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


# ---------------------------------------------------------------- students
#
# Privacy design: a student is known everywhere by a random code.
# Names and emails live only in StudentIdentity, encrypted with STUDENT_DATA_KEY.
# Anything sent to an AI model is built from Student (sources/students.for_ai), never from StudentIdentity.


def validate_det(score):
    """Duolingo English Test scores go from 10 to 160 in steps of 5 (Mykhailo, 2026-10-31)."""
    if not 10 <= score <= 160 or score % 5:
        raise ValidationError("Duolingo English Test scores go from 10 to 160 in steps of 5, for example 120 or 125.")


def validate_sat(score):
    """An SAT score is from 400 to 1600."""
    if not 400 <= score <= 1600:
        raise ValidationError("An SAT score is between 400 and 1600.")


def new_student_code():
    import secrets

    alphabet = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"  # no 0/O/1/I/L to avoid misreading
    while True:
        code = "S-" + "".join(secrets.choice(alphabet) for _ in range(6))
        if not Student.objects.filter(code=code).exists():
            return code


class Student(models.Model):
    """One applicant. `user` is their login (created when they register with their email)."""

    GENDER_CHOICES = [("female", "Female"), ("male", "Male"), ("other", "Other")]
    CURRICULUM_CHOICES = [("no", "Ukrainian national curriculum"), ("ap", "US high school"), ("ib", "IB"),
                          ("alevels", "A-levels"), ("other", "Another system")]

    code = models.CharField(max_length=12, unique=True, default=new_student_code, editable=False)
    cohort = models.CharField(max_length=16, blank=True, help_text="Application year, e.g. 2024-25")
    user = models.OneToOneField("auth.User", null=True, blank=True, on_delete=models.SET_NULL, related_name="student")
    submitted_at = models.DateTimeField(null=True, blank=True, help_text="When the student first submitted the form")
    choices_locked_at = models.DateTimeField(
        "Choices locked in", null=True, blank=True,
        help_text="When the student locked in their college list (they are applying there); empty while they edit it")

    # The application form's answers.
    gender = models.CharField("Gender", max_length=8, choices=GENDER_CHOICES, blank=True)
    det_score = models.PositiveSmallIntegerField("DET score", null=True, blank=True, validators=[validate_det])
    sat_score = models.PositiveSmallIntegerField("SAT score", null=True, blank=True, validators=[validate_sat])
    gpa = models.DecimalField("GPA (4.0 scale)", max_digits=4, decimal_places=2, null=True, blank=True,
                              help_text="Unweighted, on a 4.0 scale")
    gpa_weighted = models.DecimalField("Weighted GPA", max_digits=6, decimal_places=2, null=True, blank=True,
                                       help_text="The GPA as the school reports it, on its own scale (any bonus for "
                                                 "Honors, Advanced, AP or IB courses included), e.g. 4.6 or 100.8")
    gpa_weighted_scale = models.DecimalField("Weighted GPA out of", max_digits=6, decimal_places=2, null=True,
                                             blank=True, help_text="The scale it is on, e.g. 5.0, 4.0 or 100 (a "
                                                                   "weighted GPA can be above it)")
    gpa_note = models.CharField("GPA note", max_length=300, blank=True,
                                help_text="e.g. original grade and scale: 11.4 / 12 (Ukrainian)")
    class_top_pct = models.FloatField("Class rank: top %", null=True, blank=True,
                                      help_text="e.g. 5 means top 5% of the class")
    transcript_note = models.TextField("Transcript note", blank=True)
    subject_grades = models.JSONField(
        "Grades by subject (latest year)", default=dict, blank=True,
        help_text="Latest year's grades per subject (the current year, in progress, if it has started): by semester, "
                  "trimester or quarter, and the year grade (any may be missing), with the course's level (Honors, "
                  "AP...) if given, on the school's own scale: Ukrainian 1-12, IB 1-7 (plus 'Core (TOK/EE)': 0-3), "
                  "A-levels A*-E, US letter grades or percents, or another")
    subject_grades_prev = models.JSONField(
        "Grades by subject (previous year)", default=dict, blank=True,
        help_text="The year before, on the same scale.")
    major_1 = models.CharField("Intended major 1", max_length=100, blank=True)
    major_2 = models.CharField("Intended major 2", max_length=100, blank=True)
    major_3 = models.CharField("Intended major 3", max_length=100, blank=True)
    curriculum = models.CharField("School system", max_length=8, choices=CURRICULUM_CHOICES, blank=True)
    school_name = models.CharField("School", max_length=200, blank=True, help_text="School name and city")
    academic_note = models.TextField("Awards, olympiads and research", blank=True,
                                     help_text="The student's achievements")
    activities = models.TextField("Activities", blank=True, help_text="Extracurricular activities and volunteering")
    work_experience = models.TextField("Work experience", blank=True,
                                       help_text="Jobs, a family business, caring for family members")
    self_summary = models.TextField("Student vibe", blank=True,
                                    help_text="How the student describes themselves (300 words or less)")
    attributes = models.JSONField(default=dict, blank=True,
                                  help_text="De-identified data points (no names, emails or phone numbers)")
    notes = models.TextField(blank=True, help_text="De-identified free text")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["cohort", "code"]

    def __str__(self):
        return self.code


class StudentIdentity(models.Model):
    """Encrypted personal details. Read only to show names to logged-in admins."""

    student = models.OneToOneField(Student, primary_key=True, on_delete=models.CASCADE, related_name="identity")
    name_encrypted = models.TextField(blank=True)
    email_encrypted = models.TextField(blank=True)
    source_ref_encrypted = models.TextField(blank=True, help_text="e.g. spreadsheet row or Airtable record id")
    email_hash = models.CharField(max_length=64, blank=True, db_index=True,
                                  help_text="Keyed fingerprint of the email, to find a student at sign-up without decrypting")

    def __str__(self):
        return f"Identity of {self.student_id}"


ACADEMIC_LEVEL_CHOICES = [("excellent_academically", "Excellent academically"),
                          ("solid_academically", "Solid academically"), ("weak_academically", "Weak academically")]


class ApplicantProfile(models.Model):
    """What the "fit" engine decides about a student in code (decision 73): the academic level, the achievements
    (read by Claude Haiku from the student's own words), the applicant strength with its points, and counselors'
    overrides. Recomputed from the answers whenever they change (sources/strength.py)."""

    STRENGTH_CHOICES = [("strong", "Strong"), ("medium", "Medium"), ("weak", "Weak")]

    student = models.OneToOneField(Student, primary_key=True, on_delete=models.CASCADE, related_name="applicant")
    academic_level = models.CharField(max_length=24, choices=ACADEMIC_LEVEL_CHOICES, blank=True)
    academic_reason = models.TextField(blank=True)
    achievements = models.JSONField(default=list, blank=True,
                                    help_text="Claude's list of the student's achievements, as it came")
    achievements_hash = models.CharField(max_length=64, blank=True, help_text="Of the texts they were read from")
    achievements_at = models.DateTimeField(null=True, blank=True)
    achievements_model = models.CharField(max_length=64, blank=True)
    achievements_usage = models.JSONField(default=dict, blank=True)
    det_exempt = models.BooleanField("DET left out", default=False,
                                     help_text="An English curriculum and no DET score: the DET is not counted")
    points = models.JSONField(default=dict, blank=True,
                              help_text="{transcript, sat, det, achievement: points or null, total, maximum, percent}")
    strength = models.CharField(max_length=8, choices=STRENGTH_CHOICES, blank=True)
    strength_reason = models.TextField(blank=True)
    overrides = models.JSONField(default=dict, blank=True,
                                 help_text="Counselors' choices: {det_exempt / achievement_level: {value, by, at}, "
                                           "log: [...]}")
    input_hash = models.CharField(max_length=64, blank=True)
    computed_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"Applicant profile: {self.student_id}"


class StudentFile(models.Model):
    KIND_CHOICES = [("transcript", "Transcript"), ("other", "Other")]

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="files")
    kind = models.CharField(max_length=16, choices=KIND_CHOICES, default="transcript")
    file_path = models.CharField(max_length=500, help_text="Path relative to data/students/")
    original_name = models.CharField(max_length=255, blank=True)
    sha256 = models.CharField(max_length=64, blank=True)
    added_at = models.DateTimeField(auto_now_add=True)
    ocr = models.JSONField("Transcript reading", default=dict, blank=True,
                           help_text="What the AI read from the file (sources/transcripts.py): model, grades by year")

    class Meta:
        ordering = ["student", "original_name"]

    def __str__(self):
        return f"{self.student_id}: {self.original_name or self.file_path}"


class CollegeChoice(models.Model):
    """One college on a student's list: a college on UGS's list, or one the student typed in ("Other")."""

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="choices")
    college = models.ForeignKey(College, null=True, blank=True, on_delete=models.CASCADE, related_name="student_choices")
    other_name = models.CharField("College typed in", max_length=200, blank=True,
                                  help_text="A college the student typed in because it is not on UGS's list")
    rank = models.PositiveSmallIntegerField(help_text="1 = first choice")

    class Meta:
        ordering = ["student", "rank"]
        constraints = [
            models.UniqueConstraint(fields=["student", "college"], condition=models.Q(college__isnull=False),
                                    name="one_choice_per_college"),
            models.UniqueConstraint(fields=["student", "rank"], name="one_college_per_rank"),
            models.CheckConstraint(
                condition=(models.Q(college__isnull=False, other_name="")
                           | (models.Q(college__isnull=True) & ~models.Q(other_name=""))),
                name="a_college_or_a_typed_name"),
        ]

    @property
    def name(self):
        return self.college.name if self.college_id else self.other_name

    def __str__(self):
        return f"{self.student_id} #{self.rank} {self.college_id or self.other_name}"


# ---------------------------------------------------------------- the AI's evaluation (sources/ai_match_fit.py)


class AIMatch(models.Model):
    """One run of the AI over one student's application: every college on UGS's list and the ones they typed in."""

    STATUS_CHOICES = [("pending", "Running"), ("done", "Done"), ("failed", "Failed")]
    LEVEL_CHOICES = ACADEMIC_LEVEL_CHOICES
    ENGINE_CHOICES = [("ai_match", "AI rates every college (ai_match)"), ("fit", "Checks in code, fit by AI (fit)")]

    student = models.ForeignKey(Student, on_delete=models.CASCADE, related_name="ai_matches")
    engine = models.CharField(max_length=16, choices=ENGINE_CHOICES, default="ai_match",
                              help_text="Which matching made it (MATCHING_ENGINE; decision 73)")
    status = models.CharField(max_length=8, choices=STATUS_CHOICES, default="pending")
    reason = models.CharField(max_length=32, blank=True, help_text="Why it ran: submit, update, retry, staff, command")
    model = models.CharField(max_length=64, blank=True)
    prompt_version = models.PositiveSmallIntegerField(default=0)
    input_hash = models.CharField(max_length=64, db_index=True,
                                  help_text="Changes when the student's answers, a college or the prompt change")
    sent = models.TextField(blank=True, help_text="What was sent about the student (no name or contacts)")
    academic_level = models.CharField(max_length=24, choices=LEVEL_CHOICES, blank=True)
    academic_reason = models.TextField(blank=True)
    response = models.JSONField(null=True, blank=True, help_text="The model's answer, as it came")
    usage = models.JSONField(default=dict, blank=True, help_text="Tokens, seconds")
    error = models.TextField(blank=True)
    worker = models.CharField(max_length=80, blank=True,
                              help_text="The server process running it (host:pid): a run whose process stopped was cut "
                                        "off by a restart and is started again (decision 78)")
    resumed = models.PositiveSmallIntegerField(default=0, help_text="Times it was started again after a restart")
    created_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.student_id} {self.status} {self.created_at:%Y-%m-%d %H:%M}"


class CollegeRating(models.Model):
    """The AI's rating of one college for one student: likelihood of getting in and a comment on it and the fit."""

    LIKELIHOOD_CHOICES = [("high", "High"), ("medium", "Medium"), ("low", "Low")]

    match = models.ForeignKey(AIMatch, on_delete=models.CASCADE, related_name="ratings")
    college = models.ForeignKey(College, null=True, blank=True, on_delete=models.CASCADE, related_name="ai_ratings")
    other_name = models.CharField(max_length=200, blank=True, help_text="A college the student typed in")
    likelihood = models.CharField(max_length=8, choices=LIKELIHOOD_CHOICES)
    excluded = models.BooleanField(default=False, help_text="A hard rule rules it out (SAT, gender)")
    comment = models.TextField(blank=True, help_text="On the likelihood and the fit, 100 words or less")
    fit_rank = models.PositiveSmallIntegerField(null=True, blank=True,
                                                help_text="Place in the AI's ranking (highest likelihood first); empty "
                                                          "if excluded")
    suggested = models.PositiveSmallIntegerField(
        "Place in Consider these", null=True, blank=True,
        help_text="1-20: one of the colleges suggested to the student when the results came, in order; fixed, so "
                  "Consider these does not refill when the student adds one to their list")
    fit = models.PositiveSmallIntegerField(null=True, blank=True,
                                           help_text="The fit engine: how well the college suits the student, 1-10")
    details = models.JSONField(default=dict, blank=True,
                               help_text="The fit engine: group, tier, checks, majors offered, the AI's reason")

    class Meta:
        ordering = ["match", "fit_rank"]
        constraints = [
            models.UniqueConstraint(fields=["match", "college"], condition=models.Q(college__isnull=False),
                                    name="one_rating_per_college"),
        ]

    @property
    def name(self):
        return self.college.name if self.college_id else self.other_name

    def __str__(self):
        return f"{self.match_id} {self.college_id or self.other_name}: {self.likelihood}"
