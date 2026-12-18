from django.contrib import admin

from .models import Announcement, Notification, NotificationDeliveryLog, NotificationPreference


@admin.register(Announcement)
class AnnouncementAdmin(admin.ModelAdmin):
    list_display = ("title", "category", "priority", "department", "target_role", "is_pinned", "is_published", "created_at")
    list_filter = ("category", "priority", "is_pinned", "is_published", "department", "target_role")
    search_fields = ("title", "content", "author__full_name", "author__email")


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ("title", "recipient", "event_type", "notification_type", "is_read", "created_at")
    list_filter = ("event_type", "notification_type", "is_read", "created_at")
    search_fields = ("title", "message", "event_key", "recipient__email", "recipient__full_name")


@admin.register(NotificationPreference)
class NotificationPreferenceAdmin(admin.ModelAdmin):
    list_display = ("user", "in_app_enabled", "websocket_enabled", "email_enabled", "browser_push_enabled")


@admin.register(NotificationDeliveryLog)
class NotificationDeliveryLogAdmin(admin.ModelAdmin):
    list_display = ("notification", "channel", "status", "attempts", "dispatched_at", "created_at")
    list_filter = ("channel", "status")
