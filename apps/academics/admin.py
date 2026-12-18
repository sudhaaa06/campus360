from django.contrib import admin

from .models import (
    AcademicEvent,
    AcademicYear,
    CampusRoom,
    Course,
    Department,
    FacultyUnavailability,
    Section,
    Semester,
    Subject,
    SubjectWeeklyRequirement,
    TimetableConfiguration,
    TimetableEntry,
)


@admin.register(CampusRoom)
class CampusRoomAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "room_type", "department", "capacity", "is_active")
    list_filter = ("room_type", "is_active")


@admin.register(TimetableConfiguration)
class TimetableConfigurationAdmin(admin.ModelAdmin):
    list_display = ("name", "department", "semester", "periods_per_day", "period_duration_minutes", "is_active")


@admin.register(SubjectWeeklyRequirement)
class SubjectWeeklyRequirementAdmin(admin.ModelAdmin):
    list_display = ("section", "subject", "semester", "weekly_hours", "requires_lab")


@admin.register(FacultyUnavailability)
class FacultyUnavailabilityAdmin(admin.ModelAdmin):
    list_display = ("faculty", "day_of_week", "period_number", "reason")


@admin.register(TimetableEntry)
class TimetableEntryAdmin(admin.ModelAdmin):
    list_display = ("section", "subject", "faculty", "room", "day_of_week", "period_number", "is_manual_override")
    list_filter = ("semester", "day_of_week", "is_manual_override")


@admin.register(Department)
class DepartmentAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "hod", "is_active")
    list_filter = ("is_active",)
    search_fields = ("code", "name")


@admin.register(AcademicYear)
class AcademicYearAdmin(admin.ModelAdmin):
    list_display = ("label", "start_date", "end_date", "is_current")
    list_filter = ("is_current",)


@admin.register(Semester)
class SemesterAdmin(admin.ModelAdmin):
    list_display = ("name", "academic_year", "number", "term_type", "is_current")
    list_filter = ("academic_year", "term_type", "is_current")


@admin.register(Course)
class CourseAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "department", "degree_level", "is_active")
    list_filter = ("department", "degree_level", "is_active")
    search_fields = ("code", "name")


@admin.register(Subject)
class SubjectAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "course", "semester_number", "credits", "subject_type", "is_active")
    list_filter = ("department", "course", "semester_number", "subject_type", "is_active")
    search_fields = ("code", "name")


@admin.register(Section)
class SectionAdmin(admin.ModelAdmin):
    list_display = ("name", "course", "semester", "batch_label", "class_advisor", "capacity", "is_active", "is_archived")
    list_filter = ("course", "academic_year", "is_active", "is_archived")
    search_fields = ("name", "batch_label")


@admin.register(AcademicEvent)
class AcademicEventAdmin(admin.ModelAdmin):
    list_display = ("title", "event_type", "academic_year", "department", "start_date", "end_date", "is_holiday", "is_archived")
    list_filter = ("event_type", "is_holiday", "academic_year", "is_archived")
    search_fields = ("title", "description")
