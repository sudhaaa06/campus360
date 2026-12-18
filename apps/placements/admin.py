"""Django admin registrations for Campus360 Phase 7 Placement Management."""
from django.contrib import admin

from apps.placements.models import (
    Company,
    PlacementApplication,
    PlacementDrive,
    StudentPlacementProfile,
)


@admin.register(Company)
class CompanyAdmin(admin.ModelAdmin):
    list_display = ("name", "industry", "headquarters", "hr_contact_name", "is_active")
    list_filter = ("is_active", "industry")


@admin.register(StudentPlacementProfile)
class StudentPlacementProfileAdmin(admin.ModelAdmin):
    list_display = ("student", "resume_filename", "is_registered", "updated_at")
    list_filter = ("is_registered",)


@admin.register(PlacementDrive)
class PlacementDriveAdmin(admin.ModelAdmin):
    list_display = ("company", "job_title", "salary_package_lpa", "minimum_cgpa", "max_active_arrears", "application_deadline", "is_active")
    list_filter = ("is_active", "company")


@admin.register(PlacementApplication)
class PlacementApplicationAdmin(admin.ModelAdmin):
    list_display = ("student", "drive", "status", "current_round", "interview_at", "offered_package_lpa")
    list_filter = ("status", "drive__company")
