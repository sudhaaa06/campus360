"""Smart Timetable, Room Allocation, Faculty Availability & Scheduling Models."""
import uuid
from datetime import datetime, time, timedelta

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

WEEKDAY_CHOICES = [
    (0, "Monday"),
    (1, "Tuesday"),
    (2, "Wednesday"),
    (3, "Thursday"),
    (4, "Friday"),
    (5, "Saturday"),
]
WEEKDAY_LABELS = dict(WEEKDAY_CHOICES)


def default_working_days() -> list[int]:
    return [0, 1, 2, 3, 4]


def default_break_periods() -> list[int]:
    return [4]


class CampusRoom(models.Model):
    """Classroom, laboratory, or seminar hall available for timetable scheduling."""

    class RoomType(models.TextChoices):
        CLASSROOM = "CLASSROOM", "Classroom"
        LAB = "LAB", "Laboratory"
        SEMINAR_HALL = "SEMINAR_HALL", "Seminar Hall"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=24, unique=True, db_index=True)
    name = models.CharField(max_length=120)
    room_type = models.CharField(max_length=16, choices=RoomType.choices, default=RoomType.CLASSROOM, db_index=True)
    department = models.ForeignKey(
        Department,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="rooms",
        help_text="Leave blank for shared institutional classrooms/labs.",
    )
    capacity = models.PositiveSmallIntegerField(default=60)
    building = models.CharField(max_length=80, blank=True)
    floor = models.CharField(max_length=24, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["room_type", "code"]

    def __str__(self) -> str:
        return f"{self.code} ({self.get_room_type_display()}, Cap {self.capacity})"


class TimetableConfiguration(models.Model):
    """Working days, period count, break periods, and slot duration rules for a semester."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120, default="Standard Academic Week")
    department = models.ForeignKey(
        Department,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="timetable_configs",
        help_text="Optional department scope; blank applies institution-wide.",
    )
    semester = models.ForeignKey(
        Semester,
        on_delete=models.CASCADE,
        related_name="timetable_configs",
    )
    working_days = models.JSONField(default=default_working_days, help_text="Weekday integers 0=Mon..5=Sat")
    periods_per_day = models.PositiveSmallIntegerField(default=7)
    period_duration_minutes = models.PositiveSmallIntegerField(default=50)
    break_duration_minutes = models.PositiveSmallIntegerField(default=30)
    start_time = models.TimeField(default=time(9, 0))
    break_periods = models.JSONField(
        default=default_break_periods,
        help_text="1-indexed period numbers reserved for breaks/lunch (e.g., [4]).",
    )
    is_published = models.BooleanField(default=True, db_index=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def clean(self) -> None:
        if self.periods_per_day < 1 or self.periods_per_day > 12:
            raise ValidationError({"periods_per_day": "Periods per day must be between 1 and 12."})
        if self.period_duration_minutes < 20 or self.period_duration_minutes > 180:
            raise ValidationError({"period_duration_minutes": "Period duration must be between 20 and 180 minutes."})
        days = self.normalized_working_days()
        if not days:
            raise ValidationError({"working_days": "Select at least one working day."})

    def normalized_working_days(self) -> list[int]:
        raw = self.working_days if isinstance(self.working_days, list) else default_working_days()
        valid = sorted({int(d) for d in raw if str(d).isdigit() and 0 <= int(d) <= 5})
        return valid or default_working_days()

    def normalized_break_periods(self) -> list[int]:
        raw = self.break_periods if isinstance(self.break_periods, list) else []
        return sorted({int(p) for p in raw if str(p).isdigit() and 1 <= int(p) <= self.periods_per_day})

    def teaching_periods(self) -> list[int]:
        breaks = set(self.normalized_break_periods())
        return [p for p in range(1, self.periods_per_day + 1) if p not in breaks]

    def get_period_slots(self) -> list[dict]:
        """Compute exact ordered period/break start and end times across the day."""
        breaks = set(self.normalized_break_periods())
        cursor = datetime.combine(datetime(2026, 1, 1).date(), self.start_time)
        slots = []
        for p in range(1, self.periods_per_day + 1):
            is_brk = p in breaks
            is_lunch = is_brk and cursor.hour >= 12
            dur = self.break_duration_minutes if is_brk else self.period_duration_minutes
            end_dt = cursor + timedelta(minutes=dur)
            break_title = f"Lunch Break (P{p})" if is_lunch else f"Break (P{p})"
            slots.append(
                {
                    "period_number": p,
                    "is_break": is_brk,
                    "is_lunch": is_lunch,
                    "label": break_title if is_brk else f"Period {p}",
                    "time_range": f"{cursor:%H:%M}–{end_dt:%H:%M}",
                    "start_time": cursor.time(),
                    "end_time": end_dt.time(),
                    "start_str": cursor.strftime("%I:%M %p").lstrip("0"),
                    "end_str": end_dt.strftime("%I:%M %p").lstrip("0"),
                }
            )
            cursor = end_dt
        return slots

    def __str__(self) -> str:
        dept = self.department.code if self.department_id else "Global"
        return f"{self.name} ({dept} • {self.semester})"


class SubjectWeeklyRequirement(models.Model):
    """Configures weekly periods required and lab room constraint per section-subject."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="weekly_requirements")
    subject = models.ForeignKey(Subject, on_delete=models.CASCADE, related_name="weekly_requirements")
    semester = models.ForeignKey(Semester, on_delete=models.CASCADE, related_name="weekly_requirements")
    weekly_hours = models.PositiveSmallIntegerField(default=3)
    requires_lab = models.BooleanField(default=False)
    consecutive_periods = models.PositiveSmallIntegerField(default=1)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["section__name", "subject__code"]
        constraints = [
            models.UniqueConstraint(
                fields=["section", "subject", "semester"],
                name="uniq_tt_req_sec_subj_sem",
            ),
        ]

    def clean(self) -> None:
        if self.weekly_hours < 1 or self.weekly_hours > 20:
            raise ValidationError({"weekly_hours": "Weekly hours must be between 1 and 20."})
        if self.subject_id and self.subject.subject_type == Subject.SubjectType.LAB:
            self.requires_lab = True

    def save(self, *args, **kwargs):
        if self.subject_id and self.subject.subject_type == Subject.SubjectType.LAB:
            self.requires_lab = True
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        kind = "Lab" if self.requires_lab else "Theory"
        return f"{self.section.name} • {self.subject.code} ({self.weekly_hours} hrs/wk, {kind})"


class FacultyUnavailability(models.Model):
    """Explicit day-period slots during which a faculty member cannot be scheduled."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    faculty = models.ForeignKey(
        "faculty.FacultyProfile",
        on_delete=models.CASCADE,
        related_name="unavailable_slots",
    )
    day_of_week = models.PositiveSmallIntegerField(choices=WEEKDAY_CHOICES, db_index=True)
    period_number = models.PositiveSmallIntegerField()
    reason = models.CharField(max_length=160, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["faculty__employee_id", "day_of_week", "period_number"]
        constraints = [
            models.UniqueConstraint(
                fields=["faculty", "day_of_week", "period_number"],
                name="uniq_faculty_unavail_slot",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.faculty.employee_id} unavailable {WEEKDAY_LABELS.get(self.day_of_week)} P{self.period_number}"


class TimetableEntry(models.Model):
    """Single scheduled class slot with DB-enforced conflict prevention."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    configuration = models.ForeignKey(
        TimetableConfiguration,
        on_delete=models.CASCADE,
        related_name="entries",
    )
    academic_year = models.ForeignKey(AcademicYear, on_delete=models.PROTECT, related_name="timetable_entries")
    semester = models.ForeignKey(Semester, on_delete=models.PROTECT, related_name="timetable_entries")
    section = models.ForeignKey(Section, on_delete=models.CASCADE, related_name="timetable_entries")
    subject = models.ForeignKey(Subject, on_delete=models.PROTECT, related_name="timetable_entries")
    faculty = models.ForeignKey(
        "faculty.FacultyProfile",
        on_delete=models.PROTECT,
        related_name="timetable_entries",
    )
    room = models.ForeignKey(CampusRoom, on_delete=models.PROTECT, related_name="timetable_entries")
    day_of_week = models.PositiveSmallIntegerField(choices=WEEKDAY_CHOICES, db_index=True)
    period_number = models.PositiveSmallIntegerField(db_index=True)
    is_manual_override = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="created_timetable_entries",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["day_of_week", "period_number", "section__name"]
        constraints = [
            models.UniqueConstraint(
                fields=["semester", "section", "day_of_week", "period_number"],
                name="uniq_tt_section_day_period",
            ),
            models.UniqueConstraint(
                fields=["semester", "faculty", "day_of_week", "period_number"],
                name="uniq_tt_faculty_day_period",
            ),
            models.UniqueConstraint(
                fields=["semester", "room", "day_of_week", "period_number"],
                name="uniq_tt_room_day_period",
            ),
        ]
        indexes = [
            models.Index(fields=["section", "day_of_week"], name="idx_tt_sec_day"),
            models.Index(fields=["faculty", "day_of_week"], name="idx_tt_fac_day"),
        ]

    @property
    def day_name(self) -> str:
        return WEEKDAY_LABELS.get(self.day_of_week, str(self.day_of_week))

    def __str__(self) -> str:
        return f"{self.section.name} • {self.day_name} P{self.period_number}: {self.subject.code} ({self.room.code})"
