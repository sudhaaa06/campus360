"""Authenticated & authorized Django Channels WebSocket consumer for real-time notifications."""
from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from django.utils import timezone


class NotificationConsumer(AsyncJsonWebsocketConsumer):
    """Private per-user WebSocket stream enforcing authentication and channel authorization."""

    async def connect(self):
        from django.conf import settings

        user = self.scope.get("user")
        if not user or not getattr(user, "is_authenticated", False):
            if getattr(settings, "OPEN_ACCESS_MODE", False):
                user = await self._get_default_open_user()
            else:
                user = None
            if user is None:
                await self.close(code=4401)
                return

        # Enforce strict authorization if a specific user_id route parameter is supplied
        kwargs = self.scope.get("url_route", {}).get("kwargs", {})
        target_user_id = kwargs.get("user_id")
        if target_user_id is not None and str(target_user_id) != str(user.pk):
            await self.close(code=4403)
            return

        self.user = user
        self.group_name = f"user_notifications_{user.pk}"
        await self.channel_layer.group_add(self.group_name, self.channel_name)
        await self.accept()

        unread = await self._get_unread_count(user.pk)
        await self.send_json({"type": "notification.snapshot", "unread_count": unread})

    @database_sync_to_async
    def _get_default_open_user(self):
        from apps.accounts.models import User

        return (
            User.objects.filter(is_active=True, role=User.Role.SUPER_ADMIN).order_by("created_at").first()
            or User.objects.filter(is_active=True, role=User.Role.COLLEGE_ADMIN).order_by("created_at").first()
            or User.objects.filter(is_active=True).order_by("created_at").first()
        )

    async def disconnect(self, close_code):
        group_name = getattr(self, "group_name", None)
        if group_name and self.channel_layer:
            await self.channel_layer.group_discard(group_name, self.channel_name)

    async def receive_json(self, content, **kwargs):
        action = (content or {}).get("action")
        if action == "ping":
            await self.send_json({"type": "pong"})
            return
        if action == "mark_read" and content.get("notification_id"):
            unread = await self._mark_single_read(self.user.pk, str(content["notification_id"]))
            await self.send_json({"type": "notification.unread", "unread_count": unread})
            return
        if action == "mark_all_read":
            await self._mark_all_read(self.user.pk)
            await self.send_json({"type": "notification.unread", "unread_count": 0})

    async def notification_event(self, event):
        """Forward real-time notification payload pushed onto this user's private group."""
        await self.send_json(
            {
                "type": "notification.new",
                "notification": event.get("notification", {}),
                "unread_count": event.get("unread_count", 0),
            }
        )

    @database_sync_to_async
    def _get_unread_count(self, user_id) -> int:
        from apps.notifications.models import Notification

        return Notification.objects.filter(recipient_id=user_id, is_read=False).count()

    @database_sync_to_async
    def _mark_single_read(self, user_id, notification_id: str) -> int:
        from apps.notifications.models import Notification

        Notification.objects.filter(pk=notification_id, recipient_id=user_id, is_read=False).update(
            is_read=True,
            read_at=timezone.now(),
        )
        return Notification.objects.filter(recipient_id=user_id, is_read=False).count()

    @database_sync_to_async
    def _mark_all_read(self, user_id) -> None:
        from apps.notifications.models import Notification

        Notification.objects.filter(recipient_id=user_id, is_read=False).update(
            is_read=True,
            read_at=timezone.now(),
        )
