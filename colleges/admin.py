from django import forms
from django.contrib import admin

from colleges.models import (AIAnswer, AIMatch, College, CollegeProfile, CollegeRating, ColumnSetting, FieldHistory,
                             SourceRecord, Student, StudentFile, StudentIdentity)
from sources import students


@admin.register(College)
class CollegeAdmin(admin.ModelAdmin):
    list_display = ["name", "unitid", "list_name", "city", "state"]
    list_filter = ["state"]
    search_fields = ["name", "list_name", "unitid"]


@admin.register(SourceRecord)
class SourceRecordAdmin(admin.ModelAdmin):
    list_display = ["title", "college", "source", "kind", "period", "parse_status", "fetched_at"]
    list_filter = ["source", "kind", "parse_status"]
    search_fields = ["title", "external_id", "college__name"]
    readonly_fields = ["fetched_at", "updated_at", "checksum"]
    raw_id_fields = ["college"]


@admin.register(CollegeProfile)
class CollegeProfileAdmin(admin.ModelAdmin):
    list_display = ["college", "vibe"]
    search_fields = ["college__name"]


@admin.register(FieldHistory)
class FieldHistoryAdmin(admin.ModelAdmin):
    list_display = ["created_at", "college", "field", "value", "source", "user"]
    list_filter = ["source", "field"]
    search_fields = ["college__name", "value", "detail"]


@admin.register(ColumnSetting)
class ColumnSettingAdmin(admin.ModelAdmin):
    list_display = ["key", "label", "position", "visible"]
    list_editable = ["label", "position", "visible"]


@admin.register(AIAnswer)
class AIAnswerAdmin(admin.ModelAdmin):
    list_display = ["created_at", "college", "question", "model"]
    list_filter = ["question", "model"]
    search_fields = ["college__name"]


class StudentAdminForm(forms.ModelForm):
    """Name and email are typed in plain text here and stored encrypted."""

    name = forms.CharField(required=False, help_text="Stored encrypted; never sent to AI models.")
    email = forms.EmailField(required=False, help_text="Stored encrypted; never sent to AI models.")

    class Meta:
        model = Student
        fields = ["cohort", "submitted_at", "choices_locked_at", "gender", "det_score", "sat_score", "curriculum",
                  "subject_grades", "subject_grades_prev", "gpa", "gpa_note", "class_top_pct", "transcript_note",
                  "major_1", "major_2", "major_3", "academic_note", "activities", "work_experience", "self_summary",
                  "attributes", "notes"]

    ROLES = [("", "Applicant"), ("tester", "Tester"), ("beta", "Beta tester")]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # The role, as the Students tab's filter says it: a tester is not counted anywhere and not on the Google Sheet
        roles = list(self.ROLES)
        if self.instance.cohort not in dict(roles):
            roles.append((self.instance.cohort, self.instance.cohort))   # e.g. "sample": kept as it is
        self.fields["cohort"] = forms.ChoiceField(
            label="Role", choices=roles, required=False, initial=self.instance.cohort,
            help_text="Tester: left out of \"UGS students applying\" and the team's Google Sheet.")
        identity = getattr(self.instance, "identity", None) if self.instance.pk else None
        if identity:
            self.fields["name"].initial = students.decrypt(identity.name_encrypted)
            self.fields["email"].initial = students.decrypt(identity.email_encrypted)

    def clean(self):
        cleaned = super().clean()
        if (cleaned.get("name") or cleaned.get("email")) and not __import__("os").environ.get("STUDENT_DATA_KEY"):
            raise forms.ValidationError("STUDENT_DATA_KEY is not set in .env, so names cannot be stored.")
        return cleaned


class StudentFileInline(admin.TabularInline):
    model = StudentFile
    extra = 0
    fields = ["kind", "original_name", "file_path", "reading", "added_at"]
    readonly_fields = ["added_at", "reading"]

    @admin.display(description="Transcript reading")
    def reading(self, obj):
        r = obj.ocr or {}
        if not r:
            return "-"
        years = ", ".join(f"{y['label']} ({len(y['subjects'])} subjects)" for y in r.get("years") or [])
        return f"{r.get('status')} by {r.get('model') or '-'}" + (f": {years}" if years else "")


@admin.register(StudentFile)
class StudentFileAdmin(admin.ModelAdmin):
    list_display = ["student", "original_name", "added_at"]
    list_filter = ["kind"]
    fields = ["student", "kind", "original_name", "file_path", "ocr", "added_at"]
    readonly_fields = ["student", "file_path", "added_at", "ocr"]
    search_fields = ["student__code", "original_name"]


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    form = StudentAdminForm
    list_display = ["code", "cohort", "submitted_at", "choices_locked_at", "updated_at"]  # names deliberately not listed
    search_fields = ["code", "cohort"]
    readonly_fields = ["code"]
    inlines = [StudentFileInline]

    # Deleting in the admin also removes files on disk and the login account.
    def delete_model(self, request, obj):
        from sources.students import delete_student

        delete_student(obj)

    def delete_queryset(self, request, queryset):
        from sources.students import delete_student

        for obj in queryset:
            delete_student(obj)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        identity, _ = StudentIdentity.objects.get_or_create(student=obj)
        identity.name_encrypted = students.encrypt(form.cleaned_data.get("name") or "")
        email = students.normalise_email(form.cleaned_data.get("email") or "")
        identity.email_encrypted = students.encrypt(email)
        identity.email_hash = students.email_fingerprint(email) if email else ""  # lets the student sign up
        identity.save()


class CollegeRatingInline(admin.TabularInline):
    model = CollegeRating
    extra = 0
    fields = ["fit_rank", "college", "other_name", "likelihood", "excluded", "comment"]
    readonly_fields = fields
    can_delete = False


@admin.register(AIMatch)
class AIMatchAdmin(admin.ModelAdmin):
    """Read-only: the AI's runs, as they came (the Match tab shows them for counselors)."""
    list_display = ["created_at", "student", "status", "reason", "model", "academic_level"]
    list_filter = ["status", "reason", "model"]
    search_fields = ["student__code"]
    readonly_fields = ["student", "status", "reason", "model", "prompt_version", "input_hash", "sent", "academic_level",
                       "academic_reason", "response", "usage", "error", "created_at", "finished_at"]
    inlines = [CollegeRatingInline]
