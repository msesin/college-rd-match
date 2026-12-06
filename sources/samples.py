"""The fictional sample students, and the profiles a visitor of the public demo can fill its application with. No AI.

`create_sample_students` creates the samples (cohort "sample"); the people are invented. The demo login is one of
them (accounts.DEMO_STUDENT). The demo's profiles are the five fictional students of `create_experiment_students`,
which have saved results (decision 76): on the demo's application page a visitor picks one, `use_demo_profile` copies
its answers and list into the demo's form, and the demo then shows that student's saved results
(accounts.results_student; the demo never asks the AI). `copy_demo_students` takes them, with their results, to the
server.
"""

from decimal import Decimal

from django.conf import settings

from colleges.models import CollegeChoice, Student, StudentFile, StudentIdentity
from sources import accounts
from sources.students import encrypt, email_fingerprint


def ua(**grades):
    """Ukrainian 12-point grades; keyword names use underscores for spaces."""
    return {k.replace("_", " "): v for k, v in grades.items()}


SAMPLES = [
    {
        "name": "Solomiya Solomiya", "gender": "female", "school_name": "Kyiv Natural Science Lyceum No. 145, Kyiv", "det_score": 140, "sat_score": 1490, "class_top_pct": 5,
        "curriculum": "no", "gpa_note": "Year 11 (2025-26), Ukrainian 12-point scale",
        "subject_grades": ua(Ukrainian_language=11, Ukrainian_literature=11, World_literature=11, English=12,
                             History_of_Ukraine=10, World_history=11, Algebra=12, Geometry=12, Physics=12,
                             Chemistry=11, Biology=11, Geography=11, Informatics=12, Economics=12),
        "transcript_note": "Mathematics lyceum; top marks in maths and physics every year.",
        "major_1": "Mathematics", "major_2": "Computer Science", "major_3": "Economics",
        "academic_note": "Silver medal, European Girls' Mathematical Olympiad 2025. 1st place, Ukrainian national maths "
                         "olympiad 2025; 2nd place 2024. Regional informatics olympiad winner 2024.",
        "activities": "Leader of the school maths circle (2023-now, 4 h/week): I prepare younger students for olympiads. "
                      "Volunteer maths tutor for displaced children online (2024-now, 2 h/week). Chess club.",
        "work_experience": "",
        "self_summary": "Ambitious and competitive; I love hard proofs and I lead my school's maths circle, where I "
                        "prepare younger students for olympiads. I like pushing myself and being around people who "
                        "push me back. I want a rigorous college with research opportunities from the first year, "
                        "where I can study mathematics deeply and also learn how it is used in economics and computing.",
    },
    {
        "name": "Andrii Melnyk", "gender": "male", "school_name": "Secondary School No. 12, Bila Tserkva", "det_score": 125, "sat_score": None, "class_top_pct": 10,
        "curriculum": "no", "gpa_note": "Year 11 (2025-26), Ukrainian 12-point scale",
        "subject_grades": ua(Ukrainian_language=11, Ukrainian_literature=12, World_literature=12, English=10,
                             History_of_Ukraine=12, World_history=12, Law=11, Algebra=9, Geometry=9, Physics=9,
                             Chemistry=10, Biology=10, Geography=11, Informatics=10),
        "transcript_note": "Strong in humanities; studied online for two years during displacement.",
        "major_1": "Political Science", "major_2": "History", "major_3": "Philosophy",
        "other_colleges": ["University of Notre Dame"],
        "academic_note": "Regional history olympiad finalist 2025.",
        "activities": "Founder and coordinator of a volunteer group supporting displaced families in my town (2023-now, "
                      "8 h/week; 15 volunteers, 40 families helped). Captain of the school debate club (2024-now).",
        "work_experience": "Weekend shifts at a grocery store to help my family (2024-now, 10 h/week).",
        "self_summary": "A philosophical, global thinker who asks why before how. Since my family had to move, I organise "
                        "people around causes: our volunteer group now helps forty families. I read history and political "
                        "philosophy for fun. I want small discussion-based classes and a community that cares about the world.",
    },
    {
        "name": "Sofiia Bondarenko", "gender": "female", "school_name": "Pechersk School International, Kyiv", "det_score": 135, "sat_score": 1400, "class_top_pct": None,
        "curriculum": "ib", "gpa_note": "IB Diploma, predicted grades",
        "subject_grades": {"Biology HL": 7, "Chemistry HL": 6, "English A HL": 6, "Mathematics AA SL": 5,
                           "History SL": 6, "Ukrainian A SL": 7, "Core (TOK/EE)": 2},
        "transcript_note": "International school in Kyiv; the school does not rank students.",
        "major_1": "Biology", "major_2": "Neuroscience", "major_3": "",
        "academic_note": "National biology olympiad, 3rd degree diploma 2025. Summer research project on plant stress "
                         "responses at a university lab (2025).",
        "activities": "School choir soloist (2021-now, 3 h/week). Biology club member. Helped at a school charity "
                      "fair once a year.",
        "work_experience": "",
        "self_summary": "Curious and collaborative; I am happiest in a lab team, asking questions and testing them. I sing in "
                        "a choir and I like quiet, supportive places more than competitive ones. I want a close-knit college "
                        "where I can do undergraduate research and still have time for music.",
    },
    {
        "name": "Maksym Shevchenko", "gender": "male", "school_name": "Lviv Physics and Mathematics Lyceum, Lviv", "det_score": 130, "sat_score": 1520, "class_top_pct": 5,
        "curriculum": "no", "gpa_note": "Year 11 (2025-26), Ukrainian 12-point scale",
        "subject_grades": ua(Ukrainian_language=10, Ukrainian_literature=9, World_literature=10, English=11,
                             History_of_Ukraine=10, World_history=10, Algebra=12, Geometry=12, Physics=12,
                             Chemistry=10, Biology=10, Geography=10, Informatics=12),
        "transcript_note": "Physics and maths lyceum; perfect marks in STEM subjects.",
        "major_1": "Engineering", "major_2": "Physics", "major_3": "Computer Science",
        "academic_note": "National physics olympiad finalist 2025. Regional physics olympiad 1st place 2024 and 2025.",
        "activities": "Robotics team, lead engineer (2023-now, 6 h/week): we built a drone navigation project with a "
                      "university lab. Repair workshop for classmates' devices.",
        "work_experience": "Summer assistant at a local electronics repair shop (2025, 2 months, 20 h/week).",
        "self_summary": "A hands-on team player who likes building things that work. I spend evenings in our school "
                        "workshop and I enjoy helping classmates fix their projects. I want a practical, collaborative "
                        "STEM college where students help each other rather than compete.",
    },
    {
        "name": "Dmytro Lysenko", "gender": "male", "school_name": "Secondary School No. 7, Kremenchuk", "det_score": 120, "sat_score": 1250, "class_top_pct": 50,
        "curriculum": "no", "gpa_note": "Year 11 (2025-26), Ukrainian 12-point scale",
        "subject_grades": ua(Ukrainian_language=8, Ukrainian_literature=8, World_literature=9, English=9,
                             History_of_Ukraine=9, World_history=9, Algebra=9, Geometry=8, Physics=8, Chemistry=7,
                             Biology=8, Geography=9, Informatics=10, Economics=11),
        "transcript_note": "General school; no advanced courses offered.",
        "major_1": "Business", "major_2": "Economics", "major_3": "Accounting",
        "academic_note": "School economics competition winner 2025. Took part in an online national business case "
                         "contest (no award).",
        "activities": "School football team (2022-now). Occasionally help at church events.",
        "work_experience": "Run a small business reselling refurbished phones to classmates (2024-now, about 6 h/week). "
                           "Help in my uncle's car parts shop in summers.",
        "self_summary": "Practical and outgoing. I resell refurbished phones to classmates and I like sales and numbers "
                        "more than theory. I want a friendly college with strong business connections and internships.",
    },
    {
        "name": "Iryna Tkachenko", "gender": "female", "school_name": "American School of Warsaw, Poland", "det_score": None, "sat_score": 1380, "class_top_pct": 25,
        "curriculum": "ap", "gpa": Decimal("3.50"), "gpa_note": "American school in Warsaw since 2022, unweighted GPA",
        "subject_grades": {"AP US Government": "A", "AP World History": "A-", "AP Macroeconomics": "B+",
                           "English 11": "A", "Precalculus": "B", "Chemistry": "B+", "Spanish III": "A-",
                           "Physics": "B"},
        "transcript_note": "AP exams: US Government 5, World History 4, Macroeconomics 4.",
        "major_1": "International Relations", "major_2": "Political Science", "major_3": "Economics",
        "academic_note": "Best Delegate at two regional Model UN conferences (2024, 2025). Finalist, national essay "
                         "competition on European integration (2025).",
        "activities": "Chair of the school Model UN club (2023-now, 5 h/week; organised a conference for 200 students). "
                      "Volunteer at a Ukrainian refugee centre in Warsaw (2022-now, weekly): translation and children's "
                      "activities.",
        "work_experience": "",
        "self_summary": "A debater and organiser who chairs my school's Model UN. Sociable and diplomatic, a bit scattered: "
                        "I start too many projects at once. I want a college near a big city with internships in "
                        "international organisations.",
    },
    {
        "name": "Nazar Hrytsenko", "gender": "male", "school_name": "British International School, Kyiv", "det_score": 150, "sat_score": 1560, "class_top_pct": 1,
        "curriculum": "alevels", "gpa_note": "A-level predicted grades",
        "subject_grades": {"Mathematics": "A*", "Further Mathematics": "A*", "Physics": "A*", "Computer Science": "A"},
        "transcript_note": "British curriculum school in Kyiv.",
        "major_1": "Physics", "major_2": "Mathematics", "major_3": "Computer Science",
        "other_colleges": ["Carnegie Mellon University"],
        "academic_note": "Gold medal, International Physics Olympiad 2026. Silver medal, European Physics Olympiad 2025. "
                         "Co-author of a paper on plasma simulation with a university group (2025).",
        "activities": "Physics olympiad training, self-study (10+ h/week). Astronomy club.",
        "work_experience": "",
        "self_summary": "Quiet, intensely curious and self-driven. I read physics papers for fun and spend weekends on "
                        "numerical simulations. I prefer a few deep friendships and long problem sets to big parties, and "
                        "want professors who take undergraduates into their labs.",
    },
    {
        "name": "Kateryna Marchenko", "gender": "female", "school_name": "Gymnasium No. 1, Zhytomyr", "det_score": 135, "sat_score": 1420, "class_top_pct": 10,
        "curriculum": "no", "gpa_note": "Year 11 (2025-26), Ukrainian 12-point scale",
        "subject_grades": ua(Ukrainian_language=11, Ukrainian_literature=12, World_literature=12, English=12,
                             History_of_Ukraine=11, World_history=11, Law=11, Algebra=10, Geometry=10, Physics=9,
                             Chemistry=8, Biology=8, Geography=10, Informatics=11, Art=12),
        "transcript_note": "Good overall, but science grades are the weakest.",
        "major_1": "Biology", "major_2": "Psychology", "major_3": "Chemistry",
        "academic_note": "2nd place, school biology olympiad 2025. Regional youth painting competition, 1st place 2024.",
        "activities": "Volunteer at an animal shelter (2022-now, every weekend). Art studio (2019-now, 4 h/week); my "
                      "paintings were shown at a city exhibition.",
        "work_experience": "Look after my two younger brothers after school while my mother works (daily).",
        "self_summary": "Empathetic and artistic: I paint, I volunteer with animals, and I want to understand how living "
                        "things work. I learn best by doing and by talking things through with friends. I want a warm, "
                        "creative college community where I can explore before I choose.",
    },
]

