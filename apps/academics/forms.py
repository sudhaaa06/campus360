"""Forms for Academic Structure, Enrollments, Faculty Allocations, and Calendar/Holidays."""
from django import forms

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


class SubjectForm(forms.ModelForm):
    class Meta:
        model = Subject
        fields = ["department", "course", "code", "name", "semester_number", "credits", "subject_type", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.filter(is_archived=False)
        self.fields["course"].queryset = Course.objects.filter(is_archived=False)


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
