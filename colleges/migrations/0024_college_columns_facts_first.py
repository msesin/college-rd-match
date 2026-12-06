"""The Colleges table's columns in the new order (decision 77): the SAT, DET and majors offered first, UGS students
applying last. Data only: the column settings (labels, descriptions, hidden columns) are kept."""

from django.db import migrations

ORDER = ["facts_tests", "facts_det", "facts_majors", "vibe", "apib", "olympiad", "hubspot", "hubspot_feedback",
         "applying"]


def facts_first(apps, schema_editor):
    ColumnSetting = apps.get_model("colleges", "ColumnSetting").objects.using(schema_editor.connection.alias)
    others = [s.key for s in ColumnSetting.order_by("position", "key") if s.key not in ORDER]
    for position, key in enumerate(ORDER[:-1] + others + ORDER[-1:]):
        ColumnSetting.filter(key=key).update(position=position)


class Migration(migrations.Migration):

    dependencies = [
        ("colleges", "0023_typed_in_colleges"),
    ]

    operations = [
        migrations.RunPython(facts_first, migrations.RunPython.noop),
    ]