# Earlier names of sample students: a reset renames them instead of creating a second student.
RENAMED = {"Olena Kovalenko": "Solomiya Solomiya"}

DEFAULTS = {"gpa": None, "class_top_pct": None, "notes": "", "submitted_at": None, "choices_locked_at": None}
# What a reset takes out of attributes (the AI's results, in AIMatch, are kept)
RESET_KEYS = ("updates", "ocr_runs", "reopens", "reopen_snapshot", "transcript_read", "ai_pending", "ai_flags",
              "profile_read", "vibe_read", "demo_profile")
# The answers a demo profile gives the demo's form
PROFILE_FIELDS = ("gender", "det_score", "sat_score", "gpa", "gpa_weighted", "gpa_weighted_scale", "gpa_note",
                  "class_top_pct", "transcript_note", "subject_grades", "subject_grades_prev", "major_1", "major_2",
                  "major_3", "curriculum", "school_name", "academic_note", "activities", "work_experience",
                  "self_summary")
DEMO_DEFAULT = "mariia"   # the profile the demo starts with after each reset


def previous_year(grades):
    """A made-up year before, close to the latest one: some numeric grades one lower; letter grades as they are."""
    out = {}
    for i, (subject, grade) in enumerate(grades.items()):
        if subject.lower().startswith("core"):
            continue
        out[subject] = max(1, grade - 1) if isinstance(grade, int) and i % 3 == 1 else grade
    return out


