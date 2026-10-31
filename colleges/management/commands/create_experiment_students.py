"""Five fictional students, from weak to strong, to try the experimental matching on (sources/ai_match_scale.py).

Usage: python manage.py create_experiment_students                       (safe to re-run; resets the five)
       python manage.py create_experiment_students --logins <password>   (also a login for each, to test locally)

The people are invented. Like the sample students (create_sample_students), their cohort is "sample", so the AI may
evaluate them; they are submitted (so the Match tab lists them) and have a generated transcript image. They are not
in create_sample_students, which leaves them alone (its --delete removes them too). Between them: both genders, a
male student with a women's college on his list, SAT scores from none to 1550, a DET from 115 to 145, a test-required
college below 1400, the Ukrainian national curriculum, IB, and typed-in colleges. Needs STUDENT_DATA_KEY in .env.
"""

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from colleges.management.commands.create_sample_students import Command as SampleCommand
from colleges.management.commands.create_sample_students import previous_year, ua, write_transcript
from colleges.models import College, CollegeChoice, Student, StudentIdentity
from sources import college_data, transcripts
from sources.students import MissingKey, decrypt, email_fingerprint, encrypt, norm_name

STUDENTS = [
    {   # weak: 8s and 7s, no SAT, DET 115; a women's college on his list
        "name": "Oleh Kravets", "gender": "male", "school_name": "Secondary School No. 3, Kovel", "det_score": 115,
        "sat_score": None, "class_top_pct": 40, "curriculum": "no", "gpa_note": "Year 11 (2025-26), Ukrainian 12-point scale",
        "subject_grades": ua(Ukrainian_language=8, Ukrainian_literature=8, World_literature=9, English=9,
                             History_of_Ukraine=9, World_history=8, Algebra=8, Geometry=7, Physics=7, Chemistry=7,
                             Biology=8, Geography=9, Informatics=10),
        "transcript_note": "General school; we studied online for a year after the school building was damaged.",
        "major_1": "Business", "major_2": "Computer Science", "major_3": "Marketing",
        "academic_note": "Took part in a regional IT hackathon for school students (2025, no award).",
        "activities": "School football team (2021-now). I run the school's Instagram page (2024-now, 2 h/week).",
        "work_experience": "Help at my parents' stall at the town market on weekends (2022-now, 12 h/week).",
        "self_summary": "Hard-working and practical. I grew up helping at my family's market stall, so I know how to "
                        "talk to customers and count money fast. I want to learn how real businesses use technology. "
                        "I like team sports and a lively campus.",
        "colleges": ["New York University", "Babson College", "Southern Methodist University",
                     "Tulane University of Louisiana", "Villanova University", "Lehigh University",
                     "University of Richmond", "Wake Forest University", "Case Western Reserve University",
                     "University of Rochester", "Dickinson College", "Denison University", "Barnard College"],
        "other_colleges": ["Arizona State University"],
    },
    {   # below average: strong humanities, 8s in maths, SAT 1290 with a test-required college on her list
        "name": "Viktoriia Hnatiuk", "gender": "female", "school_name": "Gymnasium No. 2, Vinnytsia", "det_score": 125,
        "sat_score": 1290, "class_top_pct": 25, "curriculum": "no", "gpa_note": "Year 11 (2025-26), Ukrainian 12-point scale",
        "subject_grades": ua(Ukrainian_language=10, Ukrainian_literature=11, World_literature=11, English=11,
                             History_of_Ukraine=10, World_history=10, Law=10, Algebra=8, Geometry=8, Physics=8,
                             Chemistry=9, Biology=10, Geography=10, Informatics=9),
        "transcript_note": "Strong in languages and humanities; mathematics and physics are my weakest subjects.",
        "major_1": "Psychology", "major_2": "Education", "major_3": "Sociology",
        "academic_note": "Regional English olympiad, 3rd place (2025).",
        "activities": "Volunteer at a centre for displaced children in Vinnytsia (2022-now, 6 h/week): I run art and "
                      "English games for 8-12 year olds. Gymnasium choir (2019-now).",
        "work_experience": "Tutor two younger students in English (2024-now, 4 h/week, paid).",
        "self_summary": "Warm, patient and a good listener. Working with displaced children showed me how much a calm "
                        "adult can help after trauma, and I want to study psychology and education to do that "
                        "properly. I am shy at first but I open up in small groups. I want a small, supportive college.",
        "colleges": ["Dartmouth College", "Wellesley College", "Smith College", "Bryn Mawr College", "Oberlin College",
                     "Connecticut College", "Dickinson College", "Trinity College", "The University of the South",
                     "Bates College", "Kenyon College", "Denison University", "Franklin and Marshall College"],
        "other_colleges": ["Mount Holyoke College"],
    },
    {   # solid: every grade 10+, national economics olympiad, SAT 1410, DET 130
        "name": "Bohdan Savchuk", "gender": "male", "school_name": "Lviv Academic Gymnasium, Lviv", "det_score": 130,
        "sat_score": 1410, "class_top_pct": 10, "curriculum": "no", "gpa_note": "Year 11 (2025-26), Ukrainian 12-point scale",
        "subject_grades": ua(Ukrainian_language=11, Ukrainian_literature=10, World_literature=11, English=11,
                             History_of_Ukraine=11, World_history=11, Law=11, Algebra=11, Geometry=10, Physics=10,
                             Chemistry=10, Biology=10, Geography=11, Informatics=11, Economics=12),
        "transcript_note": "Selective gymnasium; economics taught as an extra subject.",
        "major_1": "Economics", "major_2": "Mathematics", "major_3": "Political Science",
        "academic_note": "3rd place, national economics olympiad (2025). 1st place, regional economics olympiad (2024, "
                         "2025). Junior Academy of Sciences (MAN), regional stage, 2nd place, with a paper on inflation "
                         "in wartime Ukraine (2025).",
        "activities": "President of the student parliament (2024-now, 5 h/week). Founded the school's investing and "
                      "personal-finance club (2023-now, 25 members). Bass guitar in a school band.",
        "work_experience": "Summer job at a bakery (2024 and 2025, 2 months each, 30 h/week).",
        "self_summary": "An organiser who likes numbers and people in equal measure. I run our student parliament and "
                        "started a finance club because nobody taught us how money works. I want to understand how "
                        "economies recover after war. I like debate, and I want a college where students are "
                        "ambitious but help each other.",
        "colleges": ["University of Pennsylvania", "Georgetown University", "Middlebury College", "Colgate University",
                     "Lehigh University", "Lafayette College", "Bucknell University", "University of Richmond",
                     "Washington and Lee University", "Wake Forest University", "University of Rochester",
                     "Brandeis University", "Babson College", "Villanova University", "Hamilton College"],
        "other_colleges": [],
    },
    {   # strong, STEM: international informatics olympiad medal, SAT 1550, an app with 20,000 users
        "name": "Yaroslav Kovalchuk", "gender": "male",
        "school_name": "Kharkiv Physics and Mathematics Lyceum No. 27, Kharkiv", "det_score": 145, "sat_score": 1550,
        "class_top_pct": 1, "curriculum": "no", "gpa_note": "Year 11 (2025-26), Ukrainian 12-point scale",
        "subject_grades": ua(Ukrainian_language=11, Ukrainian_literature=10, World_literature=11, English=12,
                             History_of_Ukraine=11, World_history=11, Algebra=12, Geometry=12, Physics=12,
                             Chemistry=11, Biology=10, Geography=11, Informatics=12, Astronomy=12),
        "transcript_note": "Physics and mathematics lyceum; advanced mathematics and informatics every year.",
        "major_1": "Computer Science", "major_2": "Mathematics", "major_3": "Physics",
        "academic_note": "Bronze medal, International Olympiad in Informatics (IOI) 2025. 1st place, Ukrainian "
                         "national informatics olympiad 2025; 2nd place 2024. Junior Academy of Sciences (MAN), national "
                         "stage, 1st place: a machine-learning model that predicts power outages from grid data (2025).",
        "activities": "Built an open-source app that shows air-raid alerts and shelter locations (2023-now, about "
                      "20,000 users). Teach competitive programming to younger students at the lyceum (2024-now, "
                      "3 h/week). Robotics club.",
        "work_experience": "Freelance web developer for small local businesses (2024-now, about 8 h/week).",
        "self_summary": "A builder who likes hard problems and useful results. I spend my evenings on algorithms and "
                        "my weekends fixing my alerts app when users report bugs. I am quiet in big groups but I love "
                        "working in a small team on something real. I want a college with serious computer science, "
                        "research with professors, and people who build things.",
        "colleges": ["Massachusetts Institute of Technology", "Stanford University", "California Institute of Technology",
                     "Harvey Mudd College", "Princeton University", "Harvard University", "Cornell University",
                     "Rice University", "Johns Hopkins University", "University of Chicago",
                     "Columbia University in the City of New York", "Pomona College", "Swarthmore College",
                     "Washington University in St Louis", "University of Rochester"],
        "other_colleges": ["Carnegie Mellon University"],
    },
    {   # strong, humanities: IB 42 predicted, founded a magazine, SAT 1480, no DET (English-medium school)
        "name": "Mariia Ostapenko", "gender": "female", "school_name": "Dnipro International Lyceum (IB World School), Dnipro",
        "det_score": None, "sat_score": 1480, "class_top_pct": None, "curriculum": "ib",
        "gpa_note": "IB Diploma, predicted grades (42 of 45)",
        "subject_grades": {"History HL": 7, "English A Literature HL": 7, "Economics HL": 6, "Mathematics AI SL": 6,
                           "Biology SL": 6, "Ukrainian A SL": 7, "Core (TOK/EE)": 3},
        "transcript_note": "IB school taught in English; the school does not rank students.",
        "major_1": "International Relations", "major_2": "History", "major_3": "Philosophy",
        "academic_note": "Winner, national youth essay competition on human rights (2025). Extended Essay on the "
                         "deportation of Ukrainian children during the war (grade A). Summer research assistant to a "
                         "history professor at a Kyiv university (2025).",
        "activities": "Founded and edit a bilingual online magazine where teenagers write about life during the war "
                      "(2023-now, 10 h/week; 30 writers, articles republished by national media). Secretary-General "
                      "of the school's Model UN conference (2025). Debate team captain.",
        "work_experience": "Part-time Ukrainian-English translator for a local volunteer organisation (2024-now, 5 h/week).",
        "self_summary": "A writer and a debater who wants to understand why wars start and how societies remember them. "
                        "I founded a magazine so that teenagers' voices from the war are heard. I am direct and "
                        "opinionated, I love arguing about ideas late at night, and I want a college with seminars, "
                        "great libraries and a global outlook.",
        "colleges": ["Columbia University in the City of New York", "Georgetown University", "Princeton University",
                     "Yale University", "Brown University", "Barnard College", "Wellesley College",
                     "Swarthmore College", "Amherst College", "Williams College", "Middlebury College",
                     "Tufts University", "Macalester College", "Vassar College", "Wesleyan University"],
        "other_colleges": [],
    },
]


