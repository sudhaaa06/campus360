"""DRF serializers for Announcement and Notification endpoints."""
from rest_framework import serializers

from apps.notifications.models import (
    Announcement,
    Notification,
    NotificationDeliveryLog,
    NotificationPreference,
)


class AnnouncementSerializer(serializers.ModelSerializer):
    author_name = serializers.CharField(source="author.full_name", read_only=True)
    department_code = serializers.CharField(source="department.code", read_only=True, default="ALL")
    category_display = serializers.CharField(source="get_category_display", read_only=True)
    priority_display = serializers.CharField(source="get_priority_display", read_only=True)

    class Meta:
        model = Announcement
        fields = [
            "id",
            "title",
            "content",
            "category",
            "category_display",
            "priority",
            "priority_display",
            "author",
            "author_name",
            "department",
            "department_code",
            "target_role",
            "is_pinned",
            "is_published",
            "expires_at",
            "created_at",
        ]
        read_only_fields = ["id", "author", "created_at"]


class NotificationSerializer(serializers.ModelSerializer):
    type_display = serializers.CharField(source="get_notification_type_display", read_only=True)
    event_type_display = serializers.CharField(source="get_event_type_display", read_only=True)

    class Meta:
        model = Notification
        fields = [
            "id",
            "title",
            "message",
            "notification_type",
            "type_display",
            "event_type",
            "event_type_display",
            "event_key",
            "link_url",
            "is_read",
            "read_at",
            "created_at",
        ]
        read_only_fields = fields


class NotificationPreferenceSerializer(serializers.ModelSerializer):
    class Meta:
        model = NotificationPreference
        fields = [
            "in_app_enabled",
            "websocket_enabled",
            "email_enabled",
            "muted_events",
            "updated_at",
        ]
        read_only_fields = ["updated_at"]


class NotificationDeliveryLogSerializer(serializers.ModelSerializer):
    notification_title = serializers.CharField(source="notification.title", read_only=True)
    channel_display = serializers.CharField(source="get_channel_display", read_only=True)
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = NotificationDeliveryLog
        fields = [
            "id",
            "notification",
            "notification_title",
            "channel",
            "channel_display",
            "status",
            "status_display",
            "attempts",
            "max_attempts",
            "last_error",
            "dispatched_at",
            "created_at",
        ]
        read_only_fields = fields
