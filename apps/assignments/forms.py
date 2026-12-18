"""Forms for Campus360 Phase 5 Study Materials, Assignments, and Submissions."""
from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError

from apps.academics.models import AcademicYear, Department, Section, Semester, Subject
from apps.accounts.scoping import (
    get_hod_department,
    scope_departments_queryset,
    scope_sections_queryset,
    scope_subjects_queryset,
)
from apps.assignments.models import Assignment, StudyMaterial
from apps.assignments.storage import validate_uploaded_academic_file


class StudyMaterialUploadForm(forms.ModelForm):
    """Upload study material with private storage and strict type/size validation."""

    class Meta:
        model = StudyMaterial
        fields = [
            "department",
            "semester",
            "section",
            "subject",
            "title",
            "material_type",
            "description",
            "file",
            "is_published",
        ]

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.filter(is_archived=False, is_active=True)
        self.fields["semester"].queryset = Semester.objects.filter(is_archived=False)
        self.fields["section"].queryset = Section.objects.filter(is_archived=False, is_active=True)
        self.fields["section"].required = False
        self.fields["section"].empty_label = "All Sections Taking Subject"
        self.fields["subject"].queryset = Subject.objects.filter(is_archived=False, is_active=True)

        if user is not None and user.role == user.Role.FACULTY:
            self.fields["department"].queryset = scope_departments_queryset(user)
            self.fields["section"].queryset = scope_sections_queryset(user)
            self.fields["subject"].queryset = scope_subjects_queryset(user)
        elif user is not None and user.role == user.Role.HOD:
            dept = get_hod_department(user)
            if dept is not None:
                self.fields["department"].queryset = Department.objects.filter(pk=dept.pk)
                self.fields["section"].queryset = Section.objects.filter(course__department=dept, is_archived=False)
                self.fields["subject"].queryset = Subject.objects.filter(department=dept, is_archived=False)

    def clean_file(self):
        uploaded = self.cleaned_data.get("file")
        orig, size, ctype = validate_uploaded_academic_file(
            uploaded,
            allowed_extensions=settings.ALLOWED_MATERIAL_EXTENSIONS,
        )
        self._file_meta = (orig, size, ctype)
        return uploaded


class AssignmentCreateForm(forms.ModelForm):
    """Create a section assignment with submission deadline and optional attachment."""

    class Meta:
        model = Assignment
        fields = [
            "department",
            "academic_year",
            "semester",
            "section",
            "subject",
            "title",
            "description",
            "max_marks",
            "due_at",
            "allow_late_submission",
            "attachment",
            "is_published",
        ]
        widgets = {
            "due_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "description": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.filter(is_archived=False, is_active=True)
        self.fields["academic_year"].queryset = AcademicYear.objects.filter(is_archived=False)
        self.fields["semester"].queryset = Semester.objects.filter(is_archived=False)
        self.fields["section"].queryset = Section.objects.filter(is_archived=False, is_active=True)
        self.fields["subject"].queryset = Subject.objects.filter(is_archived=False, is_active=True)
        self.fields["attachment"].required = False

        if user is not None and user.role == user.Role.FACULTY:
            self.fields["department"].queryset = scope_departments_queryset(user)
            self.fields["section"].queryset = scope_sections_queryset(user)
            self.fields["subject"].queryset = scope_subjects_queryset(user)
        elif user is not None and user.role == user.Role.HOD:
            dept = get_hod_department(user)
            if dept is not None:
                self.fields["department"].queryset = Department.objects.filter(pk=dept.pk)
                self.fields["section"].queryset = Section.objects.filter(course__department=dept, is_archived=False)
                self.fields["subject"].queryset = Subject.objects.filter(department=dept, is_archived=False)

    def clean_attachment(self):
        uploaded = self.cleaned_data.get("attachment")
        if not uploaded:
            self._att_meta = ("", 0, "")
            return uploaded
        self._att_meta = validate_uploaded_academic_file(
            uploaded,
            allowed_extensions=settings.ALLOWED_MATERIAL_EXTENSIONS,
        )
        return uploaded

    def clean_max_marks(self):
        val = self.cleaned_data.get("max_marks")
        if val is not None and val <= 0:
            raise ValidationError("Maximum marks must be positive.")
        return val


class AssignmentSubmissionUploadForm(forms.Form):
    """Student submission form with strict extension and file-size guards."""

    file = forms.FileField(help_text="Allowed: PDF, DOC/DOCX, TXT, CSV, ZIP, PNG, JPG (max 10 MB).")
    submission_notes = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Optional notes for your instructor..."}),
    )

    def clean_file(self):
        uploaded = self.cleaned_data.get("file")
        self._file_meta = validate_uploaded_academic_file(
            uploaded,
            allowed_extensions=settings.ALLOWED_SUBMISSION_EXTENSIONS,
        )
        return uploaded


class SubmissionEvaluateForm(forms.Form):
    """Faculty evaluation form with marks validation against assignment.max_marks."""

    marks_obtained = forms.DecimalField(max_digits=6, decimal_places=2, min_value=0)
    status = forms.ChoiceField(
        choices=[
            ("EVALUATED", "Evaluated"),
            ("RESUBMIT_REQUESTED", "Resubmission Requested"),
        ]
    )
    feedback = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Constructive academic feedback..."}),
    )

    def __init__(self, *args, max_marks=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.max_marks = max_marks

    def clean_marks_obtained(self):
        val = self.cleaned_data.get("marks_obtained")
        if self.max_marks is not None and val is not None and val > self.max_marks:
            raise ValidationError(f"Marks cannot exceed maximum assignment marks ({self.max_marks}).")
        return val
