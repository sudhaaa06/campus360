"""RBAC scoping, deduplication, real-time WebSocket push, and multi-channel notification services."""
import logging

from asgiref.sync import async_to_sync
try:
    from channels.layers import get_channel_layer
except ImportError:
    def get_channel_layer():
        return None
from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet
from django.urls import reverse
from django.utils import timezone

from apps.academics.models import Department
from apps.accounts.models import User
from apps.accounts.scoping import get_faculty_profile, get_hod_department
from apps.notifications.models import (
    Announcement,
    Notification,
    NotificationDeliveryLog,
    NotificationPreference,
)

logger = logging.getLogger(__name__)

ANNOUNCEMENT_CREATOR_ROLES = {
    User.Role.SUPER_ADMIN,
    User.Role.COLLEGE_ADMIN,
    User.Role.HOD,
    User.Role.FACULTY,
    User.Role.PLACEMENT_OFFICER,
}


def can_create_announcement(user: User) -> bool:
    """Return True if the user's role permits authoring announcements."""
    return bool(user.is_authenticated and (user.is_superuser or user.role in ANNOUNCEMENT_CREATOR_ROLES))


def can_manage_announcement(user: User, announcement: Announcement) -> bool:
    """Return True if user can edit, toggle, or delete the given announcement."""
    if not user.is_authenticated:
        return False
    if user.is_institutional_admin:
        return True
    return announcement.author_id == user.pk


def get_allowed_announcement_departments(user: User) -> QuerySet[Department]:
    """Return departments the author is permitted to target."""
    if not user.is_authenticated:
        return Department.objects.none()
    if user.is_institutional_admin or user.role == User.Role.PLACEMENT_OFFICER:
        return Department.objects.filter(is_active=True)
    if user.role == User.Role.HOD:
        dept = get_hod_department(user)
        return Department.objects.filter(pk=dept.pk) if dept else Department.objects.none()
    if user.role == User.Role.FACULTY:
        prof = get_faculty_profile(user)
        return Department.objects.filter(pk=prof.department_id) if prof else Department.objects.none()
    return Department.objects.none()


def scope_announcements_queryset(user: User) -> QuerySet[Announcement]:
    """Return announcements visible to the authenticated user."""
    base = Announcement.objects.select_related("author", "department")
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base

    now = timezone.now()
    active_filter = Q(is_published=True) & (Q(expires_at__isnull=True) | Q(expires_at__gt=now))
    role_filter = Q(target_role="") | Q(target_role=user.role)

    if user.role == User.Role.HOD:
        dept_filter = Q(department__isnull=True) | Q(department__hod=user)
    elif user.role == User.Role.FACULTY:
        dept_filter = Q(department__isnull=True) | Q(department__faculty_members__user=user)
    elif user.role == User.Role.STUDENT:
        dept_filter = Q(department__isnull=True) | Q(department__students__user=user)
    elif user.role == User.Role.PARENT:
        dept_filter = Q(department__isnull=True) | Q(department__students__parents__user=user)
    elif user.role == User.Role.PLACEMENT_OFFICER:
        dept_filter = Q(department__isnull=True) | Q(category=Announcement.Category.PLACEMENT)
    else:
        dept_filter = Q(department__isnull=True)

    return base.filter((active_filter & role_filter & dept_filter) | Q(author=user)).distinct()


def resolve_announcement_recipients(announcement: Announcement) -> QuerySet[User]:
    """Compute target active User recipients matching department and role filters."""
    users = User.objects.filter(is_active=True)
    if announcement.target_role:
        users = users.filter(role=announcement.target_role)
    if announcement.department_id:
        dept = announcement.department
        users = users.filter(
            Q(headed_department=dept)
            | Q(faculty_profile__department=dept)
            | Q(student_profile__department=dept)
            | Q(parent_profile__linked_students__department=dept)
            | Q(role__in=[User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN])
        ).distinct()
    return users


def get_or_create_notification_preference(user: User) -> NotificationPreference:
    """Return existing NotificationPreference or create defaults safely."""
    pref, _ = NotificationPreference.objects.get_or_create(user=user)
    return pref


def emit_websocket_notification(notification: Notification, *, pref: NotificationPreference | None = None) -> None:
    """Broadcast a real-time notification payload to recipient's private Django Channels group."""
    pref = pref or get_or_create_notification_preference(notification.recipient)
    if not pref.websocket_enabled or not pref.allows_event(notification.event_type):
        NotificationDeliveryLog.objects.create(
            notification=notification,
            channel=NotificationDeliveryLog.Channel.WEBSOCKET,
            status=NotificationDeliveryLog.Status.SKIPPED,
            attempts=0,
        )
        return

    channel_layer = get_channel_layer()
    if channel_layer is None:
        NotificationDeliveryLog.objects.create(
            notification=notification,
            channel=NotificationDeliveryLog.Channel.WEBSOCKET,
            status=NotificationDeliveryLog.Status.SKIPPED,
            last_error="No ASGI channel layer configured.",
        )
        return

    unread_count = Notification.objects.filter(recipient=notification.recipient, is_read=False).count()
    payload = {
        "type": "notification_event",
        "unread_count": unread_count,
        "notification": {
            "id": str(notification.pk),
            "title": notification.title,
            "message": notification.message,
            "notification_type": notification.notification_type,
            "event_type": notification.event_type,
            "link_url": notification.link_url or reverse("notifications:index"),
            "created_at": timezone.localtime(notification.created_at).strftime("%d %b %Y %H:%M"),
        },
    }
    try:
        async_to_sync(channel_layer.group_send)(f"user_notifications_{notification.recipient_id}", payload)
        NotificationDeliveryLog.objects.create(
            notification=notification,
            channel=NotificationDeliveryLog.Channel.WEBSOCKET,
            status=NotificationDeliveryLog.Status.SENT,
            attempts=1,
            dispatched_at=timezone.now(),
        )
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"[:250]
        logger.warning("WebSocket push failed for user %s: %s", notification.recipient_id, err)
        NotificationDeliveryLog.objects.create(
            notification=notification,
            channel=NotificationDeliveryLog.Channel.WEBSOCKET,
            status=NotificationDeliveryLog.Status.FAILED,
            attempts=1,
            last_error=err,
        )