def sample_choices(i, colleges, n=12):
    """n colleges for the i-th sample student: from the colleges where most UGS students were admitted, a different
    stretch for each student (a fictional list; the AI's "Consider these" does the real suggesting)."""
    ranked = sorted(colleges, key=lambda c: (-sum((getattr(c, "profile", None) and c.profile.ugs_admits or {}).values()),
                                             c.name))
    start = (i * 5) % max(1, len(ranked))
    picked = (ranked[start:] + ranked[:start])[:n]
    return sorted(picked, key=lambda c: ranked.index(c))


def write_transcript(student):
    """A plain image listing the sample student's grades, clearly marked as fictional."""
    from PIL import Image, ImageDraw, ImageFont

    rows = [("FICTIONAL SAMPLE STUDENT - NOT A REAL TRANSCRIPT", ""), ("", ""), ("Student", student.code),
            ("Curriculum", "National curriculum" if student.curriculum == "no" else student.get_curriculum_display()),
            ("Grades", student.gpa_note), ("", "")]
    from sources.transcripts import grade_text

    rows += [(subject, grade_text(grade)) for subject, grade in student.subject_grades.items()]
    if student.class_top_pct is not None:
        rows += [("", ""), ("Class rank", f"top {student.class_top_pct:g}%")]
    font = ImageFont.load_default(size=20)
    img = Image.new("RGB", (1000, 70 + 32 * len(rows)), "white")
    draw = ImageDraw.Draw(img)
    for i, (left, right) in enumerate(rows):
        draw.text((40, 35 + 32 * i), left, fill="black", font=font)
        draw.text((520, 35 + 32 * i), right, fill="black", font=font)
    folder = settings.STUDENT_FILES_DIR / student.code
    folder.mkdir(parents=True, exist_ok=True)
    img.save(folder / "sample_transcript.png")
    StudentFile.objects.create(student=student, kind="transcript", file_path=f"{student.code}/sample_transcript.png",
                               original_name="sample_transcript.png")


