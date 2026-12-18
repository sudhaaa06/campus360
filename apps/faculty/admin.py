from django.contrib import admin

from .models import FacultyProfile, FacultySubjectAssignment


@admin.register(FacultyProfile)
class FacultyProfileAdmin(admin.ModelAdmin):
    list_display = ("employee_id", "user", "department", "designation", "is_active")
    list_filter = ("department", "designation", "is_active")
    search_fields = ("employee_id", "user__full_name", "user__email")


@admin.register(FacultySubjectAssignment)
class FacultySubjectAssignmentAdmin(admin.ModelAdmin):
    list_display = ("faculty", "subject", "section", "semester", "is_primary", "is_active")
    list_filter = ("academic_year", "semester", "is_active")
    search_fields = ("faculty__employee_id", "faculty__user__full_name", "subject__code", "section__name")
