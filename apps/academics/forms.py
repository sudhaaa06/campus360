"""Forms for Academic Structure, Enrollments, Faculty Allocations, and Calendar/Holidays."""
from pathlib import Path

from django import forms
from django.conf import settings

from apps.academics.models import (
    AcademicEvent,
    AcademicYear,
    Course,
    Department,
    Section,
    Semester,
    Subject,
)
from apps.accounts.models import User
from apps.faculty.models import FacultyProfile, FacultySubjectAssignment
from apps.students.models import StudentEnrollment, StudentProfile


class DepartmentForm(forms.ModelForm):
    class Meta:
        model = Department
        fields = ["code", "name", "short_name", "description", "hod", "established_year", "is_active"]
        widgets = {"description": forms.Textarea(attrs={"rows": 2})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["hod"].queryset = User.objects.filter(role=User.Role.HOD, is_active=True)
        self.fields["hod"].required = False


class AcademicYearForm(forms.ModelForm):
    class Meta:
        model = AcademicYear
        fields = ["label", "start_date", "end_date", "is_current"]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
        }


class SemesterForm(forms.ModelForm):
    class Meta:
        model = Semester
        fields = ["academic_year", "number", "name", "term_type", "start_date", "end_date", "is_current"]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["academic_year"].queryset = AcademicYear.objects.filter(is_archived=False)