def fill(st, i, data, colleges, email=None):
    """Give a student the i-th sample's answers (its name, fields, college list and a generated transcript), back to
    the start: not submitted, list unlocked, no update or autofill count. The AI's results (AIMatch) are kept. email:
    the email to store, or None to keep the one it has."""
    data = {**DEFAULTS, **data}
    data.setdefault("subject_grades_prev", previous_year(data.get("subject_grades", {})))
    for field, value in data.items():
        if field not in ("name", "other_colleges"):
            setattr(st, field, value)
    st.attributes = {k: v for k, v in (st.attributes or {}).items() if k not in RESET_KEYS}
    st.save()
    _identity(st, data["name"], email)

    # 12 college choices (the last ones typed in under "Other" for two students) and a transcript, so the form can be
    # submitted as it is
    others = data.get("other_colleges", [])
    pool = colleges
    if (accounts.is_demo(st) or data["name"] == accounts.DEMO_STUDENT) and accounts.demo_college_ids():
        pool = [c for c in colleges if c.unitid in accounts.demo_college_ids()]   # the public demo: its 15 colleges
    rows = [(c, "") for c in sample_choices(i, pool, 12 - len(others))] + [(None, o) for o in others]
    _replace_list(st, rows)
    _new_transcript(st)


def _identity(st, name, email=None):
    identity, _ = StudentIdentity.objects.get_or_create(student=st)
    identity.name_encrypted = encrypt(name)
    if email:
        identity.email_encrypted = encrypt(email)
        identity.email_hash = email_fingerprint(email)
    identity.save()


def _replace_list(st, rows):
    st.choices.all().delete()
    CollegeChoice.objects.bulk_create([CollegeChoice(student=st, college=c, other_name=o, rank=rank)
                                       for rank, (c, o) in enumerate(rows, start=1)])


