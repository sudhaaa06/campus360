"""Core academic structure models for Campus360."""
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q


class Department(models.Model):
    """Academic department managed by a Head of Department (HOD)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    code = models.CharField(max_length=16, unique=True, db_index=True)
    name = models.CharField(max_length=150, unique=True)
    short_name = models.CharField(max_length=50, blank=True)
    description = models.TextField(blank=True)
    hod = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="headed_department",
    )
    established_year = models.PositiveIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code", "name"]
        indexes = [
            models.Index(fields=["is_active", "code"], name="idx_dept_active_code"),
        ]

    def clean(self) -> None:
        if self.hod and self.hod.role != self.hod.Role.HOD:
            raise ValidationError({"hod": "Assigned Head of Department must have the HOD role."})

    def __str__(self) -> str:
        return f"{self.code} — {self.name}"


class AcademicYear(models.Model):
    """Institutional academic calendar year (e.g., 2026-2027)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    label = models.CharField(max_length=20, unique=True, db_index=True)
    start_date = models.DateField()
    end_date = models.DateField()
    is_current = models.BooleanField(default=False, db_index=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-start_date"]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__gt=F("start_date")),
                name="chk_acad_year_dates",
            ),
        ]

    def clean(self) -> None:
        if self.start_date and self.end_date and self.end_date <= self.start_date:
            raise ValidationError({"end_date": "End date must be after start date."})

    def save(self, *args, **kwargs):
        if self.is_current:
            AcademicYear.objects.filter(is_current=True).exclude(pk=self.pk).update(is_current=False)
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return self.label


