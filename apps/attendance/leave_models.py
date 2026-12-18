"""Digital Leave Application and Student -> Class Advisor -> HOD Approval Models."""
import os
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q

from apps.academics.models import Department, Section
from apps.assignments.storage import get_private_storage, sanitize_filename
from apps.faculty.models import FacultyProfile
from apps.students.models import StudentProfile

private_leave_storage = get_private_storage()


def leave_document_upload_path(instance, filename: str) -> str:
    safe = sanitize_filename(filename)
    return f"leaves/{instance.student_id}/{uuid.uuid4().hex}_{safe}"


class LeaveApplication(models.Model):
    """Student digital leave request routed from Student -> Class Advisor -> HOD."""

    class LeaveType(models.TextChoices):
        MEDICAL = "MEDICAL", "Medical Leave"
        ON_DUTY = "ON_DUTY", "On-Duty / Academic Representation"
        PERSONAL = "PERSONAL", "Personal Leave"
        FAMILY_EMERGENCY = "FAMILY_EMERGENCY", "Family Emergency"
        OTHER = "OTHER", "Other"

    class Status(models.TextChoices):
        PENDING_ADVISOR = "PENDING_ADVISOR", "Pending Class Advisor"
        PENDING_HOD = "PENDING_HOD", "Pending HOD Approval"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        CANCELLED = "CANCELLED", "Cancelled"

    ACTIVE_NON_OVERLAP_STATUSES = {
        Status.PENDING_ADVISOR,
        Status.PENDING_HOD,
        Status.APPROVED,
    }

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey(StudentProfile, on_delete=models.CASCADE, related_name="leave_applications")
    section = models.ForeignKey(Section, on_delete=models.PROTECT, related_name="leave_applications")
    class_advisor = models.ForeignKey(
        FacultyProfile,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="advisor_leave_queue",
    )
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="leave_applications")

    leave_type = models.CharField(max_length=24, choices=LeaveType.choices, default=LeaveType.MEDICAL, db_index=True)
    start_date = models.DateField(db_index=True)
    end_date = models.DateField(db_index=True)
    reason = models.TextField()

    document = models.FileField(
        storage=private_leave_storage,
        upload_to=leave_document_upload_path,
        null=True,
        blank=True,
    )
    document_name = models.CharField(max_length=220, blank=True)
    document_size = models.PositiveIntegerField(default=0)
    document_content_type = models.CharField(max_length=120, blank=True)

    status = models.CharField(
        max_length=24,
        choices=Status.choices,
        default=Status.PENDING_ADVISOR,
        db_index=True,
    )
    advisor_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="advisor_reviewed_leaves",
    )
    advisor_remarks = models.TextField(blank=True)
    advisor_reviewed_at = models.DateTimeField(null=True, blank=True)

    hod_reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="hod_reviewed_leaves",
    )
    hod_remarks = models.TextField(blank=True)
    hod_reviewed_at = models.DateTimeField(null=True, blank=True)
    cancelled_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(end_date__gte=F("start_date")), name="chk_leave_date_range"),
        ]
        indexes = [
            models.Index(fields=["student", "status"], name="idx_leave_stu_status"),
            models.Index(fields=["department", "status"], name="idx_leave_dept_status"),
        ]

    @property
    def total_days(self) -> int:
        if self.start_date and self.end_date:
            return (self.end_date - self.start_date).days + 1
        return 0

    @property
    def is_pending(self) -> bool:
        return self.status in {self.Status.PENDING_ADVISOR, self.Status.PENDING_HOD}

    def clean(self) -> None:
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date cannot be earlier than start date."})

    def __str__(self) -> str:
        return f"{self.student.register_number} • {self.get_leave_type_display()} ({self.start_date}..{self.end_date})"


class LeaveApprovalHistory(models.Model):
    """Immutable timestamped audit trail for each leave workflow step."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    leave_application = models.ForeignKey(
        LeaveApplication,
        on_delete=models.CASCADE,
        related_name="history",
    )
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="leave_actions",
    )
    action = models.CharField(max_length=32)
    from_status = models.CharField(max_length=24, blank=True)
    to_status = models.CharField(max_length=24)
    remarks = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["timestamp"]

    def __str__(self) -> str:
        return f"{self.leave_application_id} • {self.action}: {self.from_status} -> {self.to_status}"
