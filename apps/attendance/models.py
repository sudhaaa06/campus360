"""Smart Attendance Management models for Campus360 Phase 4."""
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


class AttendanceSettings(models.Model):
    """Configurable institutional or department-level attendance thresholds and OD rules."""

    class OnDutyTreatment(models.TextChoices):
        COUNT_AS_ATTENDED = "COUNT_AS_ATTENDED", "Count Approved OD as Attended"
        EXCLUDE_FROM_TOTAL = "EXCLUDE_FROM_TOTAL", "Exclude Approved OD from Total Counted"
        COUNT_AS_ABSENT = "COUNT_AS_ABSENT", "Count Approved OD in Total Only (Not Attended)"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    department = models.OneToOneField(
        "academics.Department",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="attendance_settings",
        help_text="Leave blank for the institution-wide default configuration.",
    )
    minimum_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("75.00"),
    )
    warning_buffer_percentage = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal("5.00"),
        help_text="Percentage points above minimum that trigger an approaching-shortage warning.",
    )
    consecutive_absence_threshold = models.PositiveSmallIntegerField(default=3)
    on_duty_treatment = models.CharField(
        max_length=24,
        choices=OnDutyTreatment.choices,
        default=OnDutyTreatment.COUNT_AS_ATTENDED,
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="updated_attendance_settings",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "Attendance settings"
        constraints = [
            models.CheckConstraint(
                condition=Q(minimum_percentage__gt=0) & Q(minimum_percentage__lte=100),
                name="chk_att_min_pct_range",
            ),
            models.CheckConstraint(
                condition=Q(consecutive_absence_threshold__gte=1),
                name="chk_att_consec_abs_min",
            ),
        ]

    def __str__(self) -> str:
        scope = self.department.code if self.department else "Global Default"
        return f"Attendance Settings ({scope}: {self.minimum_percentage}%)"


class AttendanceSession(models.Model):
    """Represents a single class period session for a section and subject."""

    class Mode(models.TextChoices):
        MANUAL = "MANUAL", "Manual Register"
        QR = "QR", "QR Session"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    department = models.ForeignKey(
        "academics.Department",
        on_delete=models.PROTECT,
        related_name="attendance_sessions",
    )
    academic_year = models.ForeignKey(
        "academics.AcademicYear",
        on_delete=models.PROTECT,
        related_name="attendance_sessions",
    )
    semester = models.ForeignKey(
        "academics.Semester",
        on_delete=models.PROTECT,
        related_name="attendance_sessions",
    )
    section = models.ForeignKey(
        "academics.Section",
        on_delete=models.PROTECT,
        related_name="attendance_sessions",
    )
    subject = models.ForeignKey(
        "academics.Subject",
        on_delete=models.PROTECT,
        related_name="attendance_sessions",
    )
    faculty = models.ForeignKey(
        "faculty.FacultyProfile",
        on_delete=models.PROTECT,
        related_name="attendance_sessions",
    )
    date = models.DateField(db_index=True)
    period_number = models.PositiveSmallIntegerField()
    topic = models.CharField(max_length=200, blank=True)
    mode = models.CharField(max_length=16, choices=Mode.choices, default=Mode.MANUAL)
    qr_token = models.CharField(max_length=255, blank=True)
    qr_expires_at = models.DateTimeField(null=True, blank=True)
    qr_is_active = models.BooleanField(default=False)
    is_finalized = models.BooleanField(default=False, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="created_attendance_sessions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date", "-period_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["section", "subject", "date", "period_number"],
                name="uniq_att_session_sec_subj_dt_period",
            ),
            models.CheckConstraint(
                condition=Q(period_number__gte=1) & Q(period_number__lte=12),
                name="chk_att_period_range",
            ),
        ]
        indexes = [
            models.Index(fields=["section", "-date"], name="idx_att_sess_sec_date"),
            models.Index(fields=["faculty", "-date"], name="idx_att_sess_fac_date"),
            models.Index(fields=["subject", "-date"], name="idx_att_sess_subj_date"),
        ]

    def clean(self) -> None:
        if self.section_id and self.semester_id and self.section.semester_id != self.semester_id:
            raise ValidationError({"section": "Section semester must match the selected Semester."})
        if self.subject_id and self.department_id and self.subject.department_id != self.department_id:
            raise ValidationError({"subject": "Subject must belong to the selected Department."})

    def __str__(self) -> str:
        return f"{self.section.name} • {self.subject.code} • {self.date} P{self.period_number}"


