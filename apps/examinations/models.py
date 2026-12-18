"""Database models for Campus360 Phase 5 Examination & Grading Management."""
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q

from apps.academics.models import (
    AcademicYear,
    Course,
    Department,
    Section,
    Semester,
    Subject,
)
from apps.faculty.models import FacultyProfile
from apps.students.models import StudentProfile


class GradingScheme(models.Model):
    """Configurable credit-based university grading scheme (institutional default or department-specific)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    department = models.OneToOneField(
        Department,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="grading_scheme",
        help_text="Leave blank for the institution-wide default grading scheme.",
    )
    max_grade_point = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal("10.00"))
    description = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        scope = self.department.code if self.department_id else "Institution Default"
        return f"{self.name} ({scope})"


class GradeScaleBand(models.Model):
    """Individual grade band mapping percentage intervals to letter grades and grade points."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    scheme = models.ForeignKey(GradingScheme, on_delete=models.CASCADE, related_name="bands")
    letter_grade = models.CharField(max_length=8)
    grade_point = models.DecimalField(max_digits=4, decimal_places=2)
    min_percentage = models.DecimalField(max_digits=5, decimal_places=2)
    max_percentage = models.DecimalField(max_digits=5, decimal_places=2)
    is_pass = models.BooleanField(default=True)
    display_order = models.PositiveSmallIntegerField(default=1)

    class Meta:
        ordering = ["display_order", "-min_percentage"]
        constraints = [
            models.UniqueConstraint(fields=["scheme", "letter_grade"], name="uniq_grade_band_scheme_letter"),
            models.CheckConstraint(condition=Q(max_percentage__gte=F("min_percentage")), name="chk_grade_band_bounds"),
        ]

    def clean(self) -> None:
        if self.min_percentage is not None and self.max_percentage is not None:
            if self.max_percentage < self.min_percentage:
                raise ValidationError({"max_percentage": "Maximum percentage must be >= minimum percentage."})

    def __str__(self) -> str:
        return f"{self.letter_grade} ({self.min_percentage}%–{self.max_percentage}% → {self.grade_point})"


class Examination(models.Model):
    """Internal or semester examination with marks thresholds, timetable, and approval workflow."""

    class ExamType(models.TextChoices):
        INTERNAL = "INTERNAL", "Internal Assessment"
        MODEL = "MODEL", "Model Exam"
        SEMESTER = "SEMESTER", "End-Semester Exam"
        PRACTICAL = "PRACTICAL", "Practical / Viva"

    class ResultStatus(models.TextChoices):
        DRAFT = "DRAFT", "Draft"
        SUBMITTED = "SUBMITTED", "Submitted for HOD Approval"
        APPROVED = "APPROVED", "HOD Approved"
        PUBLISHED = "PUBLISHED", "Published"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="examinations")
    academic_year = models.ForeignKey(AcademicYear, on_delete=models.PROTECT, related_name="examinations")
    semester = models.ForeignKey(Semester, on_delete=models.PROTECT, related_name="examinations")
    course = models.ForeignKey(Course, on_delete=models.PROTECT, related_name="examinations")
    section = models.ForeignKey(Section, on_delete=models.PROTECT, related_name="examinations")
    subject = models.ForeignKey(Subject, on_delete=models.PROTECT, related_name="examinations")
    faculty = models.ForeignKey(
        FacultyProfile,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="examinations",
    )

    title = models.CharField(max_length=150)
    exam_type = models.CharField(max_length=16, choices=ExamType.choices, default=ExamType.INTERNAL, db_index=True)
    exam_date = models.DateField(db_index=True)
    start_time = models.TimeField(null=True, blank=True)
    end_time = models.TimeField(null=True, blank=True)
    venue = models.CharField(max_length=120, blank=True)

    max_marks = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("50.00"))
    passing_marks = models.DecimalField(max_digits=6, decimal_places=2, default=Decimal("20.00"))

    result_status = models.CharField(
        max_length=16,
        choices=ResultStatus.choices,
        default=ResultStatus.DRAFT,
        db_index=True,
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="submitted_examinations",
    )
    submitted_at = models.DateTimeField(null=True, blank=True)
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="approved_examinations",
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    published_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="published_examinations",
    )
    published_at = models.DateTimeField(null=True, blank=True)
    review_notes = models.TextField(blank=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="created_examinations",
    )
    is_archived = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-exam_date", "subject__code", "title"]
        constraints = [
            models.UniqueConstraint(
                fields=["section", "subject", "semester", "title", "exam_type"],
                name="uniq_exam_sec_subj_sem_title_type",
            ),
            models.CheckConstraint(condition=Q(max_marks__gt=0), name="chk_exam_max_marks_pos"),
            models.CheckConstraint(condition=Q(passing_marks__gte=0), name="chk_exam_pass_nonneg"),
            models.CheckConstraint(
                condition=Q(passing_marks__lte=F("max_marks")),
                name="chk_exam_pass_lte_max",
            ),
        ]
        indexes = [
            models.Index(fields=["section", "result_status"], name="idx_exam_sec_status"),
            models.Index(fields=["department", "result_status"], name="idx_exam_dept_status"),
        ]

    def clean(self) -> None:
        if self.max_marks is not None and self.max_marks <= 0:
            raise ValidationError({"max_marks": "Maximum marks must be greater than zero."})
        if self.passing_marks is not None and self.max_marks is not None:
            if self.passing_marks < 0 or self.passing_marks > self.max_marks:
                raise ValidationError({"passing_marks": "Passing marks must be between 0 and maximum marks."})
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            raise ValidationError({"end_time": "End time must be after start time."})

    def __str__(self) -> str:
        return f"{self.title} • {self.subject.code} ({self.section.name})"


