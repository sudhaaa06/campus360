"""Database models for Campus360 Phase 7 Training & Placement Management."""
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from apps.academics.models import Department
from apps.assignments.storage import get_private_storage, sanitize_filename
from apps.students.models import StudentProfile

private_resume_storage = get_private_storage()


def resume_upload_path(instance, filename: str) -> str:
    safe = sanitize_filename(filename)
    return f"resumes/{instance.student_id}/{uuid.uuid4().hex}_{safe}"


def default_recruitment_rounds() -> list[str]:
    return ["Resume Screening", "Technical Assessment", "Technical Interview", "HR Round"]


class Company(models.Model):
    """Recruiting company partner with optional verified logo and HR contact."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=150, unique=True, db_index=True)
    industry = models.CharField(max_length=100, blank=True)
    website = models.URLField(blank=True)
    headquarters = models.CharField(max_length=120, blank=True)
    logo = models.ImageField(upload_to="company_logos/", null=True, blank=True)
    description = models.TextField(blank=True)
    hr_contact_name = models.CharField(max_length=120, blank=True)
    hr_contact_email = models.EmailField(blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="created_companies",
    )
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "Companies"
        ordering = ["name"]

    def __str__(self) -> str:
        return self.name


class StudentPlacementProfile(models.Model):
    """Student placement registration, technical skills, and privately stored PDF resume."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.OneToOneField(
        StudentProfile,
        on_delete=models.CASCADE,
        related_name="placement_profile",
    )
    skills_csv = models.CharField(max_length=400, blank=True, help_text="Comma-separated skills (e.g., Python, SQL, Django)")
    resume = models.FileField(
        storage=private_resume_storage,
        upload_to=resume_upload_path,
        null=True,
        blank=True,
    )
    resume_filename = models.CharField(max_length=220, blank=True)
    resume_size = models.PositiveIntegerField(default=0)
    resume_content_type = models.CharField(max_length=120, blank=True)

    preferred_roles = models.CharField(max_length=200, blank=True)
    linkedin_url = models.URLField(blank=True)
    github_url = models.URLField(blank=True)
    is_registered = models.BooleanField(default=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def skills_list(self) -> list[str]:
        return [s.strip() for s in (self.skills_csv or "").split(",") if s.strip()]

    @property
    def skills_lower_set(self) -> set[str]:
        return {s.lower() for s in self.skills_list}

    def __str__(self) -> str:
        return f"Placement Profile • {self.student.register_number}"


class PlacementDrive(models.Model):
    """Published campus recruitment job opportunity with strict academic & skill criteria."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="drives")
    job_title = models.CharField(max_length=160)
    job_description = models.TextField()
    salary_package_lpa = models.DecimalField(max_digits=6, decimal_places=2)
    job_location = models.CharField(max_length=120)

    eligible_departments = models.ManyToManyField(Department, related_name="placement_drives", blank=True)
    minimum_cgpa = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal("6.50"))
    max_active_arrears = models.PositiveSmallIntegerField(default=0)
    required_skills_csv = models.CharField(max_length=300, blank=True, help_text="Comma-separated required skills.")

    application_deadline = models.DateTimeField(db_index=True)
    recruitment_rounds = models.JSONField(default=default_recruitment_rounds)
    is_active = models.BooleanField(default=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="created_drives",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-application_deadline", "-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(salary_package_lpa__gte=0), name="chk_drive_salary_nonneg"),
            models.CheckConstraint(condition=Q(minimum_cgpa__gte=0) & Q(minimum_cgpa__lte=10), name="chk_drive_cgpa_range"),
        ]

    @property
    def required_skills_list(self) -> list[str]:
        return [s.strip() for s in (self.required_skills_csv or "").split(",") if s.strip()]

    def clean(self) -> None:
        if self.minimum_cgpa is not None and (self.minimum_cgpa < 0 or self.minimum_cgpa > 10):
            raise ValidationError({"minimum_cgpa": "Minimum CGPA must be between 0.00 and 10.00."})
        if self.salary_package_lpa is not None and self.salary_package_lpa < 0:
            raise ValidationError({"salary_package_lpa": "Salary package cannot be negative."})

    def __str__(self) -> str:
        return f"{self.company.name} — {self.job_title} ({self.salary_package_lpa} LPA)"


class PlacementApplication(models.Model):
    """Student job application, shortlist state, interview schedule, and final offer outcome."""

    class Status(models.TextChoices):
        APPLIED = "APPLIED", "Applied"
        SHORTLISTED = "SHORTLISTED", "Shortlisted"
        INTERVIEW_SCHEDULED = "INTERVIEW_SCHEDULED", "Interview Scheduled"
        SELECTED = "SELECTED", "Selected / Placed"
        REJECTED = "REJECTED", "Rejected"
        WITHDRAWN = "WITHDRAWN", "Withdrawn"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    drive = models.ForeignKey(PlacementDrive, on_delete=models.CASCADE, related_name="applications")
    student = models.ForeignKey(StudentProfile, on_delete=models.CASCADE, related_name="placement_applications")
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.APPLIED, db_index=True)
    current_round = models.CharField(max_length=100, blank=True)
    interview_at = models.DateTimeField(null=True, blank=True)
    interview_venue = models.CharField(max_length=160, blank=True)
    offered_package_lpa = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    officer_notes = models.TextField(blank=True)

    applied_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-applied_at"]
        constraints = [
            models.UniqueConstraint(fields=["drive", "student"], name="uniq_placement_app_drive_stu"),
        ]

    def __str__(self) -> str:
        return f"{self.student.register_number} -> {self.drive} [{self.status}]"
