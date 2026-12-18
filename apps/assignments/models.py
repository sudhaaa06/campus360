"""Database models for Campus360 Phase 5 Assignments, Submissions, and Study Materials."""
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.academics.models import (
    AcademicYear,
    Department,
    Section,
    Semester,
    Subject,
)
from apps.assignments.storage import (
    assignment_attachment_path,
    get_private_storage,
    material_upload_path,
    submission_upload_path,
)
from apps.faculty.models import FacultyProfile
from apps.students.models import StudentProfile

private_file_storage = get_private_storage()


class StudyMaterial(models.Model):
    """Subject-scoped course notes, slides, lab manuals, and reference materials stored privately."""

    class MaterialType(models.TextChoices):
        LECTURE_NOTES = "LECTURE_NOTES", "Lecture Notes"
        SLIDES = "SLIDES", "Presentation Slides"
        QUESTION_BANK = "QUESTION_BANK", "Question Bank"
        LAB_MANUAL = "LAB_MANUAL", "Lab Manual"
        REFERENCE = "REFERENCE", "Reference Material"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="study_materials")
    semester = models.ForeignKey(Semester, on_delete=models.PROTECT, related_name="study_materials")
    section = models.ForeignKey(
        Section,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="study_materials",
        help_text="Optional specific section. Leave blank to share across all sections taking this subject.",
    )
    subject = models.ForeignKey(Subject, on_delete=models.PROTECT, related_name="study_materials")
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="uploaded_study_materials",
    )

    title = models.CharField(max_length=180)
    description = models.TextField(blank=True)
    material_type = models.CharField(
        max_length=20,
        choices=MaterialType.choices,
        default=MaterialType.LECTURE_NOTES,
        db_index=True,
    )
    file = models.FileField(storage=private_file_storage, upload_to=material_upload_path)
    original_filename = models.CharField(max_length=220)
    file_size = models.PositiveIntegerField(default=0)
    content_type = models.CharField(max_length=120, blank=True)

    is_published = models.BooleanField(default=True, db_index=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["subject", "is_published"], name="idx_mat_subj_pub"),
            models.Index(fields=["department", "semester"], name="idx_mat_dept_sem"),
        ]

    def __str__(self) -> str:
        return f"{self.subject.code} • {self.title}"


class Assignment(models.Model):
    """Section-scoped faculty assignment with submission deadline and optional brief attachment."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="assignments")
    academic_year = models.ForeignKey(AcademicYear, on_delete=models.PROTECT, related_name="assignments")
    semester = models.ForeignKey(Semester, on_delete=models.PROTECT, related_name="assignments")
    section = models.ForeignKey(Section, on_delete=models.PROTECT, related_name="course_assignments")
    subject = models.ForeignKey(Subject, on_delete=models.PROTECT, related_name="course_assignments")
    faculty = models.ForeignKey(
        FacultyProfile,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="created_course_assignments",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="authored_assignments",
    )

    title = models.CharField(max_length=180)
    description = models.TextField()
    max_marks = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("20.00"))
    due_at = models.DateTimeField(db_index=True)
    allow_late_submission = models.BooleanField(default=True)

    attachment = models.FileField(
        storage=private_file_storage,
        upload_to=assignment_attachment_path,
        null=True,
        blank=True,
    )
    attachment_name = models.CharField(max_length=220, blank=True)
    attachment_size = models.PositiveIntegerField(default=0)
    attachment_content_type = models.CharField(max_length=120, blank=True)

    is_published = models.BooleanField(default=True, db_index=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-due_at", "-created_at"]
        indexes = [
            models.Index(fields=["section", "is_published", "due_at"], name="idx_assign_sec_due"),
        ]

    def clean(self) -> None:
        if self.max_marks is not None and self.max_marks <= 0:
            raise ValidationError({"max_marks": "Maximum marks must be greater than zero."})

    def __str__(self) -> str:
        return f"{self.title} • {self.subject.code} ({self.section.name})"


class AssignmentSubmission(models.Model):
    """Student coursework submission with timestamp, evaluation score, and faculty feedback."""

    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Submitted On Time"
        LATE = "LATE", "Submitted Late"
        EVALUATED = "EVALUATED", "Evaluated"
        RESUBMIT_REQUESTED = "RESUBMIT_REQUESTED", "Resubmission Requested"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    assignment = models.ForeignKey(Assignment, on_delete=models.CASCADE, related_name="submissions")
    student = models.ForeignKey(StudentProfile, on_delete=models.CASCADE, related_name="assignment_submissions")
    file = models.FileField(storage=private_file_storage, upload_to=submission_upload_path)
    original_filename = models.CharField(max_length=220)
    file_size = models.PositiveIntegerField(default=0)
    content_type = models.CharField(max_length=120, blank=True)
    submission_notes = models.TextField(blank=True)

    submitted_at = models.DateTimeField(auto_now_add=True)
    is_late = models.BooleanField(default=False)
    status = models.CharField(max_length=24, choices=Status.choices, default=Status.SUBMITTED, db_index=True)

    marks_obtained = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    feedback = models.TextField(blank=True)
    evaluated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="evaluated_submissions",
    )
    evaluated_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-submitted_at"]
        constraints = [
            models.UniqueConstraint(fields=["assignment", "student"], name="uniq_submission_assign_student"),
        ]

    def clean(self) -> None:
        if self.marks_obtained is not None:
            if self.marks_obtained < 0:
                raise ValidationError({"marks_obtained": "Marks cannot be negative."})
            if self.assignment_id and self.marks_obtained > self.assignment.max_marks:
                raise ValidationError(
                    {"marks_obtained": f"Marks cannot exceed assignment max marks ({self.assignment.max_marks})."}
                )

    def __str__(self) -> str:
        return f"{self.student.register_number} → {self.assignment.title}"
