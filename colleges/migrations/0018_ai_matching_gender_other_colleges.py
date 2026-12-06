"""The AI does the matching (decision 61): gender instead of pronouns; colleges typed in by students ("Other");
choices locked in; AIMatch and CollegeRating; the old engine's tables (MatchRun, MatchResult, VibeJudgement), the CDS
facts, the programs and every college column the AI does not use are removed.

Pronouns become gender only where they say it (she/her -> female, he/him -> male); any other answer is left empty, so
the student chooses their gender on the form.
"""

import django.db.models.deletion
from django.db import migrations, models


def pronouns_to_gender(apps, schema_editor):
    Student = apps.get_model("colleges", "Student")
    for old, new in (("she", "female"), ("he", "male")):
        Student.objects.using(schema_editor.connection.alias).filter(pronouns=old).update(gender=new)


def gender_to_pronouns(apps, schema_editor):
    Student = apps.get_model("colleges", "Student")
    for old, new in (("female", "she"), ("male", "he")):
        Student.objects.using(schema_editor.connection.alias).filter(gender=old).update(pronouns=new)


OLD_COLUMNS = ["det", "sat", "gpa", "transcript_perf", "programs", "apib", "olympiad", "hubspot", "hubspot_feedback",
               "full_rides", "intl_aid", "ugs_avg", "student_body", "ugs_applicants"]
OLD_VIBE_TEXT = ("Key traits of the students the college wants (100 words max). Answer from a context-free Claude model "
                 "acting as director of admissions, given HubSpot notes when the college has any. Will be matched to "
                 "students' self-summaries.")
NEW_VIBE_TEXT = ("What the college looks for in a student (100 words max): the AI compares it with each student's "
                 "application. Written by Claude acting as the college's director of admissions "
                 "(generate_college_answers); edit it here.")


def dashboard_columns(apps, schema_editor):
    """The dashboard keeps the vibe (its description updated, unless the team changed it) and gets "UGS students
    applying"; the settings of the removed columns go."""
    ColumnSetting = apps.get_model("colleges", "ColumnSetting")
    ColumnSetting.objects.using(schema_editor.connection.alias).filter(key__in=OLD_COLUMNS).delete()
    ColumnSetting.objects.using(schema_editor.connection.alias).filter(key="vibe", description=OLD_VIBE_TEXT).update(description=NEW_VIBE_TEXT)