def find_colleges(names):
    """The College for each name, by its name or its display name; an unknown name stops the command."""
    by_name = {}
    for c in College.objects.all():
        by_name[norm_name(c.name)] = c
        by_name[norm_name(college_data.display_name(c))] = c
    missing = [n for n in names if norm_name(n) not in by_name]
    if missing:
        raise CommandError(f"Not on the college list: {', '.join(missing)}")
    return [by_name[norm_name(n)] for n in names]


class Command(BaseCommand):
    help = "Create or reset five fictional students (weak to strong) for the experimental matching"

    def add_arguments(self, parser):
        parser.add_argument("--logins", metavar="PASSWORD", help="A login for each, with this password (local testing)")

    def handle(self, *args, **opts):
        samples = Student.objects.filter(cohort="sample").select_related("identity")
        existing = {decrypt(s.identity.name_encrypted): s for s in samples if hasattr(s, "identity")}
        made = []
        for data in STUDENTS:
            data = dict(data)
            name, listed, others = data.pop("name"), data.pop("colleges"), data.pop("other_colleges")
            colleges = find_colleges(listed)
            try:
                token = encrypt(name)
            except MissingKey as exc:
                raise CommandError(str(exc))
            st = existing.get(name) or Student.objects.create(cohort="sample")
            for field, value in data.items():
                setattr(st, field, value)
            st.subject_grades_prev = previous_year(st.subject_grades)
            st.gpa = None
            st.gpa, note = transcripts.compute_gpa([st.subject_grades, st.subject_grades_prev], transcripts.scale(st))
            st.submitted_at, st.choices_locked_at = st.submitted_at or timezone.now(), None
            st.attributes = {**(st.attributes or {}), "experiment": "scale"}
            st.save()
            identity, _ = StudentIdentity.objects.get_or_create(student=st)
            email = f"{name.split()[0].lower()}.experiment@example.com"
            identity.name_encrypted, identity.email_encrypted = token, encrypt(email)
            identity.email_hash = email_fingerprint(email)
            identity.save()
            st.choices.all().delete()
            CollegeChoice.objects.bulk_create(
                [CollegeChoice(student=st, college=c, rank=rank) for rank, c in enumerate(colleges, start=1)]
                + [CollegeChoice(student=st, other_name=o, rank=rank)
                   for rank, o in enumerate(others, start=len(colleges) + 1)])
            for f in st.files.all():
                f.delete()
            write_transcript(st)
            if opts["logins"]:
                SampleCommand().sample_login(st, name, opts["logins"])
            made.append(st)
        self.stdout.write(self.style.SUCCESS(f"{len(made)} experiment students ready (cohort 'sample', submitted): "
                                             + ", ".join(s.code for s in made)))
        if opts["logins"]:
            self.stdout.write("Logins (password as given): "
                              + ", ".join(s.user.username for s in made if s.user_id))
