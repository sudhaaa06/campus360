"""Django admin registrations for Campus360 Phase 5 Assignments & Study Materials."""
from django.contrib import admin

from apps.assignments.models import Assignment, AssignmentSubmission, StudyMaterial


@admin.register(StudyMaterial)
class StudyMaterialAdmin(admin.ModelAdmin):
    list_display = ("title", "subject", "material_type", "semester", "is_published", "file_size")
    list_filter = ("material_type", "is_published", "department")
    search_fields = ("title", "subject__code", "original_filename")


@admin.register(Assignment)
class AssignmentAdmin(admin.ModelAdmin):
    list_display = ("title", "subject", "section", "due_at", "max_marks", "is_published")
    list_filter = ("is_published", "department")
    search_fields = ("title", "subject__code", "section__name")


@admin.register(AssignmentSubmission)
class AssignmentSubmissionAdmin(admin.ModelAdmin):
    list_display = ("assignment", "student", "status", "is_late", "marks_obtained", "submitted_at")
    list_filter = ("status", "is_late")
    search_fields = ("student__register_number", "assignment__title")