class AttendanceRecord(models.Model):
    """Per-student attendance entry belonging to an AttendanceSession."""

    class Status(models.TextChoices):
        PRESENT = "PRESENT", "Present"
        ABSENT = "ABSENT", "Absent"
        ON_DUTY = "ON_DUTY", "Approved On-Duty"

    class MarkedVia(models.TextChoices):
        MANUAL = "MANUAL", "Manual"
        QR = "QR", "QR Check-in"
        CORRECTION = "CORRECTION", "Correction"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        AttendanceSession,
        on_delete=models.CASCADE,
        related_name="records",
    )
    student = models.ForeignKey(
        "students.StudentProfile",
        on_delete=models.CASCADE,
        related_name="attendance_records",
    )
    status = models.CharField(
        max_length=16,
        choices=Status.choices,
        default=Status.PRESENT,
        db_index=True,
    )
    marked_via = models.CharField(
        max_length=16,
        choices=MarkedVia.choices,
        default=MarkedVia.MANUAL,
    )
    remarks = models.CharField(max_length=200, blank=True)
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="marked_attendance_records",
    )
    submitted_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["student__register_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["session", "student"],
                name="uniq_att_record_session_student",
            ),
        ]
        indexes = [
            models.Index(fields=["student", "status"], name="idx_att_rec_stu_status"),
            models.Index(fields=["session", "status"], name="idx_att_rec_sess_status"),
        ]

    def __str__(self) -> str:
        return f"{self.student.register_number} • {self.session} → {self.status}"


class AttendanceCorrectionRequest(models.Model):
    """Workflow request to correct a previously recorded attendance status."""

    class ApprovalStatus(models.TextChoices):
        PENDING = "PENDING", "Pending"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    record = models.ForeignKey(
        AttendanceRecord,
        on_delete=models.CASCADE,
        related_name="correction_requests",
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="attendance_correction_requests",
    )
    previous_status = models.CharField(max_length=16, choices=AttendanceRecord.Status.choices)
    requested_status = models.CharField(max_length=16, choices=AttendanceRecord.Status.choices)
    reason = models.TextField()
    approval_status = models.CharField(
        max_length=16,
        choices=ApprovalStatus.choices,
        default=ApprovalStatus.PENDING,
        db_index=True,
    )
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_attendance_corrections",
    )
    review_notes = models.TextField(blank=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["approval_status", "-created_at"], name="idx_att_corr_status_ts"),
        ]

    def clean(self) -> None:
        if self.previous_status == self.requested_status:
            raise ValidationError({"requested_status": "Requested status must differ from the current status."})

    def __str__(self) -> str:
        return f"Correction {self.record.student.register_number}: {self.previous_status} → {self.requested_status} ({self.approval_status})"


class AttendanceCorrectionAudit(models.Model):
    """Immutable audit log for all attendance edits and correction approvals."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    record = models.ForeignKey(
        AttendanceRecord,
        on_delete=models.CASCADE,
        related_name="audit_history",
    )
    correction_request = models.ForeignKey(
        AttendanceCorrectionRequest,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_entries",
    )
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="attendance_audit_changes",
    )
    old_status = models.CharField(max_length=16, blank=True)
    new_status = models.CharField(max_length=16)
    reason = models.CharField(max_length=255, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["record", "-timestamp"], name="idx_att_audit_rec_ts"),
        ]

    def __str__(self) -> str:
        return f"{self.record.student.register_number}: {self.old_status} → {self.new_status}"


class AttendanceAlertLog(models.Model):
    """Deduplication ledger preventing duplicate Smart Attendance Alerts."""

    class AlertType(models.TextChoices):
        APPROACHING_SHORTAGE = "APPROACHING_SHORTAGE", "Approaching Attendance Shortage"
        BELOW_MINIMUM = "BELOW_MINIMUM", "Below Minimum Attendance"
        ELIGIBILITY_RESTORED = "ELIGIBILITY_RESTORED", "Attendance Eligibility Restored"
        CONSECUTIVE_ABSENCE = "CONSECUTIVE_ABSENCE", "Consecutive Absence Alert"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey(
        "students.StudentProfile",
        on_delete=models.CASCADE,
        related_name="attendance_alerts",
    )
    subject = models.ForeignKey(
        "academics.Subject",
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="attendance_alerts",
    )
    scope_key = models.CharField(max_length=48, default="OVERALL", db_index=True)
    alert_type = models.CharField(max_length=32, choices=AlertType.choices, db_index=True)
    state_fingerprint = models.CharField(max_length=120, db_index=True)
    notification = models.ForeignKey(
        "notifications.Notification",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="attendance_alert_logs",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "scope_key", "alert_type", "state_fingerprint"],
                name="uniq_att_alert_dedup",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.student.register_number} [{self.scope_key}] {self.alert_type}"


from apps.attendance.leave_models import (  # noqa: E402,F401
    LeaveApplication,
    LeaveApprovalHistory,
)