def _schedule_email_delivery(notification_id: str) -> None:
    """Queue Celery email delivery task cleanly, gracefully handling offline Redis brokers."""
    from apps.notifications.tasks import deliver_notification_email_task

    try:
        deliver_notification_email_task.delay(notification_id)
    except Exception as exc:
        logger.warning("Celery broker unavailable; executing synchronous email fallback (%s)", type(exc).__name__)
        try:
            deliver_notification_email_task.apply(args=[notification_id])
        except Exception as inner_exc:
            logger.warning("Synchronous email fallback failed: %s", type(inner_exc).__name__)


@transaction.atomic
def publish_announcement_notifications(announcement: Announcement) -> int:
    """Create deduplicated notifications + live WebSocket pushes when an announcement is published."""
    if not announcement.is_published:
        return 0
    recipients = list(resolve_announcement_recipients(announcement).exclude(pk=announcement.author_id))
    existing_ids = set(
        Notification.objects.filter(announcement=announcement).values_list("recipient_id", flat=True)
    )
    link = reverse("notifications:index")
    created_items: list[Notification] = []

    for recipient in recipients:
        if recipient.pk in existing_ids:
            continue
        ev_key = f"announcement:{announcement.pk}:{recipient.pk}"
        if Notification.objects.filter(recipient=recipient, event_key=ev_key).exists():
            continue
        pref = get_or_create_notification_preference(recipient)
        if not pref.allows_event(Notification.EventType.COLLEGE_ANNOUNCEMENT):
            continue
        notif = Notification.objects.create(
            recipient=recipient,
            announcement=announcement,
            title=announcement.title,
            message=announcement.content[:280],
            notification_type=Notification.NotificationType.ANNOUNCEMENT,
            event_type=Notification.EventType.COLLEGE_ANNOUNCEMENT,
            event_key=ev_key,
            link_url=link,
        )
        NotificationDeliveryLog.objects.create(
            notification=notif,
            channel=NotificationDeliveryLog.Channel.IN_APP,
            status=NotificationDeliveryLog.Status.SENT,
            attempts=1,
            dispatched_at=timezone.now(),
        )
        created_items.append(notif)

    def _fanout_realtime():
        from campus360.firebase_client import sync_announcement_to_firestore, sync_notification_to_firestore

        sync_announcement_to_firestore(announcement)
        for item in created_items:
            emit_websocket_notification(item)
            sync_notification_to_firestore(item)

    if created_items or announcement.is_published:
        transaction.on_commit(_fanout_realtime)
    return len(created_items)


def create_user_notification(
    *,
    recipient: User,
    title: str,
    message: str,
    notification_type: str = Notification.NotificationType.SYSTEM,
    link_url: str = "",
    event_type: str = Notification.EventType.GENERAL_SYSTEM,
    event_key: str | None = None,
    send_email: bool = False,
) -> Notification | None:
    """Create a deduplicated multi-channel notification respecting user preferences & WebSocket push."""
    clean_key = (event_key or "").strip()[:180] or None
    if clean_key:
        existing = Notification.objects.filter(recipient=recipient, event_key=clean_key).first()
        if existing is not None:
            return None

    pref = get_or_create_notification_preference(recipient)
    if not pref.allows_event(event_type):
        return None

    try:
        with transaction.atomic():
            notif = Notification.objects.create(
                recipient=recipient,
                title=title[:200],
                message=message,
                notification_type=notification_type,
                event_type=event_type,
                event_key=clean_key,
                link_url=link_url[:255],
            )
            NotificationDeliveryLog.objects.create(
                notification=notif,
                channel=NotificationDeliveryLog.Channel.IN_APP,
                status=NotificationDeliveryLog.Status.SENT if pref.in_app_enabled else NotificationDeliveryLog.Status.SKIPPED,
                attempts=1 if pref.in_app_enabled else 0,
                dispatched_at=timezone.now() if pref.in_app_enabled else None,
            )
    except IntegrityError:
        return None

    def _dispatch_channels():
        from campus360.firebase_client import sync_notification_to_firestore

        emit_websocket_notification(notif, pref=pref)
        sync_notification_to_firestore(notif)
        if send_email:
            _schedule_email_delivery(str(notif.pk))

    transaction.on_commit(_dispatch_channels)
    return notif
