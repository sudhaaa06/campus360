from django.contrib import admin

from .models import ParentProfile, StudentEnrollment, StudentProfile


@admin.register(ParentProfile)
class ParentProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "relationship", "emergency_contact")
    list_filter = ("relationship",)
    search_fields = ("user__full_name", "user__email")


@admin.register(StudentProfile)
class StudentProfileAdmin(admin.ModelAdmin):
    list_display = ("register_number", "roll_number", "user", "department", "course", "current_semester_number", "academic_status", "is_placement_eligible")
    list_filter = ("department", "course", "academic_status", "is_placement_eligible")
    search_fields = ("register_number", "roll_number", "user__full_name", "user__email")
    filter_horizontal = ("parents",)


@admin.register(StudentEnrollment)
class StudentEnrollmentAdmin(admin.ModelAdmin):
    list_display = ("student", "section", "academic_year", "semester", "status", "enrolled_at")
    list_filter = ("academic_year", "semester", "status")
    search_fields = ("student__register_number", "student__user__full_name", "section__name")
