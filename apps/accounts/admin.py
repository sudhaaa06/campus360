from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import AdminAuditLog, LoginActivity, User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    ordering = ("email",)
    list_display = ("email", "full_name", "role", "is_active", "is_staff", "last_login")
    list_filter = ("role", "is_active", "is_staff")
    search_fields = ("email", "full_name", "phone_number")
    readonly_fields = ("id", "last_login", "last_login_ip", "date_joined", "created_at", "updated_at")
    fieldsets = (
        (None, {"fields": ("id", "email", "password")}),
        ("Institutional Identity", {"fields": ("full_name", "phone_number", "role")}),
        ("Access & Security", {"fields": ("is_active", "is_staff", "is_superuser", "must_change_password", "groups", "user_permissions")}),
        ("Audit", {"fields": ("last_login", "last_login_ip", "date_joined", "created_at", "updated_at")}),
    )
    add_fieldsets = (
        (None, {
            "classes": ("wide",),
            "fields": ("email", "full_name", "role", "password1", "password2", "is_active", "is_staff"),
        }),
    )


@admin.register(LoginActivity)
class LoginActivityAdmin(admin.ModelAdmin):
    list_display = ("attempted_email", "user", "status", "ip_address", "timestamp")
    list_filter = ("status", "timestamp")
    search_fields = ("attempted_email", "user__full_name", "ip_address")
    readonly_fields = ("id", "user", "attempted_email", "status", "ip_address", "user_agent", "session_key", "failure_reason", "timestamp")

    def has_add_permission(self, request):
        return False


@admin.register(AdminAuditLog)
class AdminAuditLogAdmin(admin.ModelAdmin):
    list_display = ("action", "target_model", "summary", "actor", "ip_address", "timestamp")
    list_filter = ("action", "target_model", "timestamp")
    search_fields = ("summary", "target_id", "actor__email", "actor__full_name")
    readonly_fields = ("id", "actor", "action", "target_model", "target_id", "summary", "details", "ip_address", "timestamp")

    def has_add_permission(self, request):
        return False
