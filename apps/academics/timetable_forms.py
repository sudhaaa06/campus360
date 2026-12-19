"""Forms for Campus360 Phase 6 Smart Timetable Configuration, Rooms, Requirements & Manual Edits."""
from django import forms
from django.core.exceptions import ValidationError

from apps.academics.models import Department, Section, Semester, Subject
from apps.academics.timetable_models import (
    WEEKDAY_CHOICES,
    CampusRoom,
    FacultyUnavailability,
    SubjectWeeklyRequirement,
    TimetableConfiguration,
)
from apps.faculty.models import FacultyProfile


class CampusRoomForm(forms.ModelForm):
    class Meta:
        model = CampusRoom
        fields = ["code", "name", "room_type", "department", "capacity", "building", "floor", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.filter(is_archived=False, is_active=True)
        self.fields["department"].required = False
        self.fields["department"].empty_label = "Shared Institutional Room"


class TimetableConfigurationForm(forms.ModelForm):
    working_days_select = forms.MultipleChoiceField(
        choices=WEEKDAY_CHOICES,
        widget=forms.CheckboxSelectMultiple,
        initial=[0, 1, 2, 3, 4],
        label="Working Days",
    )
    break_periods_csv = forms.CharField(
        required=False,
        initial="4",
        label="Break Period Numbers (comma-separated, e.g., 4)",
    )

    class Meta:
        model = TimetableConfiguration
        fields = [
            "name",
            "department",
            "semester",
            "periods_per_day",
            "period_duration_minutes",
            "break_duration_minutes",
            "start_time",
            "is_published",
            "is_active",
        ]
        widgets = {"start_time": forms.TimeInput(attrs={"type": "time"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.filter(is_archived=False, is_active=True)
        self.fields["department"].required = False
        self.fields["department"].empty_label = "Institution-wide Default"
        self.fields["semester"].queryset = Semester.objects.filter(is_archived=False)
        if self.instance and self.instance.pk:
            self.fields["working_days_select"].initial = self.instance.normalized_working_days()
            self.fields["break_periods_csv"].initial = ",".join(
                str(x) for x in self.instance.normalized_break_periods()
            )

    def clean(self):
        cleaned = super().clean()
        days = [int(x) for x in cleaned.get("working_days_select", [])]
        if not days:
            raise ValidationError({"working_days_select": "Select at least one working day."})
        raw_breaks = (cleaned.get("break_periods_csv") or "").strip()
        breaks = []
        if raw_breaks:
            for part in raw_breaks.split(","):
                part = part.strip()
                if part:
                    if not part.isdigit():
                        raise ValidationError({"break_periods_csv": "Break periods must be comma-separated integers."})
                    breaks.append(int(part))
        cleaned["_working_days"] = sorted(set(days))
        cleaned["_break_periods"] = sorted(set(breaks))
        return cleaned

    def save(self, commit=True):
        inst = super().save(commit=False)
        inst.working_days = self.cleaned_data["_working_days"]
        inst.break_periods = self.cleaned_data["_break_periods"]
        if commit:
            inst.save()
        return inst


class FacultyUnavailabilityForm(forms.ModelForm):
    class Meta:
        model = FacultyUnavailability
        fields = ["faculty", "day_of_week", "period_number", "reason"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["faculty"].queryset = FacultyProfile.objects.filter(is_archived=False, is_active=True).select_related("user")


class SubjectWeeklyRequirementForm(forms.ModelForm):
    class Meta:
        model = SubjectWeeklyRequirement
        fields = ["section", "subject", "semester", "weekly_hours", "requires_lab", "consecutive_periods"]


class ManualTimetableSlotForm(forms.Form):
    """Manual timetable slot assignment validated against all hard scheduling constraints."""

    section = forms.ModelChoiceField(
        queryset=Section.objects.filter(is_archived=False, is_active=True).select_related("course", "semester")
    )
    subject = forms.ModelChoiceField(
        queryset=Subject.objects.filter(is_archived=False, is_active=True).select_related("course")
    )
    faculty = forms.ModelChoiceField(
        queryset=FacultyProfile.objects.filter(is_archived=False, is_active=True).select_related("user", "department")
    )
    room = forms.ModelChoiceField(queryset=CampusRoom.objects.filter(is_archived=False, is_active=True))
    day_of_week = forms.TypedChoiceField(choices=WEEKDAY_CHOICES, coerce=int)
    period_number = forms.IntegerField(min_value=1, max_value=12)
