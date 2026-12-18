"""Forms for Campus360 Phase 5 Examination Creation, Bulk CSV Upload, and Grading Config."""
from django import forms
from django.core.exceptions import ValidationError

from apps.academics.models import AcademicYear, Course, Department, Section, Semester, Subject
from apps.examinations.models import Examination, GradeScaleBand, GradingScheme


class ExaminationCreateForm(forms.ModelForm):
    """Create or edit an internal or semester examination with marks validation."""

    class Meta:
        model = Examination
        fields = [
            "department",
            "academic_year",
            "semester",
            "course",
            "section",
            "subject",
            "title",
            "exam_type",
            "exam_date",
            "start_time",
            "end_time",
            "venue",
            "max_marks",
            "passing_marks",
        ]
        widgets = {
            "exam_date": forms.DateInput(attrs={"type": "date"}),
            "start_time": forms.TimeInput(attrs={"type": "time"}),
            "end_time": forms.TimeInput(attrs={"type": "time"}),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        self.fields["department"].queryset = Department.objects.filter(is_archived=False, is_active=True)
        self.fields["academic_year"].queryset = AcademicYear.objects.filter(is_archived=False)
        self.fields["semester"].queryset = Semester.objects.filter(is_archived=False)
        self.fields["course"].queryset = Course.objects.filter(is_archived=False, is_active=True)
        self.fields["section"].queryset = Section.objects.filter(is_archived=False, is_active=True)
        self.fields["subject"].queryset = Subject.objects.filter(is_archived=False, is_active=True)

        if user is not None and user.role == user.Role.FACULTY:
            from apps.accounts.scoping import (
                scope_departments_queryset,
                scope_sections_queryset,
                scope_subjects_queryset,
            )

            self.fields["department"].queryset = scope_departments_queryset(user)
            self.fields["section"].queryset = scope_sections_queryset(user)
            self.fields["subject"].queryset = scope_subjects_queryset(user)
        elif user is not None and user.role == user.Role.HOD:
            from apps.accounts.scoping import get_hod_department

            dept = get_hod_department(user)
            if dept is not None:
                self.fields["department"].queryset = Department.objects.filter(pk=dept.pk)
                self.fields["course"].queryset = Course.objects.filter(department=dept, is_archived=False)
                self.fields["section"].queryset = Section.objects.filter(course__department=dept, is_archived=False)
                self.fields["subject"].queryset = Subject.objects.filter(department=dept, is_archived=False)

    def clean(self):
        cleaned = super().clean()
        max_m = cleaned.get("max_marks")
        pass_m = cleaned.get("passing_marks")
        if max_m is not None and max_m <= 0:
            self.add_error("max_marks", "Maximum marks must be greater than zero.")
        if max_m is not None and pass_m is not None and (pass_m < 0 or pass_m > max_m):
            self.add_error("passing_marks", "Passing marks must be between 0 and maximum marks.")
        start_t = cleaned.get("start_time")
        end_t = cleaned.get("end_time")
        if start_t and end_t and end_t <= start_t:
            self.add_error("end_time", "End time must be after start time.")
        return cleaned


class BulkMarksCSVUploadForm(forms.Form):
    """Upload a CSV file containing register_number, marks_obtained, is_absent, and remarks."""

    csv_file = forms.FileField(help_text="UTF-8 CSV with columns: register_number,marks_obtained,is_absent,remarks")

    def clean_csv_file(self):
        f = self.cleaned_data["csv_file"]
        if not f.name.lower().endswith(".csv"):
            raise ValidationError("Only .csv files are accepted for bulk marks upload.")
        if f.size > 2 * 1024 * 1024:
            raise ValidationError("CSV file exceeds the 2 MB limit.")
        return f


class GradingSchemeForm(forms.ModelForm):
    """Create or update an institutional or department-level grading scheme."""

    class Meta:
        model = GradingScheme
        fields = ["name", "department", "max_grade_point", "description", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.filter(is_archived=False, is_active=True)
        self.fields["department"].required = False
        self.fields["department"].empty_label = "Institution-wide Default"


class GradeScaleBandForm(forms.ModelForm):
    """Add a grade scale band to an existing grading scheme."""

    class Meta:
        model = GradeScaleBand
        fields = ["letter_grade", "grade_point", "min_percentage", "max_percentage", "is_pass", "display_order"]