class StudentMark(models.Model):
    """Per-student mark and derived grade entry within an Examination."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    examination = models.ForeignKey(Examination, on_delete=models.CASCADE, related_name="marks")
    student = models.ForeignKey(StudentProfile, on_delete=models.CASCADE, related_name="exam_marks")
    marks_obtained = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    is_absent = models.BooleanField(default=False)
    remarks = models.CharField(max_length=200, blank=True)

    percentage = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal("0.00"))
    letter_grade = models.CharField(max_length=8, blank=True)
    grade_point = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal("0.00"))
    is_pass = models.BooleanField(default=False, db_index=True)

    entered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="entered_student_marks",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["student__register_number"]
        constraints = [
            models.UniqueConstraint(fields=["examination", "student"], name="uniq_mark_exam_student"),
        ]
        indexes = [
            models.Index(fields=["student", "is_pass"], name="idx_mark_student_pass"),
        ]

    def clean(self) -> None:
        if self.is_absent:
            return
        if self.marks_obtained is None:
            raise ValidationError({"marks_obtained": "Enter numeric marks or mark student as absent."})
        if self.marks_obtained < 0:
            raise ValidationError({"marks_obtained": "Marks cannot be negative."})
        if self.examination_id and self.marks_obtained > self.examination.max_marks:
            raise ValidationError(
                {"marks_obtained": f"Marks ({self.marks_obtained}) cannot exceed maximum marks ({self.examination.max_marks})."}
            )

    def __str__(self) -> str:
        val = "AB" if self.is_absent else str(self.marks_obtained)
        return f"{self.student.register_number} • {self.examination.title}: {val}"


class MarkAuditLog(models.Model):
    """Immutable audit trail for mark updates and examination approval/publication actions."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    examination = models.ForeignKey(Examination, on_delete=models.CASCADE, related_name="audit_logs")
    student_mark = models.ForeignKey(
        StudentMark,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_logs",
    )
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="examination_audit_logs",
    )
    action = models.CharField(max_length=40, db_index=True)
    previous_marks = models.CharField(max_length=24, blank=True)
    new_marks = models.CharField(max_length=24, blank=True)
    previous_status = models.CharField(max_length=16, blank=True)
    new_status = models.CharField(max_length=16, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-timestamp"]

    def __str__(self) -> str:
        return f"{self.action} • {self.examination} @ {self.timestamp:%Y-%m-%d %H:%M}"
