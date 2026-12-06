"""Saved fit overviews of students with an SAT of 1400-1499: the SAT advice as a suggestion (Mykhailo, 2026-10-31;
new runs: ai_match_fit.consider_without_sat(overview=True)). "send it only where" becomes "consider sending it only
where", "at or below" the score "close to or below". Not reversible: the old wording is not needed."""

import re

from django.db import migrations

SEND_RE = re.compile(r"(?<![Cc]onsider )\b([Ss])end (it|the SAT|your SAT|your score) (only )?(?=where|to colleges|wherever)")


def reword(text):
    if not text:
        return text
    text = SEND_RE.sub(lambda m: ("Consider" if m.group(1) == "S" else "consider") + f" sending {m.group(2)} "
                       + (m.group(3) or ""), text)
    return re.sub(r"\bat or below\b", "close to or below", text)


def forwards(apps, schema_editor):
    db = schema_editor.connection.alias
    AIMatch = apps.get_model("colleges", "AIMatch")
    for match in AIMatch.objects.using(db).filter(engine="fit", student__sat_score__gte=1400,
                                                  student__sat_score__lte=1499):
        response = match.response if isinstance(match.response, dict) else None
        if response and response.get("overview") and reword(response["overview"]) != response["overview"]:
            AIMatch.objects.using(db).filter(pk=match.pk).update(
                response={**response, "overview": reword(response["overview"])})


class Migration(migrations.Migration):
    dependencies = [("colleges", "0028_score_checks")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