class Migration(migrations.Migration):

    dependencies = [
        ("colleges", "0017_weighted_gpa_semester_grades"),
    ]

    operations = [
        migrations.CreateModel(
            name="AIMatch",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "status",
                    models.CharField(
                        choices=[
                            ("pending", "Running"),
                            ("done", "Done"),
                            ("failed", "Failed"),
                        ],
                        default="pending",
                        max_length=8,
                    ),
                ),
                (
                    "reason",
                    models.CharField(
                        blank=True,
                        help_text="Why it ran: submit, update, retry, staff, command",
                        max_length=32,
                    ),
                ),
                ("model", models.CharField(blank=True, max_length=64)),
                ("prompt_version", models.PositiveSmallIntegerField(default=0)),
                (
                    "input_hash",
                    models.CharField(
                        db_index=True,
                        help_text="Changes when the student's answers, a college or the prompt change",
                        max_length=64,
                    ),
                ),
                (
                    "sent",
                    models.TextField(
                        blank=True,
                        help_text="What was sent about the student (no name or contacts)",
                    ),
                ),
                (
                    "academic_level",
                    models.CharField(
                        blank=True,
                        choices=[
                            ("excellent_academically", "Excellent academically"),
                            ("solid_academically", "Solid academically"),
                            ("weak_academically", "Weak academically"),
                        ],
                        max_length=24,
                    ),
                ),
                ("academic_reason", models.TextField(blank=True)),
                (
                    "response",
                    models.JSONField(
                        blank=True,
                        help_text="The model's answer, as it came",
                        null=True,
                    ),
                ),
                (
                    "usage",
                    models.JSONField(
                        blank=True, default=dict, help_text="Tokens, seconds"
                    ),
                ),
                ("error", models.TextField(blank=True)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("finished_at", models.DateTimeField(blank=True, null=True)),
            ],
            options={
                "ordering": ["-created_at", "-id"],
            },
        ),
        migrations.CreateModel(
            name="CollegeRating",
            fields=[
                (
                    "id",
                    models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                (
                    "other_name",
                    models.CharField(
                        blank=True,
                        help_text="A college the student typed in",
                        max_length=200,
                    ),
                ),
                (
                    "likelihood",
                    models.CharField(
                        choices=[
                            ("high", "High"),
                            ("medium", "Medium"),
                            ("low", "Low"),
                        ],
                        max_length=8,
                    ),
                ),
                (
                    "excluded",
                    models.BooleanField(
                        default=False,
                        help_text="A hard rule rules it out (SAT, gender)",
                    ),
                ),
                (
                    "comment",
                    models.TextField(
                        blank=True,
                        help_text="On the likelihood and the fit, 100 words or less",
                    ),
                ),
                (
                    "fit_rank",
                    models.PositiveSmallIntegerField(
                        blank=True,
                        help_text="Place in the AI's ranking, 1 = strongest fit; empty if excluded",
                        null=True,
                    ),
                ),
            ],
            options={
                "ordering": ["match", "fit_rank"],
            },
        ),
        migrations.RemoveIndex(
            model_name="fact",
            name="colleges_fa_college_c58d40_idx",
        ),
        migrations.RemoveConstraint(
            model_name="fact",
            name="unique_fact_per_record",
        ),
        migrations.RemoveConstraint(
            model_name="matchresult",
            name="one_result_per_college",
        ),
        migrations.RemoveConstraint(
            model_name="program",
            name="unique_program_per_source",
        ),
        migrations.RemoveConstraint(
            model_name="vibejudgement",
            name="one_vibe_judgement",
        ),
        migrations.RemoveConstraint(
            model_name="collegechoice",
            name="one_choice_per_college",
        ),
        migrations.RemoveField(
            model_name="aianswer",
            name="context_sent",
        ),
        migrations.RemoveField(
            model_name="aianswer",
            name="notes_used",
        ),
        migrations.RemoveField(
            model_name="college",
            name="has_cds",
        ),
        migrations.RemoveField(
            model_name="college",
            name="hubspot_company_ids",
        ),
        migrations.RemoveField(
            model_name="college",
            name="latest_cds_year",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="apib_preference",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="apib_rationale",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="det_minimum",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="det_note",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="det_recommended",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="full_rides",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="full_rides_note",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="full_rides_scope",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="full_rides_url",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="gpa_375_pct",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="gpa_average",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="gpa_note",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="hubspot_feedback",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="intl_aid_note",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="intl_aid_students",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="intl_aid_total",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="olympiad_preference",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="olympiad_rationale",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="sat_median",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="sat_minimum",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="sat_note",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="sat_p25",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="sat_p30",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="sat_p70",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="sat_p75",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="student_body",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="test_policy",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="top10_pct",
        ),
        migrations.RemoveField(
            model_name="collegeprofile",
            name="ugs_capacity",
        ),
        migrations.RemoveField(
            model_name="student",
            name="academic_tier",
        ),
        migrations.RemoveField(
            model_name="student",
            name="ec_level",
        ),
        migrations.AddField(
            model_name="student",
            name="gender",
            field=models.CharField(
                blank=True,
                choices=[("female", "Female"), ("male", "Male"), ("other", "Other")],
                max_length=8,
                verbose_name="Gender",
            ),
        ),
        migrations.RunPython(pronouns_to_gender, gender_to_pronouns),
        migrations.RemoveField(
            model_name="student",
            name="pronouns",
        ),
        migrations.RemoveField(
            model_name="student",
            name="school_type",
        ),
        migrations.RemoveField(
            model_name="student",
            name="volunteer_level",
        ),
        migrations.RemoveField(
            model_name="student",
            name="work_level",
        ),
        migrations.RemoveField(
            model_name="studentfile",
            name="needs_verification",
        ),
        migrations.AddField(
            model_name="collegechoice",
            name="other_name",
            field=models.CharField(
                blank=True,
                help_text="A college the student typed in because it is not on UGS's list",
                max_length=200,
                verbose_name="College typed in",
            ),
        ),
        migrations.AddField(
            model_name="student",
            name="choices_locked_at",
            field=models.DateTimeField(
                blank=True,
                help_text="When the student locked in their college list (they are applying there); empty while they edit it",
                null=True,
                verbose_name="Choices locked in",
            ),
        ),
        migrations.AlterField(
            model_name="aianswer",
            name="question",
            field=models.CharField(help_text="vibe", max_length=32),
        ),
        migrations.AlterField(
            model_name="collegechoice",
            name="college",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="student_choices",
                to="colleges.college",
            ),
        ),
        migrations.AlterField(
            model_name="collegeprofile",
            name="vibe",
            field=models.TextField(
                blank=True,
                help_text="What the college looks for in a student (100 words or less)",
                verbose_name="College vibe",
            ),
        ),
        migrations.AlterField(
            model_name="fieldhistory",
            name="detail",
            field=models.TextField(
                blank=True, help_text="Which document, model or person"
            ),
        ),
        migrations.AlterField(
            model_name="fieldhistory",
            name="source",
            field=models.CharField(help_text="ai, ugs, manual", max_length=32),
        ),
        migrations.AlterField(
            model_name="sourcerecord",
            name="college",
            field=models.ForeignKey(
                blank=True,
                help_text="Empty when the record is not about one college",
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="records",
                to="colleges.college",
            ),
        ),
        migrations.AlterField(
            model_name="sourcerecord",
            name="external_id",
            field=models.CharField(
                help_text="Stable ID within the source", max_length=255
            ),
        ),
        migrations.AlterField(
            model_name="sourcerecord",
            name="is_primary",
            field=models.BooleanField(default=True),
        ),
        migrations.AlterField(
            model_name="sourcerecord",
            name="kind",
            field=models.CharField(
                db_index=True, help_text="e.g. ugs_admissions_results", max_length=64
            ),
        ),
        migrations.AlterField(
            model_name="sourcerecord",
            name="parse_status",
            field=models.CharField(
                blank=True, help_text="ok, partial, failed", max_length=32
            ),
        ),
        migrations.AlterField(
            model_name="sourcerecord",
            name="source",
            field=models.CharField(db_index=True, help_text="ugs, ...", max_length=32),
        ),
        migrations.AlterField(
            model_name="student",
            name="gpa",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                help_text="Unweighted, on a 4.0 scale",
                max_digits=4,
                null=True,
                verbose_name="GPA (4.0 scale)",
            ),
        ),
        migrations.AlterField(
            model_name="student",
            name="gpa_weighted",
            field=models.DecimalField(
                blank=True,
                decimal_places=2,
                help_text="As printed on a US transcript (AP/honors bonus included)",
                max_digits=4,
                null=True,
                verbose_name="Weighted GPA",
            ),
        ),
        migrations.AlterField(
            model_name="student",
            name="subject_grades_prev",
            field=models.JSONField(
                blank=True,
                default=dict,
                help_text="The year before, on the same scale.",
                verbose_name="Grades by subject (previous year)",
            ),
        ),
        migrations.AlterField(
            model_name="student",
            name="submitted_at",
            field=models.DateTimeField(
                blank=True,
                help_text="When the student first submitted the form",
                null=True,
            ),
        ),
        migrations.AlterField(
            model_name="studentfile",
            name="ocr",
            field=models.JSONField(
                blank=True,
                default=dict,
                help_text="What the AI read from the file (sources/transcripts.py): model, grades by year",
                verbose_name="Transcript reading",
            ),
        ),
        migrations.AddConstraint(
            model_name="collegechoice",
            constraint=models.UniqueConstraint(
                condition=models.Q(("college__isnull", False)),
                fields=("student", "college"),
                name="one_choice_per_college",
            ),
        ),
        migrations.AddConstraint(
            model_name="collegechoice",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("college__isnull", False), ("other_name", "")),
                    models.Q(
                        ("college__isnull", True),
                        models.Q(("other_name", ""), _negated=True),
                    ),
                    _connector="OR",
                ),
                name="a_college_or_a_typed_name",
            ),
        ),
        migrations.AddField(
            model_name="aimatch",
            name="student",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="ai_matches",
                to="colleges.student",
            ),
        ),
        migrations.AddField(
            model_name="collegerating",
            name="college",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="ai_ratings",
                to="colleges.college",
            ),
        ),
        migrations.AddField(
            model_name="collegerating",
            name="match",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="ratings",
                to="colleges.aimatch",
            ),
        ),
        migrations.RemoveField(
            model_name="fact",
            name="college",
        ),
        migrations.RemoveField(
            model_name="fact",
            name="record",
        ),
        migrations.RemoveField(
            model_name="matchresult",
            name="college",
        ),
        migrations.RemoveField(
            model_name="matchresult",
            name="run",
        ),
        migrations.RemoveField(
            model_name="matchresult",
            name="student",
        ),
        migrations.RemoveField(
            model_name="program",
            name="college",
        ),
        migrations.RemoveField(
            model_name="vibejudgement",
            name="college",
        ),
        migrations.RemoveField(
            model_name="vibejudgement",
            name="student",
        ),
        migrations.RemoveField(
            model_name="collegechoice",
            name="blurb",
        ),
        migrations.AddConstraint(
            model_name="collegerating",
            constraint=models.UniqueConstraint(
                condition=models.Q(("college__isnull", False)),
                fields=("match", "college"),
                name="one_rating_per_college",
            ),
        ),
        migrations.DeleteModel(
            name="Fact",
        ),
        migrations.DeleteModel(
            name="MatchRun",
        ),
        migrations.DeleteModel(
            name="MatchResult",
        ),
        migrations.DeleteModel(
            name="Program",
        ),
        migrations.DeleteModel(
            name="VibeJudgement",
        ),
        migrations.RunPython(dashboard_columns, migrations.RunPython.noop),
    ]
