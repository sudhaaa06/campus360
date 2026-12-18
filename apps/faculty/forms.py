"""Forms for Faculty creation, updates, and availability management."""
from django import forms
from django.contrib.auth.password_validation import validate_password

from apps.academics.models import Department
from apps.accounts.models import User
from apps.faculty.models import FacultyProfile


class FacultyCreateForm(forms.Form):
    """Admin form to create a Faculty institutional account and FacultyProfile."""

    email = forms.EmailField(label="Institutional Email")
    full_name = forms.CharField(label="Full Name", max_length=150)
    phone_number = forms.CharField(label="Phone Number", max_length=20, required=False)
    role = forms.ChoiceField(
        choices=[(User.Role.FACULTY, "Faculty"), (User.Role.HOD, "HOD")],
        initial=User.Role.FACULTY,
    )
    initial_password = forms.CharField(
        label="Initial Password",
        required=False,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="Leave blank to auto-generate a secure temporary password.",
    )

    employee_id = forms.CharField(label="Employee ID", max_length=32)
    department = forms.ModelChoiceField(queryset=Department.objects.filter(is_archived=False, is_active=True))
    designation = forms.CharField(max_length=80, initial="Assistant Professor")
    qualification = forms.CharField(max_length=120, required=False)
    experience_years = forms.DecimalField(max_digits=4, decimal_places=1, min_value=0, initial=0)
    specialization = forms.CharField(max_length=150, required=False)
    joining_date = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    office_room = forms.CharField(max_length=40, required=False)
    availability_status = forms.ChoiceField(
        choices=FacultyProfile.AvailabilityStatus.choices,
        initial=FacultyProfile.AvailabilityStatus.AVAILABLE,
    )
    availability_notes = forms.CharField(max_length=200, required=False)
    is_active = forms.BooleanField(required=False, initial=True)

    def clean_email(self) -> str:
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An institutional account with this email already exists.")
        return email

    def clean_employee_id(self) -> str:
        emp_id = self.cleaned_data["employee_id"].strip().upper()
        if FacultyProfile.objects.filter(employee_id__iexact=emp_id).exists():
            raise forms.ValidationError("This Employee ID is already assigned to another faculty member.")
        return emp_id

    def clean_initial_password(self) -> str:
        pwd = self.cleaned_data.get("initial_password") or ""
        if pwd:
            validate_password(pwd)
        return pwd


class FacultyUpdateForm(forms.Form):
    """Admin form to update FacultyProfile, availability, and account status."""

    full_name = forms.CharField(max_length=150)
    phone_number = forms.CharField(max_length=20, required=False)
    employee_id = forms.CharField(max_length=32)
    department = forms.ModelChoiceField(queryset=Department.objects.filter(is_archived=False))
    designation = forms.CharField(max_length=80)
    qualification = forms.CharField(max_length=120, required=False)
    experience_years = forms.DecimalField(max_digits=4, decimal_places=1, min_value=0)
    specialization = forms.CharField(max_length=150, required=False)
    joining_date = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    office_room = forms.CharField(max_length=40, required=False)
    availability_status = forms.ChoiceField(choices=FacultyProfile.AvailabilityStatus.choices)
    availability_notes = forms.CharField(max_length=200, required=False)
    is_active = forms.BooleanField(required=False)

    def __init__(self, *args, faculty: FacultyProfile, **kwargs):
        self.faculty = faculty
        super().__init__(*args, **kwargs)

    def clean_employee_id(self) -> str:
        emp_id = self.cleaned_data["employee_id"].strip().upper()
        if (
            FacultyProfile.objects.filter(employee_id__iexact=emp_id)
            .exclude(pk=self.faculty.pk)
            .exists()
        ):
            raise forms.ValidationError("Another faculty member already uses this Employee ID.")
        return emp_id
