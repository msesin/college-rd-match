"""Saved fit results of students with an SAT of 1400-1499: "apply without the SAT" becomes "consider applying without
the SAT" (Mykhailo, 2026-10-31; new runs: ai_match_fit.consider_without_sat). The comments, the overview and the copy
of each comment in the saved answer. Not reversible: the old wording is not needed."""

import re

from django.db import migrations

CONSIDER_RE = re.compile(r"(?<![Cc]onsider )\b([Aa])pply without (?=(?:the |your )?SAT\b|it\b)")


def reword(text):
    if not text:
        return text
    return CONSIDER_RE.sub(lambda m: ("Consider" if m.group(1) == "A" else "consider") + " applying without ", text)


def forwards(apps, schema_editor):
    db = schema_editor.connection.alias
    AIMatch = apps.get_model("colleges", "AIMatch")
    CollegeRating = apps.get_model("colleges", "CollegeRating")
    for match in AIMatch.objects.using(db).filter(engine="fit", student__sat_score__gte=1400,
                                                  student__sat_score__lte=1499):
        for r in CollegeRating.objects.using(db).filter(match=match).exclude(comment=""):
            new = reword(r.comment)
            if new != r.comment:
                CollegeRating.objects.using(db).filter(pk=r.pk).update(comment=new)
        response = match.response or {}
        if not isinstance(response, dict):
            continue
        changed = dict(response)
        changed["overview"] = reword(response.get("overview") or "")
        if isinstance(response.get("colleges"), dict):
            changed["colleges"] = {k: ({**v, "comment": reword(v.get("comment") or "")} if isinstance(v, dict) else v)
                                   for k, v in response["colleges"].items()}
        if changed != response:
            AIMatch.objects.using(db).filter(pk=match.pk).update(response=changed)


class Migration(migrations.Migration):
    dependencies = [("colleges", "0025_aimatch_worker")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
