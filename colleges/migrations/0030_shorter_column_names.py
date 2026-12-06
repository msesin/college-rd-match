"""Decision 90: shorter dashboard column names that fit on one line, and the plainer descriptions of decision 89.
Only a column whose name or description is still the old default changes (one edited by a counselor stays)."""

from django.db import migrations

# key: (old label, new label, old description, new description)
CHANGES = {
    'facts_tests': ('SAT policy and range', 'SAT',
        "The college's SAT policy (required, preferred, optional or blind) and the SAT 25th-75th percentiles of its admitted class. The matching drops test-required colleges for a student below 1400, and compares the student's SAT with the range for the SAT part of the fit. From the first version's research (import_college_facts); read-only.",
        "The college's SAT policy (required, preferred, optional or blind) and the SAT 25th-75th percentiles of its admitted class. The matching drops test-required colleges for a student below 1400, and compares the student's SAT with the range for the SAT part of the fit. From the first version's research (import_college_facts). Read-only."),
    'facts_majors': ('Majors offered', 'Majors',
        "How many majors the college awarded bachelor's degrees in (IPEDS 2023), and its best Niche program rankings. The fit engine matches each student's majors with these. Read-only.",
        "How many majors the college awarded bachelor's degrees in (IPEDS 2023), and its best Niche program rankings. The fit engine matches each student's majors with these. Read-only."),
    'vibe': ('College vibe', 'Vibe',
        "What the college looks for in a student (100 words max): the AI compares it with each student's application. Written by Claude acting as the college's director of admissions (generate_college_answers); edit it here.",
        "What the college looks for in a student (100 words max). The AI compares it with each student's application. Written by Claude acting as the college's director of admissions (generate_college_answers), and editable here."),
    'apib': ('AP/IB/A-levels preference', 'AP/IB preference',
        'Whether the college favours IB/AP/A-levels schools over national-curriculum schools, and why. For counselors only: not sent to the AI that rates students.',
        'Whether the college favours IB/AP/A-levels schools over national-curriculum schools, and why. For counselors only, not sent to the AI that rates students.'),
    'olympiad': ('Olympiads & research', 'Olympiads',
        'Whether the college looks for academic stars (olympiads, research) or a strong all-round applicant such as a social activist would be competitive. For counselors only: not sent to the AI that rates students.',
        'Whether the college looks for academic stars (olympiads, research) or a strong all-round applicant such as a social activist would be competitive. For counselors only, not sent to the AI that rates students.'),
    'hubspot_feedback': ('HubSpot AI feedback', 'HubSpot check',
        "Fact-check of the college's HubSpot notes by Claude: which claims agree with what is known about the college, which look wrong or outdated, and why. Empty when the college has no HubSpot notes. For counselors only.",
        "Claude's fact-check of the college's HubSpot notes, showing which claims agree with what is known about the college, which look wrong or outdated, and why. Empty when the college has no HubSpot notes. For counselors only."),
    'applying': ('UGS students applying', 'Applying',
        'How many UGS students have locked in a list with this college ("Lock in your choices"), and how many more have it on their list without locking it in yet. Students see the first number.',
        'UGS students applying. How many have locked in a list with this college ("Lock in your choices"), and how many more have it on their list without locking it in yet. Students see the first number.'),
}


def forward(apps, schema_editor, back=False):
    ColumnSetting = apps.get_model("colleges", "ColumnSetting")
    for key, (old_label, new_label, old_desc, new_desc) in CHANGES.items():
        if back:
            old_label, new_label, old_desc, new_desc = new_label, old_label, new_desc, old_desc
        for s in ColumnSetting.objects.filter(key=key):
            changed = []
            if s.label == old_label and old_label != new_label:
                s.label = new_label
                changed.append("label")
            if s.description == old_desc and old_desc != new_desc:
                s.description = new_desc
                changed.append("description")
            if changed:
                s.save(update_fields=changed)


def backward(apps, schema_editor):
    forward(apps, schema_editor, back=True)


class Migration(migrations.Migration):
    dependencies = [("colleges", "0029_consider_sending_the_sat")]
    operations = [migrations.RunPython(forward, backward)]
