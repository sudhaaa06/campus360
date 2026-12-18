"""Announcement, Notification, Preference, and Delivery Log models for Campus360."""
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.accounts.models import User


class Announcement(models.Model):
    """Institutional or department-scoped announcement with automatic notification fan-out."""

    class Category(models.TextChoices):
        GENERAL = "GENERAL", "General"
        ACADEMIC = "ACADEMIC", "Academic"
        EXAM = "EXAM", "Examinations"
        PLACEMENT = "PLACEMENT", "Placements"
        URGENT = "URGENT", "Urgent"

    class Priority(models.TextChoices):
        NORMAL = "NORMAL", "Normal"
        HIGH = "HIGH", "High"
        CRITICAL = "CRITICAL", "Critical"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=200)
    content = models.TextField()
    category = models.CharField(
        max_length=20,
        choices=Category.choices,
        default=Category.GENERAL,
        db_index=True,
    )
    priority = models.CharField(
        max_length=16,
        choices=Priority.choices,
        default=Priority.NORMAL,
        db_index=True,
    )
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="authored_announcements",
    )
    target_role = models.CharField(
        max_length=32,
        blank=True,
        choices=[("", "All Institutional Roles")] + list(User.Role.choices),
        db_index=True,
    )
    department = models.ForeignKey(
        "academics.Department",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="announcements",
        help_text="Leave empty for an institution-wide announcement.",
    )
    is_pinned = models.BooleanField(default=False, db_index=True)
    is_published = models.BooleanField(default=True, db_index=True)
    expires_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_pinned", "-created_at"]
        indexes = [
            models.Index(fields=["is_published", "-is_pinned", "-created_at"], name="idx_ann_pub_pin_ts"),
            models.Index(fields=["department", "target_role"], name="idx_ann_dept_role"),
        ]

    def clean(self) -> None:
        if self.expires_at and self.created_at and self.expires_at <= self.created_at:
            raise ValidationError({"expires_at": "Expiration timestamp must be in the future."})

    @property
    def is_expired(self) -> bool:
        return bool(self.expires_at and self.expires_at <= timezone.now())

    def __str__(self) -> str:
        scope = self.department.code if self.department else "ALL"
        return f"[{scope}] {self.title}"


class Notification(models.Model):
    """Per-user actionable notification item with Phase 9 event typing and deduplication key."""

    class NotificationType(models.TextChoices):
        ANNOUNCEMENT = "ANNOUNCEMENT", "Announcement"
        ACADEMIC = "ACADEMIC", "Academic"
        SECURITY = "SECURITY", "Security"
        SYSTEM = "SYSTEM", "System"

    class EventType(models.TextChoices):
        ATTENDANCE_SHORTAGE = "ATTENDANCE_SHORTAGE", "Attendance Shortage"
        NEW_ASSIGNMENT = "NEW_ASSIGNMENT", "New Assignment"
        ASSIGNMENT_DEADLINE = "ASSIGNMENT_DEADLINE", "Assignment Deadline"
        EXAM_ANNOUNCEMENT = "EXAM_ANNOUNCEMENT", "Examination Announcement"
        RESULT_PUBLICATION = "RESULT_PUBLICATION", "Result Publication"
        LEAVE_STATUS = "LEAVE_STATUS", "Leave Approval or Rejection"
        FEE_DUE = "FEE_DUE", "Fee Due Date"
        PAYMENT_CONFIRMATION = "PAYMENT_CONFIRMATION", "Payment Confirmation"
        PLACEMENT_OPPORTUNITY = "PLACEMENT_OPPORTUNITY", "Placement Opportunity"
        INTERVIEW_SCHEDULE = "INTERVIEW_SCHEDULE", "Interview Schedule"
        COMPLAINT_UPDATE = "COMPLAINT_UPDATE", "Complaint Status Update"
        TIMETABLE_CHANGE = "TIMETABLE_CHANGE", "Timetable Change"
        COLLEGE_ANNOUNCEMENT = "COLLEGE_ANNOUNCEMENT", "College Announcement"
        GENERAL_SYSTEM = "GENERAL_SYSTEM", "General / System"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    announcement = models.ForeignKey(
        Announcement,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    title = models.CharField(max_length=200)
    message = models.TextField()
    notification_type = models.CharField(
        max_length=20,
        choices=NotificationType.choices,
        default=NotificationType.ANNOUNCEMENT,
        db_index=True,
    )
    event_type = models.CharField(
        max_length=32,
        choices=EventType.choices,
        default=EventType.GENERAL_SYSTEM,
        db_index=True,
    )
    event_key = models.CharField(
        max_length=180,
        null=True,
        blank=True,
        db_index=True,
        help_text="Unique identifier preventing duplicate notifications for the same domain event.",
    )
    link_url = models.CharField(max_length=255, blank=True)
    is_read = models.BooleanField(default=False, db_index=True)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["is_read", "-created_at"]
        indexes = [
            models.Index(fields=["recipient", "is_read", "-created_at"], name="idx_notif_recip_read_ts"),
            models.Index(fields=["recipient", "event_type", "-created_at"], name="idx_notif_recip_ev_ts"),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["recipient", "event_key"],
                condition=Q(event_key__isnull=False) & ~Q(event_key=""),
                name="uniq_notif_recipient_event_key",
            ),
        ]

    def mark_as_read(self) -> None:
        """Mark notification as read with a timestamp."""
        if not self.is_read:
            self.is_read = True
            self.read_at = timezone.now()
            self.save(update_fields=["is_read", "read_at"])

    def __str__(self) -> str:
        state = "Read" if self.is_read else "Unread"
        return f"{self.recipient.email} — {self.title} ({state})"


class NotificationPreference(models.Model):
    """Per-user multi-channel delivery preferences and muted event types."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notification_preference",
    )
    in_app_enabled = models.BooleanField(default=True)
    websocket_enabled = models.BooleanField(default=True)
    email_enabled = models.BooleanField(default=True)
    browser_push_enabled = models.BooleanField(default=False)
    muted_events = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    def allows_event(self, event_type: str) -> bool:
        return event_type not in (self.muted_events or [])

    def __str__(self) -> str:
        return f"Preferences for {self.user.email}"


class NotificationDeliveryLog(models.Model):
    """Immutable channel delivery audit trail with retry attempts and failure tracking."""

    class Channel(models.TextChoices):
        IN_APP = "IN_APP", "In-App"
        WEBSOCKET = "WEBSOCKET", "WebSocket Real-Time"
        EMAIL = "EMAIL", "Email"
        BROWSER_PUSH = "BROWSER_PUSH", "Browser Push"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        SENT = "SENT", "Sent"
        RETRYING = "RETRYING", "Retrying"
        FAILED = "FAILED", "Failed"
        SKIPPED = "SKIPPED", "Skipped by Preference"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    notification = models.ForeignKey(
        Notification,
        on_delete=models.CASCADE,
        related_name="delivery_logs",
    )
    channel = models.CharField(max_length=20, choices=Channel.choices, db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.PENDING, db_index=True)
    attempts = models.PositiveSmallIntegerField(default=0)
    max_attempts = models.PositiveSmallIntegerField(default=3)
    last_error = models.CharField(max_length=255, blank=True)
    dispatched_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["notification", "channel"], name="idx_ndlog_notif_chan"),
            models.Index(fields=["status", "-created_at"], name="idx_ndlog_status_ts"),
        ]

    def __str__(self) -> str:
        return f"{self.channel} [{self.status}] ({self.attempts}/{self.max_attempts})"
