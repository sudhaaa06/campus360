"""DRF API views for Campus360 Announcements and Notifications."""
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.notifications.models import (
    Announcement,
    Notification,
    NotificationDeliveryLog,
)
from apps.notifications.serializers import (
    AnnouncementSerializer,
    NotificationDeliveryLogSerializer,
    NotificationPreferenceSerializer,
    NotificationSerializer,
)
from apps.notifications.services import (
    can_create_announcement,
    can_manage_announcement,
    get_or_create_notification_preference,
    publish_announcement_notifications,
    scope_announcements_queryset,
)


class APIAnnouncementListCreateView(generics.ListCreateAPIView):
    """List role-scoped announcements or publish a new one (creator roles only)."""

    permission_classes = [IsAuthenticated]
    serializer_class = AnnouncementSerializer

    def get_queryset(self):
        return scope_announcements_queryset(self.request.user)

    def perform_create(self, serializer):
        if not can_create_announcement(self.request.user):
            raise PermissionDenied("Your role is not permitted to create announcements.")
        announcement = serializer.save(author=self.request.user)
        publish_announcement_notifications(announcement)


class APIAnnouncementDetailView(generics.RetrieveUpdateDestroyAPIView):
    """Retrieve, update, or delete an announcement respecting ownership & admin bounds."""

    permission_classes = [IsAuthenticated]
    serializer_class = AnnouncementSerializer

    def get_object(self):
        announcement = get_object_or_404(Announcement, pk=self.kwargs["pk"])
        if not scope_announcements_queryset(self.request.user).filter(pk=announcement.pk).exists():
            raise PermissionDenied("You do not have permission to view this announcement.")
        if self.request.method in {"PUT", "PATCH", "DELETE"} and not can_manage_announcement(self.request.user, announcement):
            raise PermissionDenied("You do not have permission to modify this announcement.")
        return announcement


class APINotificationListView(generics.ListAPIView):
    """List notifications belonging strictly to the authenticated user."""

    permission_classes = [IsAuthenticated]
    serializer_class = NotificationSerializer

    def get_queryset(self):
        return Notification.objects.filter(recipient=self.request.user)


class APINotificationMarkReadView(APIView):
    """Mark a single notification owned by request.user as read."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        notification = get_object_or_404(Notification, pk=pk)
        if notification.recipient_id != request.user.pk:
            raise PermissionDenied("You cannot mark another user's notification as read.")
        notification.mark_as_read()
        return Response(NotificationSerializer(notification).data, status=status.HTTP_200_OK)


class APINotificationMarkAllReadView(APIView):
    """Mark all unread notifications for request.user as read."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        count = Notification.objects.filter(recipient=request.user, is_read=False).update(
            is_read=True,
            read_at=timezone.now(),
        )
        return Response({"marked_read": count, "unread_count": 0}, status=status.HTTP_200_OK)


class APINotificationPreferenceView(APIView):
    """Retrieve or update authenticated user's notification channel preferences."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        pref = get_or_create_notification_preference(request.user)
        return Response(NotificationPreferenceSerializer(pref).data)

    def put(self, request):
        pref = get_or_create_notification_preference(request.user)
        serializer = NotificationPreferenceSerializer(pref, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response(serializer.data)


class APINotificationDeliveryLogListView(generics.ListAPIView):
    """List delivery attempt logs strictly scoped to the user (or all for institutional admins)."""

    permission_classes = [IsAuthenticated]
    serializer_class = NotificationDeliveryLogSerializer

    def get_queryset(self):
        qs = NotificationDeliveryLog.objects.select_related("notification")
        if self.request.user.is_institutional_admin:
            return qs
        return qs.filter(notification__recipient=self.request.user)
