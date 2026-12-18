from django.contrib import admin

from .models import (
    AttendanceAlertLog,
    AttendanceCorrectionAudit,
    AttendanceCorrectionRequest,
    AttendanceRecord,
    AttendanceSession,
    AttendanceSettings,
    LeaveApplication,
    LeaveApprovalHistory,
)


@admin.register(LeaveApplication)
class LeaveApplicationAdmin(admin.ModelAdmin):
    list_display = ("student", "leave_type", "start_date", "end_date", "status", "class_advisor", "department")
    list_filter = ("status", "leave_type", "department")
    search_fields = ("student__register_number", "reason")


@admin.register(LeaveApprovalHistory)
class LeaveApprovalHistoryAdmin(admin.ModelAdmin):
    list_display = ("leave_application", "action", "from_status", "to_status", "actor", "timestamp")
    readonly_fields = [f.name for f in LeaveApprovalHistory._meta.fields]


@admin.register(AttendanceSettings)
class AttendanceSettingsAdmin(admin.ModelAdmin):
    list_display = ("department", "minimum_percentage", "warning_buffer_percentage", "consecutive_absence_threshold", "on_duty_treatment")


@admin.register(AttendanceSession)
class AttendanceSessionAdmin(admin.ModelAdmin):
    list_display = ("section", "subject", "date", "period_number", "faculty", "mode", "is_finalized")
    list_filter = ("department", "semester", "mode", "is_finalized", "date")
    search_fields = ("section__name", "subject__code", "faculty__employee_id")


@admin.register(AttendanceRecord)
class AttendanceRecordAdmin(admin.ModelAdmin):
    list_display = ("student", "session", "status", "marked_via", "updated_at")
    list_filter = ("status", "marked_via")
    search_fields = ("student__register_number", "student__user__full_name")


@admin.register(AttendanceCorrectionRequest)
class AttendanceCorrectionRequestAdmin(admin.ModelAdmin):
    list_display = ("record", "previous_status", "requested_status", "approval_status", "requested_by", "reviewed_by", "created_at")
    list_filter = ("approval_status", "created_at")


@admin.register(AttendanceCorrectionAudit)
class AttendanceCorrectionAuditAdmin(admin.ModelAdmin):
    list_display = ("record", "old_status", "new_status", "changed_by", "timestamp")
    readonly_fields = ("id", "record", "correction_request", "changed_by", "old_status", "new_status", "reason", "timestamp")


@admin.register(AttendanceAlertLog)
class AttendanceAlertLogAdmin(admin.ModelAdmin):
    list_display = ("student", "scope_key", "alert_type", "state_fingerprint", "created_at")
    list_filter = ("alert_type", "created_at")
