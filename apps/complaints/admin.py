"""Django admin registrations for Campus360 Phase 6 Campus Complaint Management."""
from django.contrib import admin

from apps.complaints.models import Complaint, ComplaintActivity


@admin.register(Complaint)
class ComplaintAdmin(admin.ModelAdmin):
    list_display = ("ticket_id", "title", "category", "priority", "status", "department", "assigned_to", "escalation_level", "created_at")
    list_filter = ("category", "priority", "status", "escalation_level")
    search_fields = ("ticket_id", "title", "submitted_by__email")


@admin.register(ComplaintActivity)
class ComplaintActivityAdmin(admin.ModelAdmin):
    list_display = ("complaint", "action", "from_status", "to_status", "actor", "timestamp")
    readonly_fields = [f.name for f in ComplaintActivity._meta.fields]