def _new_transcript(st):
    for f in st.files.all():
        path = (settings.STUDENT_FILES_DIR / f.file_path).resolve()
        if settings.STUDENT_FILES_DIR.resolve() in path.parents and path.exists():
            path.unlink()
        f.delete()
    write_transcript(st)


# ---------------------------------------------------------------- the demo's profiles

def profile_queryset():
    """The demo's sample profiles (attributes demo_key, demo_card, demo_order; set by create_experiment_students)."""
    return (Student.objects.filter(cohort="sample", attributes__has_key="demo_key")
            .exclude(user__username=accounts.DEMO_USERNAME))


def profile_students():
    """The sample students a demo visitor can pick, in their order."""
    return sorted(profile_queryset().select_related("identity"),
                  key=lambda s: (s.attributes.get("demo_order", 99), s.code))


DEMO_EXTRA_SUGGESTIONS = 6   # the profile's best suggestions beyond the demo's 15, so Consider these is not too short


def demo_visible_ids(profile):
    """The colleges both demos show for a sample profile (decision 77): the demo's 15, the colleges on the profile's
    list, and its DEMO_EXTRA_SUGGESTIONS best suggestions (Consider these) among the other colleges."""
    from sources import matching

    ids = accounts.demo_college_ids() | set(profile.choices.exclude(college=None).values_list("college_id", flat=True))
    shown = matching.state(profile)[0]
    if shown:
        chosen = {matching.key(c) for c in profile.choices.all()}
        extra = [r.college_id for r in matching.recommendations(shown, chosen) if r.college_id and r.college_id not in ids]
        ids |= set(extra[:DEMO_EXTRA_SUGGESTIONS])
    return ids


def demo_profiles():
    """[{key, name, card, facts}] for the demo's picker."""
    out = []
    for st in profile_students():
        tests = [f"SAT {st.sat_score}" if st.sat_score else "no SAT",
                 f"DET {st.det_score}" if st.det_score else "no DET (school teaches in English)"]
        out.append({"key": st.attributes["demo_key"], "name": accounts.stored_name(st).split()[0],
                    "card": st.attributes.get("demo_card", "").replace("; ", ", "),   # cards saved before the commas
                    "facts": " · ".join(tests + [", ".join(m for m in (st.major_1, st.major_2) if m)])})
    return out


def use_demo_profile(student, key):
    """Fill the demo student's application with a profile's answers, its name and college list (not submitted, list
    unlocked). From then on the demo shows that profile's saved results. False if the key is not a profile."""
    source = next((s for s in profile_students() if s.attributes["demo_key"] == key), None)
    if source is None:
        return False
    for field in PROFILE_FIELDS:
        setattr(student, field, getattr(source, field))
    student.submitted_at = student.choices_locked_at = None
    student.attributes = {**{k: v for k, v in (student.attributes or {}).items() if k not in RESET_KEYS},
                          "demo_profile": key}
    student.save()
    _identity(student, accounts.stored_name(source))
    _replace_list(student, [(c.college, c.other_name) for c in source.choices.select_related("college").order_by("rank")])
    _new_transcript(student)
    return True