class CourseForm(forms.ModelForm):
    class Meta:
        model = Course
        fields = ["department", "code", "name", "degree_level", "duration_years", "total_semesters", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.filter(is_archived=False)

    def clean(self):
        cleaned = super().clean()
        dur = cleaned.get("duration_years") or 1
        sems = cleaned.get("total_semesters") or 1
        if dur < 1 or dur > 6:
            self.add_error("duration_years", "Duration must be between 1 and 6 years.")
        if sems < 1 or sems > 12:
            self.add_error("total_semesters", "Total semesters must be between 1 and 12.")
        return cleaned


class SubjectForm(forms.ModelForm):
    unit_1_topics = forms.CharField(required=False, label="Unit 1 Topics", widget=forms.TextInput(attrs={"placeholder": "Unit 1 overview & topics"}))
    unit_2_topics = forms.CharField(required=False, label="Unit 2 Topics", widget=forms.TextInput(attrs={"placeholder": "Unit 2 overview & topics"}))
    unit_3_topics = forms.CharField(required=False, label="Unit 3 Topics", widget=forms.TextInput(attrs={"placeholder": "Unit 3 overview & topics"}))
    unit_4_topics = forms.CharField(required=False, label="Unit 4 Topics", widget=forms.TextInput(attrs={"placeholder": "Unit 4 overview & topics"}))
    unit_5_topics = forms.CharField(required=False, label="Unit 5 Topics", widget=forms.TextInput(attrs={"placeholder": "Unit 5 overview & topics"}))

    class Meta:
        model = Subject
        fields = [
            "department",
            "course",
            "code",
            "name",
            "semester_number",
            "credits",
            "subject_type",
            "syllabus_summary",
            "syllabus_pdf",
            "is_active",
        ]
        widgets = {
            "syllabus_summary": forms.Textarea(attrs={"rows": 3, "placeholder": "Concise course objectives & syllabus overview"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.filter(is_archived=False)
        self.fields["course"].queryset = Course.objects.filter(is_archived=False)
        self.fields["syllabus_pdf"].required = False
        if self.instance and self.instance.pk and isinstance(self.instance.syllabus_units, list):
            for idx, item in enumerate(self.instance.syllabus_units[:5], start=1):
                txt = item.get("topics", "") if isinstance(item, dict) else str(item)
                self.initial[f"unit_{idx}_topics"] = txt

    def clean_syllabus_pdf(self):
        uploaded = self.cleaned_data.get("syllabus_pdf")
        if uploaded and hasattr(uploaded, "size"):
            max_bytes = int(getattr(settings, "MAX_ACADEMIC_UPLOAD_SIZE_BYTES", 10 * 1024 * 1024))
            if uploaded.size > max_bytes:
                raise forms.ValidationError(f"Syllabus PDF must not exceed {max_bytes // (1024 * 1024)} MB.")
            ext = Path(uploaded.name).suffix.lower()
            if ext != ".pdf":
                raise forms.ValidationError("Only .pdf syllabus files are allowed.")
        return uploaded

    def save(self, commit=True):
        obj = super().save(commit=False)
        units = []
        for idx in range(1, 6):
            topics = (self.cleaned_data.get(f"unit_{idx}_topics") or "").strip()
            if topics:
                units.append({"unit": idx, "title": f"Unit {idx}", "topics": topics})
        obj.syllabus_units = units
        if commit:
            obj.save()
        return obj


class CurriculumCSVImportForm(forms.Form):
    """CSV upload/paste form for programme-wise & semester-wise curriculum imports."""

    csv_file = forms.FileField(required=False, label="Upload Curriculum CSV File (.csv)")
    csv_text = forms.CharField(
        required=False,
        label="Or Paste CSV Rows",
        widget=forms.Textarea(
            attrs={
                "rows": 7,
                "placeholder": "department_code,department_name,course_code,course_name,degree_level,duration_years,total_semesters,subject_code,subject_name,semester_number,credits,subject_type,syllabus_summary",
            }
        ),
    )

    def clean(self):
        cleaned = super().clean()
        f = cleaned.get("csv_file")
        txt = (cleaned.get("csv_text") or "").strip()
        if not f and not txt:
            raise forms.ValidationError("Upload a CSV file or paste CSV data.")
        if f:
            if Path(f.name).suffix.lower() != ".csv":
                raise forms.ValidationError("Only .csv files are accepted.")
            max_bytes = int(getattr(settings, "MAX_ACADEMIC_UPLOAD_SIZE_BYTES", 10 * 1024 * 1024))
            if f.size > max_bytes:
                raise forms.ValidationError("CSV file exceeds maximum upload size.")
            cleaned["resolved_csv_text"] = f.read().decode("utf-8-sig", errors="replace")
        else:
            cleaned["resolved_csv_text"] = txt
        return cleaned


class SectionForm(forms.ModelForm):
    class Meta:
        model = Section
        fields = ["course", "academic_year", "semester", "name", "batch_label", "capacity", "class_advisor", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["course"].queryset = Course.objects.filter(is_archived=False)
        self.fields["academic_year"].queryset = AcademicYear.objects.filter(is_archived=False)
        self.fields["semester"].queryset = Semester.objects.filter(is_archived=False)
        self.fields["class_advisor"].queryset = FacultyProfile.objects.select_related("user").filter(
            is_archived=False, is_active=True
        )
        self.fields["class_advisor"].required = False


class StudentEnrollmentForm(forms.ModelForm):
    class Meta:
        model = StudentEnrollment
        fields = ["student", "section", "academic_year", "semester", "status"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["student"].queryset = StudentProfile.objects.select_related("user").filter(is_archived=False)
        self.fields["section"].queryset = Section.objects.select_related("course").filter(is_archived=False)
        self.fields["academic_year"].queryset = AcademicYear.objects.filter(is_archived=False)
        self.fields["semester"].queryset = Semester.objects.filter(is_archived=False)


class FacultyAllocationForm(forms.ModelForm):
    class Meta:
        model = FacultySubjectAssignment
        fields = ["faculty", "subject", "section", "academic_year", "semester", "is_primary", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["faculty"].queryset = FacultyProfile.objects.select_related("user").filter(
            is_archived=False, is_active=True
        )
        self.fields["subject"].queryset = Subject.objects.filter(is_archived=False, is_active=True)
        self.fields["section"].queryset = Section.objects.filter(is_archived=False, is_active=True)
        self.fields["academic_year"].queryset = AcademicYear.objects.filter(is_archived=False)
        self.fields["semester"].queryset = Semester.objects.filter(is_archived=False)


class AcademicEventForm(forms.ModelForm):
    class Meta:
        model = AcademicEvent
        fields = ["academic_year", "semester", "department", "title", "event_type", "start_date", "end_date", "is_holiday", "description"]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
            "description": forms.Textarea(attrs={"rows": 3}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["academic_year"].queryset = AcademicYear.objects.filter(is_archived=False)
        self.fields["semester"].queryset = Semester.objects.filter(is_archived=False)
        self.fields["semester"].required = False
        self.fields["department"].queryset = Department.objects.filter(is_archived=False)
        self.fields["department"].required = False
        self.fields["department"].empty_label = "All Departments (Institution-wide)"
