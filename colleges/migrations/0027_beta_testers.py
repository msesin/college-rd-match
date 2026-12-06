"""Every student account so far is a beta tester (Mykhailo, 2026-10-31; decision 80): cohort "beta", shown as "Beta
tester" on the counselors' pages, never counted in "UGS students applying". Students who sign up after this are
applicants (cohort empty). The fictional samples and the tester addresses keep their cohorts. Runs once."""

from django.db import migrations


def forwards(apps, schema_editor):
    Student = apps.get_model("colleges", "Student")
    Student.objects.using(schema_editor.connection.alias).exclude(cohort__in=("sample", "tester")).update(cohort="beta")


class Migration(migrations.Migration):
    dependencies = [("colleges", "0026_consider_applying_without_sat")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
