"""Forms for Campus360 Phase 4 Smart Attendance Management."""
from django import forms

from apps.academics.models import Department, Section, Semester, Subject
from apps.attendance.models import (
    AttendanceCorrectionRequest,
    AttendanceRecord,
    AttendanceSettings,
)


class AttendanceSessionSelectForm(forms.Form):
    """Select class context (department, semester, section, subject, date, period)."""

    department = forms.ModelChoiceField(queryset=Department.objects.filter(is_archived=False, is_active=True))
    semester = forms.ModelChoiceField(queryset=Semester.objects.filter(is_archived=False))
    section = forms.ModelChoiceField(queryset=Section.objects.filter(is_archived=False, is_active=True))
    subject = forms.ModelChoiceField(queryset=Subject.objects.filter(is_archived=False, is_active=True))
    date = forms.DateField(widget=forms.DateInput(attrs={"type": "date"}))
    period_number = forms.IntegerField(min_value=1, max_value=12, initial=1)
    topic = forms.CharField(max_length=200, required=False)


class QRSessionCreateForm(AttendanceSessionSelectForm):
    """Select class context plus short QR expiration window."""

    expiry_minutes = forms.IntegerField(
        min_value=1,
        max_value=30,
        initial=5,
        help_text="QR code validity window in minutes (1–30).",
    )


class AttendanceCorrectionSubmitForm(forms.Form):
    """Request an attendance status correction with justification."""

    requested_status = forms.ChoiceField(choices=AttendanceRecord.Status.choices)
    reason = forms.CharField(
        widget=forms.Textarea(attrs={"rows": 3, "placeholder": "Provide reason or OD/medical reference..."}),
    )


class AttendanceSettingsForm(forms.ModelForm):
    """Configure threshold, warning buffer, consecutive absence limit, and OD treatment."""

    class Meta:
        model = AttendanceSettings
        fields = [
            "department",
            "minimum_percentage",
            "warning_buffer_percentage",
            "consecutive_absence_threshold",
            "on_duty_treatment",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.filter(is_archived=False, is_active=True)
        self.fields["department"].required = False
        self.fields["department"].empty_label = "Institution-wide Default"
