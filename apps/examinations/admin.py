"""Django admin registrations for Campus360 Phase 5 Examination & Grading models."""
from django.contrib import admin

from apps.examinations.models import (
    Examination,
    GradeScaleBand,
    GradingScheme,
    MarkAuditLog,
    StudentMark,
)


class GradeScaleBandInline(admin.TabularInline):
    model = GradeScaleBand
    extra = 1


@admin.register(GradingScheme)
class GradingSchemeAdmin(admin.ModelAdmin):
    list_display = ("name", "department", "max_grade_point", "is_active")
    inlines = [GradeScaleBandInline]


@admin.register(Examination)
class ExaminationAdmin(admin.ModelAdmin):
    list_display = ("title", "exam_type", "subject", "section", "exam_date", "max_marks", "passing_marks", "result_status")
    list_filter = ("exam_type", "result_status", "department")
    search_fields = ("title", "subject__code", "section__name")


@admin.register(StudentMark)
class StudentMarkAdmin(admin.ModelAdmin):
    list_display = ("examination", "student", "marks_obtained", "is_absent", "percentage", "letter_grade", "grade_point", "is_pass")
    list_filter = ("is_pass", "is_absent", "letter_grade")
    search_fields = ("student__register_number", "examination__title")


@admin.register(MarkAuditLog)
class MarkAuditLogAdmin(admin.ModelAdmin):
    list_display = ("examination", "action", "changed_by", "previous_status", "new_status", "timestamp")
    readonly_fields = [f.name for f in MarkAuditLog._meta.fields]
