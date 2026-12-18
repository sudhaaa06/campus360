"""Database models for Campus360 Phase 6 Campus Complaint Management."""
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from apps.academics.models import Department
from apps.assignments.storage import get_private_storage, sanitize_filename

private_complaint_storage = get_private_storage()


def complaint_attachment_path(instance, filename: str) -> str:
    safe = sanitize_filename(filename)
    return f"complaints/{instance.ticket_id or 'new'}/{uuid.uuid4().hex}_{safe}"


class Complaint(models.Model):
    """Campus grievance / maintenance / infrastructure complaint ticket with strict SLA & privacy."""

    class Category(models.TextChoices):
        CLASSROOM = "CLASSROOM", "Classroom"
        LABORATORY = "LABORATORY", "Laboratory"
        HOSTEL = "HOSTEL", "Hostel"
        TRANSPORT = "TRANSPORT", "Transport"
        ELECTRICAL = "ELECTRICAL", "Electrical"
        INTERNET = "INTERNET", "Internet"
        SANITATION = "SANITATION", "Sanitation"
        OTHER = "OTHER", "Other"

    class Priority(models.TextChoices):
        LOW = "LOW", "Low"
        MEDIUM = "MEDIUM", "Medium"
        HIGH = "HIGH", "High"
        URGENT = "URGENT", "Urgent"

    class Status(models.TextChoices):
        OPEN = "OPEN", "Open"
        ASSIGNED = "ASSIGNED", "Assigned"
        IN_PROGRESS = "IN_PROGRESS", "In Progress"
        RESOLVED = "RESOLVED", "Resolved"
        CLOSED = "CLOSED", "Closed"
        REOPENED = "REOPENED", "Reopened"

    VALID_TRANSITIONS = {
        Status.OPEN: {Status.ASSIGNED, Status.IN_PROGRESS},
        Status.ASSIGNED: {Status.IN_PROGRESS, Status.RESOLVED},
        Status.IN_PROGRESS: {Status.ASSIGNED, Status.RESOLVED},
        Status.RESOLVED: {Status.CLOSED, Status.REOPENED},
        Status.REOPENED: {Status.ASSIGNED, Status.IN_PROGRESS, Status.RESOLVED},
        Status.CLOSED: {Status.REOPENED},
    }

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    ticket_id = models.CharField(max_length=24, unique=True, db_index=True)
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="submitted_complaints",
    )
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.OTHER, db_index=True)
    priority = models.CharField(max_length=16, choices=Priority.choices, default=Priority.MEDIUM, db_index=True)
    title = models.CharField(max_length=180)
    description = models.TextField()
    location_detail = models.CharField(max_length=150, blank=True, help_text="Building, room, or block location.")

    attachment = models.FileField(
        storage=private_complaint_storage,
        upload_to=complaint_attachment_path,
        null=True,
        blank=True,
    )
    attachment_name = models.CharField(max_length=220, blank=True)
    attachment_size = models.PositiveIntegerField(default=0)
    attachment_content_type = models.CharField(max_length=120, blank=True)

    department = models.ForeignKey(
        Department,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="complaints",
    )
    assigned_to = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="assigned_complaints",
    )
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN, db_index=True)

    escalation_level = models.PositiveSmallIntegerField(default=0)
    escalated_at = models.DateTimeField(null=True, blank=True)
    escalation_reason = models.CharField(max_length=255, blank=True)

    resolution_summary = models.TextField(blank=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    closed_at = models.DateTimeField(null=True, blank=True)

    student_rating = models.PositiveSmallIntegerField(null=True, blank=True)
    student_feedback = models.TextField(blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["status", "priority"], name="idx_cmp_status_prio"),
            models.Index(fields=["department", "status"], name="idx_cmp_dept_status"),
        ]

    def clean(self) -> None:
        if self.student_rating is not None and not (1 <= self.student_rating <= 5):
            raise ValidationError({"student_rating": "Rating must be between 1 and 5."})

    def __str__(self) -> str:
        return f"{self.ticket_id} • {self.title} [{self.status}]"


class ComplaintActivity(models.Model):
    """Timestamped resolution comments, assignment changes, and escalation audit logs."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    complaint = models.ForeignKey(Complaint, on_delete=models.CASCADE, related_name="activities")
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="complaint_activities",
    )
    action = models.CharField(max_length=32)
    from_status = models.CharField(max_length=16, blank=True)
    to_status = models.CharField(max_length=16, blank=True)
    comment = models.TextField(blank=True)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["timestamp"]

    def __str__(self) -> str:
        return f"{self.complaint.ticket_id} • {self.action}"
