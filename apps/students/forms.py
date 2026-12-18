"""Forms for Student CRUD, photo upload, enrollment linking, and CSV bulk import."""
from django import forms
from django.contrib.auth.password_validation import validate_password

from apps.academics.models import AcademicYear, Course, Department, Section, Semester
from apps.accounts.models import User
from apps.students.models import ParentProfile, StudentProfile


class StudentCreateForm(forms.Form):
    """Admin form to create a User, StudentProfile, optional Enrollment, and optional Parent link."""

    email = forms.EmailField(label="Student Email")
    full_name = forms.CharField(label="Full Name", max_length=150)
    phone_number = forms.CharField(label="Student Phone", max_length=20, required=False)
    initial_password = forms.CharField(
        label="Initial Password",
        required=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="Leave blank to auto-generate a secure temporary password.",
    )

    register_number = forms.CharField(label="Registration Number", max_length=32)
    roll_number = forms.CharField(label="Roll Number", max_length=32)
    department = forms.ModelChoiceField(queryset=Department.objects.filter(is_archived=False, is_active=True))
    course = forms.ModelChoiceField(queryset=Course.objects.filter(is_archived=False, is_active=True))
    admission_year = forms.IntegerField(min_value=2000, max_value=2100, initial=2026)
    admission_date = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    admission_type = forms.ChoiceField(choices=StudentProfile.AdmissionType.choices, initial=StudentProfile.AdmissionType.REGULAR)
    current_semester_number = forms.IntegerField(min_value=1, max_value=12, initial=1)
    academic_status = forms.ChoiceField(choices=StudentProfile.AcademicStatus.choices, initial=StudentProfile.AcademicStatus.ACTIVE)
    is_placement_eligible = forms.BooleanField(required=False)

    date_of_birth = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    gender = forms.CharField(max_length=20, required=False)
    blood_group = forms.CharField(max_length=10, required=False)
    guardian_phone = forms.CharField(max_length=20, required=False)
    address = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))
    profile_photo = forms.ImageField(required=False)

    academic_year = forms.ModelChoiceField(
        queryset=AcademicYear.objects.filter(is_archived=False),
        required=False,
    )
    semester = forms.ModelChoiceField(
        queryset=Semester.objects.filter(is_archived=False),
        required=False,
    )
    section = forms.ModelChoiceField(
        queryset=Section.objects.filter(is_archived=False, is_active=True),
        required=False,
    )

    parent_name = forms.CharField(label="Parent / Guardian Name", max_length=150, required=False)
    parent_email = forms.EmailField(label="Parent Email", required=False)
    parent_relationship = forms.ChoiceField(
        choices=ParentProfile.Relationship.choices,
        required=False,
        initial=ParentProfile.Relationship.GUARDIAN,
    )

    def clean_email(self) -> str:
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An institutional account with this email already exists.")
        return email

    def clean_register_number(self) -> str:
        reg_no = self.cleaned_data["register_number"].strip().upper()
        if StudentProfile.objects.filter(register_number__iexact=reg_no).exists():
            raise forms.ValidationError("This registration number is already assigned to another student.")
        return reg_no

    def clean_initial_password(self) -> str:
        pwd = self.cleaned_data.get("initial_password") or ""
        if pwd:
            validate_password(pwd)
        return pwd

    def clean(self):
        cleaned = super().clean()
        dept = cleaned.get("department")
        course = cleaned.get("course")
        if dept and course and course.department_id != dept.id:
            self.add_error("course", "Selected course does not belong to the chosen department.")

        acad_year = cleaned.get("academic_year")
        semester = cleaned.get("semester")
        section = cleaned.get("section")
        if semester and acad_year and semester.academic_year_id != acad_year.id:
            self.add_error("semester", "Selected semester does not belong to the chosen academic year.")
        if section:
            if semester and section.semester_id != semester.id:
                self.add_error("section", "Selected section does not match the chosen semester.")
            if course and section.course_id != course.id:
                self.add_error("section", "Selected section belongs to a different course.")
        return cleaned


class StudentUpdateForm(forms.Form):
    """Admin form to update an existing StudentProfile, User identity, photo, and section."""

    full_name = forms.CharField(max_length=150)
    phone_number = forms.CharField(max_length=20, required=False)
    register_number = forms.CharField(max_length=32)
    roll_number = forms.CharField(max_length=32)
    department = forms.ModelChoiceField(queryset=Department.objects.filter(is_archived=False))
    course = forms.ModelChoiceField(queryset=Course.objects.filter(is_archived=False))
    admission_year = forms.IntegerField(min_value=2000, max_value=2100)
    admission_date = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    admission_type = forms.ChoiceField(choices=StudentProfile.AdmissionType.choices)
    current_semester_number = forms.IntegerField(min_value=1, max_value=12)
    academic_status = forms.ChoiceField(choices=StudentProfile.AcademicStatus.choices)
    is_placement_eligible = forms.BooleanField(required=False)

    date_of_birth = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    gender = forms.CharField(max_length=20, required=False)
    blood_group = forms.CharField(max_length=10, required=False)
    guardian_phone = forms.CharField(max_length=20, required=False)
    address = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 2}))
    profile_photo = forms.ImageField(required=False)
    section = forms.ModelChoiceField(
        queryset=Section.objects.filter(is_archived=False, is_active=True),
        required=False,
        help_text="Assign or reassign active semester section.",
    )

    def __init__(self, *args, student: StudentProfile, **kwargs):
        self.student = student
        super().__init__(*args, **kwargs)

    def clean_register_number(self) -> str:
        reg_no = self.cleaned_data["register_number"].strip().upper()
        if (
            StudentProfile.objects.filter(register_number__iexact=reg_no)
            .exclude(pk=self.student.pk)
            .exists()
        ):
            raise forms.ValidationError("Another student already uses this registration number.")
        return reg_no

    def clean(self):
        cleaned = super().clean()
        dept = cleaned.get("department")
        course = cleaned.get("course")
        section = cleaned.get("section")
        if dept and course and course.department_id != dept.id:
            self.add_error("course", "Selected course must belong to the chosen department.")
        if section and course and section.course_id != course.id:
            self.add_error("section", "Section must belong to the student's selected course.")
        return cleaned


class StudentCSVUploadForm(forms.Form):
    """Upload a CSV file for row-level preview validation prior to bulk import."""

    csv_file = forms.FileField(
        label="Student Roster CSV File",
        help_text="UTF-8 CSV (max 5 MB). Download the sample template for required headers.",
    )

    def clean_csv_file(self):
        uploaded = self.cleaned_data["csv_file"]
        if not uploaded.name.lower().endswith(".csv"):
            raise forms.ValidationError("Only .csv files are supported for bulk import.")
        if uploaded.size > 5 * 1024 * 1024:
            raise forms.ValidationError("CSV file size must not exceed 5 MB.")
        return uploaded
