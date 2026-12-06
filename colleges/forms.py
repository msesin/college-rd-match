from django import forms

from colleges.models import ColumnSetting, CollegeProfile


def profile_form_class(fields):
    """A ModelForm editing only the given CollegeProfile fields."""
    text_fields = {f.name for f in CollegeProfile._meta.get_fields() if f.get_internal_type() == "TextField"}
    widgets = {name: forms.Textarea(attrs={"rows": 6}) for name in fields if name in text_fields}
    return forms.modelform_factory(CollegeProfile, fields=list(fields), widgets=widgets)


class ColumnSettingForm(forms.ModelForm):
    class Meta:
        model = ColumnSetting
        fields = ["label", "description", "visible"]
        widgets = {"description": forms.Textarea(attrs={"rows": 4})}


class SubjectGradesField(forms.CharField):
    """Student.subject_grades edited as 'Subject [level]: grades' lines (sources/transcripts.parse_grades): semesters
    by position ('10 / 11 / 11': 1st, 2nd, year; any part may be empty; one grade alone is a year grade), trimesters
    and quarters labelled ('T1 A / T2 A- / Y A'), '(in progress)' after a grade that is not final. The student portal
    shows it as a grid (portal.html); staff edit the text."""

    widget = forms.Textarea(attrs={"rows": 8, "data-grades": "1",
                                   "placeholder": "Algebra: 10 / 11\nBiology: 10 / 10 / 10\nHistory of Ukraine: 12\n"
                                                  "Chemistry [Honors]: T1 A / T2 A- (in progress)"})

    STUDENT_HELP = ("Choose how your school grades that year (semesters, trimesters, quarters or a year grade only), "
                    "then give each subject's grades on your school's own scale (1 to 12, 1 to 7, A* to E, A to F, "
                    "percents and so on), and the final or year grade if there is one. The level is Honors, Advanced, "
                    "AP, IB HL or SL, A-level and so on, or empty for a regular course. School year not over? Enter "
                    "the grades you have so far and tick 'in progress' above that term. For IB, add a subject "
                    "'Core (TOK/EE)' with the bonus points as its year grade.")

    def __init__(self, *args, **kwargs):
        kwargs.pop("encoder", None)
        kwargs.pop("decoder", None)
        kwargs["required"] = False
        kwargs.setdefault("help_text", self.STUDENT_HELP)
        super().__init__(*args, **kwargs)

    def prepare_value(self, value):
        from sources.transcripts import format_grades

        return format_grades(value) if isinstance(value, dict) else value

    def to_python(self, value):
        from sources.transcripts import parse_grades

        return parse_grades(value)

    def has_changed(self, initial, data):
        from sources.transcripts import parse_grades

        return parse_grades(data) != (initial or {})