class Semester(models.Model):
    """Semester term belonging to an AcademicYear."""

    class TermType(models.TextChoices):
        ODD = "ODD", "Odd"
        EVEN = "EVEN", "Even"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="semesters",
    )
    number = models.PositiveSmallIntegerField()
    name = models.CharField(max_length=60)
    term_type = models.CharField(max_length=10, choices=TermType.choices, default=TermType.ODD)
    start_date = models.DateField()
    end_date = models.DateField()
    is_current = models.BooleanField(default=False, db_index=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-academic_year__start_date", "number"]
        constraints = [
            models.UniqueConstraint(
                fields=["academic_year", "number"],
                name="uniq_semester_year_number",
            ),
            models.CheckConstraint(
                condition=Q(number__gte=1) & Q(number__lte=12),
                name="chk_semester_number_range",
            ),
            models.CheckConstraint(
                condition=Q(end_date__gt=F("start_date")),
                name="chk_semester_dates",
            ),
        ]
        indexes = [
            models.Index(fields=["academic_year", "is_current"], name="idx_sem_year_current"),
        ]

    def clean(self) -> None:
        if self.start_date and self.end_date and self.end_date <= self.start_date:
            raise ValidationError({"end_date": "End date must be after start date."})

    def __str__(self) -> str:
        return f"{self.name} ({self.academic_year.label})"


class Course(models.Model):
    """Degree program offered by a Department (e.g., B.Tech Information Technology)."""

    class DegreeLevel(models.TextChoices):
        UG = "UG", "Undergraduate"
        PG = "PG", "Postgraduate"
        PHD = "PHD", "Doctoral"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name="courses",
    )
    code = models.CharField(max_length=24, unique=True, db_index=True)
    name = models.CharField(max_length=150)
    degree_level = models.CharField(max_length=10, choices=DegreeLevel.choices, default=DegreeLevel.UG)
    duration_years = models.PositiveSmallIntegerField(default=4)
    total_semesters = models.PositiveSmallIntegerField(default=8)
    is_active = models.BooleanField(default=True, db_index=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["code", "name"]
        indexes = [
            models.Index(fields=["department", "is_active"], name="idx_course_dept_active"),
        ]

    def __str__(self) -> str:
        return f"{self.code} — {self.name}"


class Subject(models.Model):
    """Academic course subject mapped to a department and degree program."""

    class SubjectType(models.TextChoices):
        CORE = "CORE", "Core"
        THEORY = "THEORY", "Theory"
        ELECTIVE = "ELECTIVE", "Elective"
        LAB = "LAB", "Laboratory"
        PROJECT = "PROJECT", "Project"
        INTERNSHIP = "INTERNSHIP", "Internship"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    department = models.ForeignKey(
        Department,
        on_delete=models.PROTECT,
        related_name="subjects",
    )
    course = models.ForeignKey(
        Course,
        on_delete=models.CASCADE,
        related_name="subjects",
    )
    code = models.CharField(max_length=24, unique=True, db_index=True)
    name = models.CharField(max_length=160)
    semester_number = models.PositiveSmallIntegerField()
    credits = models.DecimalField(max_digits=4, decimal_places=1, default=4.0)
    subject_type = models.CharField(max_length=20, choices=SubjectType.choices, default=SubjectType.CORE)
    syllabus_summary = models.TextField(blank=True)
    syllabus_units = models.JSONField(default=list, blank=True)
    syllabus_pdf = models.FileField(upload_to="academics/syllabi/", null=True, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["semester_number", "code"]
        indexes = [
            models.Index(fields=["course", "semester_number"], name="idx_subj_course_sem"),
            models.Index(fields=["department", "is_active"], name="idx_subj_dept_active"),
        ]

    def clean(self) -> None:
        if self.course_id and self.department_id and self.course.department_id != self.department_id:
            raise ValidationError({"department": "Subject department must match the parent course's department."})

    def __str__(self) -> str:
        return f"{self.code} — {self.name}"


class Section(models.Model):
    """Class section / cohort within a Course and Semester."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    course = models.ForeignKey(
        Course,
        on_delete=models.CASCADE,
        related_name="sections",
    )
    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.PROTECT,
        related_name="sections",
    )
    semester = models.ForeignKey(
        Semester,
        on_delete=models.PROTECT,
        related_name="sections",
    )
    name = models.CharField(max_length=24)
    batch_label = models.CharField(max_length=24, blank=True)
    capacity = models.PositiveSmallIntegerField(default=60)
    class_advisor = models.ForeignKey(
        "faculty.FacultyProfile",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="advised_sections",
    )
    is_active = models.BooleanField(default=True, db_index=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["course__code", "name"]
        constraints = [
            models.UniqueConstraint(
                fields=["course", "semester", "name"],
                name="uniq_section_course_sem_name",
            ),
        ]
        indexes = [
            models.Index(fields=["course", "academic_year"], name="idx_section_course_year"),
            models.Index(fields=["semester", "is_active"], name="idx_section_sem_active"),
        ]

    def clean(self) -> None:
        if self.semester_id and self.academic_year_id and self.semester.academic_year_id != self.academic_year_id:
            raise ValidationError({"semester": "Semester must belong to the selected Academic Year."})

    def __str__(self) -> str:
        return f"{self.name} ({self.course.code} • Sem {self.semester.number})"


class AcademicEvent(models.Model):
    """Academic calendar milestones and institutional/departmental holidays."""

    class EventType(models.TextChoices):
        HOLIDAY = "HOLIDAY", "Holiday"
        ACADEMIC = "ACADEMIC", "Academic Milestone"
        EXAM = "EXAM", "Examination Window"
        EVENT = "EVENT", "Institutional Event"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    academic_year = models.ForeignKey(
        AcademicYear,
        on_delete=models.CASCADE,
        related_name="calendar_events",
    )
    semester = models.ForeignKey(
        Semester,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="calendar_events",
    )
    department = models.ForeignKey(
        Department,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="calendar_events",
        help_text="Leave empty for an institution-wide calendar entry.",
    )
    title = models.CharField(max_length=160)
    event_type = models.CharField(
        max_length=24,
        choices=EventType.choices,
        default=EventType.ACADEMIC,
        db_index=True,
    )
    start_date = models.DateField(db_index=True)
    end_date = models.DateField()
    is_holiday = models.BooleanField(default=False, db_index=True)
    description = models.TextField(blank=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["start_date", "title"]
        constraints = [
            models.CheckConstraint(
                condition=Q(end_date__gte=F("start_date")),
                name="chk_acad_event_dates",
            ),
        ]
        indexes = [
            models.Index(fields=["academic_year", "start_date"], name="idx_event_year_start"),
            models.Index(fields=["is_holiday", "is_archived"], name="idx_event_holiday_arch"),
        ]

    def clean(self) -> None:
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": "End date cannot be earlier than start date."})
        if self.semester_id and self.academic_year_id and self.semester.academic_year_id != self.academic_year_id:
            raise ValidationError({"semester": "Semester must belong to the selected Academic Year."})

    def save(self, *args, **kwargs):
        if self.event_type == self.EventType.HOLIDAY:
            self.is_holiday = True
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.title} ({self.start_date})"


from apps.academics.timetable_models import (  # noqa: E402,F401
    CampusRoom,
    FacultyUnavailability,
    SubjectWeeklyRequirement,
    TimetableConfiguration,
    TimetableEntry,
)
