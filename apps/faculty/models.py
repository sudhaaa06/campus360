"""Faculty profile and subject assignment models for Campus360."""
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class FacultyProfile(models.Model):
    """Institutional faculty profile linked to an institutional User account."""

    class AvailabilityStatus(models.TextChoices):
        AVAILABLE = "AVAILABLE", "Available"
        IN_CLASS = "IN_CLASS", "In Class"
        ON_LEAVE = "ON_LEAVE", "On Leave"
        SABBATICAL = "SABBATICAL", "Sabbatical"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="faculty_profile",
    )
    employee_id = models.CharField(max_length=32, unique=True, db_index=True)
    department = models.ForeignKey(
        "academics.Department",
        on_delete=models.PROTECT,
        related_name="faculty_members",
    )
    designation = models.CharField(max_length=80, default="Assistant Professor")
    specialization = models.CharField(max_length=150, blank=True)
    qualification = models.CharField(max_length=120, blank=True)
    experience_years = models.DecimalField(max_digits=4, decimal_places=1, default=0.0)
    joining_date = models.DateField(null=True, blank=True)
    office_room = models.CharField(max_length=40, blank=True)
    availability_status = models.CharField(
        max_length=24,
        choices=AvailabilityStatus.choices,
        default=AvailabilityStatus.AVAILABLE,
        db_index=True,
    )
    availability_notes = models.CharField(max_length=200, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["employee_id"]
        indexes = [
            models.Index(fields=["department", "is_active"], name="idx_faculty_dept_active"),
            models.Index(fields=["is_archived", "availability_status"], name="idx_faculty_arch_avail"),
        ]

    def clean(self) -> None:
        if self.user_id and self.user.role not in {self.user.Role.FACULTY, self.user.Role.HOD}:
            raise ValidationError({"user": "FacultyProfile user must have the Faculty or HOD role."})

    def __str__(self) -> str:
        return f"{self.employee_id} — {self.user.full_name}"


class FacultySubjectAssignment(models.Model):
    """Maps a faculty member to a subject and section for a semester."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    faculty = models.ForeignKey(
        FacultyProfile,
        on_delete=models.CASCADE,
        related_name="subject_assignments",
    )
    subject = models.ForeignKey(
        "academics.Subject",
        on_delete=models.CASCADE,
        related_name="faculty_assignments",
    )
    section = models.ForeignKey(
        "academics.Section",
        on_delete=models.CASCADE,
        related_name="faculty_assignments",
    )
    academic_year = models.ForeignKey(
        "academics.AcademicYear",
        on_delete=models.PROTECT,
        related_name="faculty_assignments",
    )
    semester = models.ForeignKey(
        "academics.Semester",
        on_delete=models.PROTECT,
        related_name="faculty_assignments",
    )
    is_primary = models.BooleanField(default=True)
    is_active = models.BooleanField(default=True, db_index=True)
    assigned_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-assigned_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["faculty", "subject", "section", "semester"],
                name="uniq_faculty_subj_sec_sem",
            ),
        ]
        indexes = [
            models.Index(fields=["faculty", "is_active"], name="idx_fsa_faculty_active"),
            models.Index(fields=["section", "semester"], name="idx_fsa_section_sem"),
        ]

    def clean(self) -> None:
        if self.semester_id and self.academic_year_id and self.semester.academic_year_id != self.academic_year_id:
            raise ValidationError({"semester": "Semester must belong to the selected Academic Year."})
        if self.section_id and self.semester_id and self.section.semester_id != self.semester_id:
            raise ValidationError({"section": "Section semester must match the selected Semester."})

    def __str__(self) -> str:
        return f"{self.faculty.user.full_name} → {self.subject.code} ({self.section.name})"
