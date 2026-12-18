"""DRF serializers for Campus360 Smart Attendance endpoints."""
from rest_framework import serializers

from apps.attendance.models import (
    AttendanceCorrectionRequest,
    AttendanceRecord,
    AttendanceSession,
    AttendanceSettings,
)


class AttendanceSettingsSerializer(serializers.ModelSerializer):
    department_code = serializers.CharField(source="department.code", read_only=True, default="GLOBAL")

    class Meta:
        model = AttendanceSettings
        fields = [
            "id",
            "department",
            "department_code",
            "minimum_percentage",
            "warning_buffer_percentage",
            "consecutive_absence_threshold",
            "on_duty_treatment",
        ]


class AttendanceSessionSerializer(serializers.ModelSerializer):
    section_name = serializers.CharField(source="section.name", read_only=True)
    subject_code = serializers.CharField(source="subject.code", read_only=True)
    faculty_name = serializers.CharField(source="faculty.user.full_name", read_only=True)

    class Meta:
        model = AttendanceSession
        fields = [
            "id",
            "department",
            "academic_year",
            "semester",
            "section",
            "section_name",
            "subject",
            "subject_code",
            "faculty",
            "faculty_name",
            "date",
            "period_number",
            "topic",
            "mode",
            "qr_expires_at",
            "qr_is_active",
            "is_finalized",
        ]


class AttendanceRecordSerializer(serializers.ModelSerializer):
    register_number = serializers.CharField(source="student.register_number", read_only=True)
    student_name = serializers.CharField(source="student.user.full_name", read_only=True)
    subject_code = serializers.CharField(source="session.subject.code", read_only=True)
    date = serializers.DateField(source="session.date", read_only=True)
    period_number = serializers.IntegerField(source="session.period_number", read_only=True)

    class Meta:
        model = AttendanceRecord
        fields = [
            "id",
            "session",
            "student",
            "register_number",
            "student_name",
            "subject_code",
            "date",
            "period_number",
            "status",
            "marked_via",
            "remarks",
            "submitted_at",
        ]


class AttendanceCorrectionSerializer(serializers.ModelSerializer):
    register_number = serializers.CharField(source="record.student.register_number", read_only=True)
    subject_code = serializers.CharField(source="record.session.subject.code", read_only=True)

    class Meta:
        model = AttendanceCorrectionRequest
        fields = [
            "id",
            "record",
            "register_number",
            "subject_code",
            "previous_status",
            "requested_status",
            "reason",
            "approval_status",
            "review_notes",
            "reviewed_at",
            "created_at",
        ]
