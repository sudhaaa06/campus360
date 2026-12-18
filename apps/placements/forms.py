"""Forms for Company Creation, Placement Drives, Student Profile & Resume, and Candidate Updates."""
from django import forms
from django.core.exceptions import ValidationError

from apps.academics.models import Department
from apps.assignments.storage import validate_uploaded_academic_file
from apps.placements.models import Company, PlacementApplication, PlacementDrive, StudentPlacementProfile


class CompanyForm(forms.ModelForm):
    class Meta:
        model = Company
        fields = ["name", "industry", "website", "headquarters", "logo", "description", "hr_contact_name", "hr_contact_email", "is_active"]
        widgets = {"description": forms.Textarea(attrs={"rows": 2})}


class PlacementDriveForm(forms.ModelForm):
    recruitment_rounds_csv = forms.CharField(
        initial="Resume Screening,Technical Assessment,Technical Interview,HR Round",
        label="Recruitment Rounds (comma-separated)",
    )

    class Meta:
        model = PlacementDrive
        fields = [
            "company",
            "job_title",
            "job_description",
            "salary_package_lpa",
            "job_location",
            "eligible_departments",
            "minimum_cgpa",
            "max_active_arrears",
            "required_skills_csv",
            "application_deadline",
            "is_active",
        ]
        widgets = {
            "application_deadline": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "job_description": forms.Textarea(attrs={"rows": 3}),
            "eligible_departments": forms.CheckboxSelectMultiple(),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["company"].queryset = Company.objects.filter(is_active=True)
        self.fields["eligible_departments"].queryset = Department.objects.filter(is_archived=False, is_active=True)
        self.fields["eligible_departments"].required = False

    def save(self, commit=True):
        inst = super().save(commit=False)
        raw = self.cleaned_data.get("recruitment_rounds_csv", "")
        inst.recruitment_rounds = [r.strip() for r in raw.split(",") if r.strip()] or ["Technical Interview", "HR Round"]
        if commit:
            inst.save()
            self.save_m2m()
        return inst


class StudentPlacementProfileForm(forms.ModelForm):
    """Student placement profile with validated private PDF resume."""

    class Meta:
        model = StudentPlacementProfile
        fields = ["skills_csv", "preferred_roles", "linkedin_url", "github_url", "resume", "is_registered"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["resume"].required = False
        self.fields["resume"].help_text = "PDF only (max 10 MB, stored privately)."

    def clean_resume(self):
        uploaded = self.cleaned_data.get("resume")
        if not uploaded:
            return uploaded
        # Existing stored FileField when unchanged
        if not hasattr(uploaded, "content_type"):
            return uploaded
        self._resume_meta = validate_uploaded_academic_file(uploaded, allowed_extensions={".pdf"})
        return uploaded