# ---------------------------------------------------------------- the demo of the counselors' pages (decision 77)
# Made-up HubSpot notes about the demo's 15 colleges (accounts.DEMO_COLLEGES), shown to the demo instead of the real
# ones: (kind, date, text). Invented for the demo by Claude: counseling notes in general terms, no real people.
DEMO_HUBSPOT_NOTES = {
    217156: [("note", "2025-09-18", "The Open Curriculum came up with two students who want to combine fields (computer "
                                    "science and music). Advise them to say in the Brown essays what they would build "
                                    "from that freedom, not only that there are no required courses."),
             ("call", "2025-03-27", "Follow-up call with a student admitted last year: the alumni interview was relaxed "
                                    "and mostly about her volunteering. Share with this year's applicants.")],
    190150: [("meeting", "2025-10-07", "Online session for international counselors. The Core Curriculum is central: "
                                       "applicants should show they want a shared, reading-heavy first two years. "
                                       "Engineering applicants apply to the engineering school directly."),
             ("task", "2025-11-20", "Remind RD applicants that the Columbia short answers take time: start them in "
                                    "early December.")],
    190415: [("note", "2025-08-29", "Students apply to one undergraduate college (Arts and Sciences, Engineering, ILR "
                                    "and others). The essay for that college matters most: why that college, not just "
                                    "why Cornell."),
             ("call", "2025-02-14", "A student interested in business asked about options: explained Dyson and ILR "
                                    "(ILR suits students interested in policy and labor).")],
    182670: [("note", "2025-09-05", "Small and focused on undergraduates, with a strong community and outdoors culture. "
                                    "A good fit for students who want close contact with professors, less so for those "
                                    "who want a big city."),
             ("meeting", "2025-01-22", "Webinar recap: the D-Plan (quarters, flexible terms). Students who work to "
                                       "support their family may like the flexible off-terms; worth mentioning.")],
    166027: [("note", "2025-10-12", "For the team: students with family responsibilities or a job should write about "
                                    "them in the short answers and the activities list: it counts."),
             ("call", "2024-12-03", "Call with an RD applicant worried that no olympiad means no chance. Explained that "
                                    "the application is read as a whole; focus the activities on depth and impact.")],
    215062: [("note", "2025-09-26", "Applicants choose one of four undergraduate schools (the College, Wharton, "
                                    "Engineering, Nursing). Wharton applicants should show a real interest in business, "
                                    "such as a family business or a social project."),
             ("task", "2025-12-01", "Check that every Penn applicant's essay is tied to the school they chose.")],
    186131: [("note", "2025-08-14", "Suits students drawn to research and writing: every student does independent work "
                                    "and a senior thesis. Mention research interests in the essays when they fit."),
             ("call", "2025-04-09", "Debrief after decisions: our strongest applications had one clear academic story "
                                    "across grades, activities and essays.")],
    130794: [("meeting", "2025-10-02", "Virtual info session: residential colleges and liberal arts breadth. Students "
                                       "undecided on a major are welcome; they should show curiosity in several fields."),
             ("note", "2025-03-30", "The 'Why Yale' answers are short; students tend to list programs. Ask them for "
                                    "one concrete reason instead.")],
    198419: [("note", "2025-09-10", "Interdisciplinary programs came up with a student who wants public policy and data "
                                    "science: a good example for the 'Why Duke' essay."),
             ("call", "2025-02-03", "A student asked about Trinity and Pratt: Pratt is the engineering school, chosen "
                                    "when applying.")],
    166683: [("note", "2025-10-20", "The application is a set of short answers: students should show hands-on making "
                                    "and working with others, not only scores."),
             ("task", "2025-11-05", "Check this year's testing requirements on the MIT website and update the "
                                    "students' checklist.")],
    243744: [("note", "2025-09-02", "Stanford's short questions are personal (for example, a note to a future "
                                    "roommate). Ask students to keep them light and genuine."),
             ("call", "2025-04-15", "A student asked why Stanford did not admit her: at colleges this selective, every "
                                    "applicant is a reach, whatever the profile.")],
    144050: [("note", "2025-08-30", "The unusual essay prompts reward playful, intellectual writing. Students should "
                                    "pick a prompt they can enjoy."),
             ("meeting", "2025-01-28", "Counselor webinar: the Core, the quarter system, strong economics. Several of "
                                       "our economics students may want to consider it.")],
    110404: [("note", "2025-09-14", "Very small and intensely STEM: every student takes the core math and physics. "
                                    "Only for students who love science and math, not for an undecided student."),
             ("task", "2025-11-12", "Remind applicants that the essays focus on STEM: prepare a story of research or "
                                    "making something.")],
    147767: [("note", "2025-10-09", "Journalism, communication and engineering are strong; students apply to one "
                                    "school. Good for students who combine media with another field."),
             ("call", "2025-03-06", "Call about the 'Why Northwestern' essay: name the programs and communities the "
                                    "student would join, not rankings.")],
    162928: [("note", "2025-09-22", "A strong research culture from the first year. Students interested in public "
                                    "health or neuroscience should mention a lab experience or a question they care "
                                    "about."),
             ("meeting", "2025-02-11", "Webinar on support for first-generation students: relevant for many of ours, "
                                       "the first in their family to study abroad.")],
}
