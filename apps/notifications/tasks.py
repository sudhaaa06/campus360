"""Celery background tasks & Celery Beat scheduled reminders for Campus360 Phase 9."""
import logging
from datetime import timedelta
from decimal import Decimal

try:
    from celery import shared_task
except ImportError:
    def shared_task(*d_args, **d_kwargs):
        def _decorator(fn):
            fn.delay = lambda *a, **kw: fn(None, *a, **kw) if "self" in getattr(fn, "__code__", type("", (), {"co_varnames": ()})).co_varnames[:1] else fn(*a, **kw)
            fn.apply = lambda args=(), kwargs=None: fn(None, *args, **(kwargs or {})) if "self" in getattr(fn, "__code__", type("", (), {"co_varnames": ()})).co_varnames[:1] else fn(*args, **(kwargs or {}))
            return fn
        return _decorator
from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=3, default_retry_delay=30)
def deliver_notification_email_task(self, notification_id: str) -> dict:
    """Send notification email asynchronously with retry handling and delivery audit logging."""
    from apps.notifications.models import Notification, NotificationDeliveryLog, NotificationPreference

    notif = Notification.objects.select_related("recipient").filter(pk=notification_id).first()
    if notif is None:
        return {"status": "missing", "notification_id": notification_id}

    pref = NotificationPreference.objects.filter(user=notif.recipient).first()
    if pref is not None and (not pref.email_enabled or not pref.allows_event(notif.event_type)):
        NotificationDeliveryLog.objects.create(
            notification=notif,
            channel=NotificationDeliveryLog.Channel.EMAIL,
            status=NotificationDeliveryLog.Status.SKIPPED,
            attempts=0,
            max_attempts=3,
        )
        return {"status": "skipped_by_preference", "notification_id": str(notif.pk)}

    log_obj, _ = NotificationDeliveryLog.objects.get_or_create(
        notification=notif,
        channel=NotificationDeliveryLog.Channel.EMAIL,
        defaults={"status": NotificationDeliveryLog.Status.PENDING, "max_attempts": 3},
    )
    log_obj.attempts += 1

    try:
        send_mail(
            subject=f"[Campus360] {notif.title}",
            message=f"{notif.message}\n\nOpen Campus360: {notif.link_url or '/notifications/'}",
            from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "Campus360 <noreply@campus360.local>"),
            recipient_list=[notif.recipient.email],
            fail_silently=False,
        )
        log_obj.status = NotificationDeliveryLog.Status.SENT
        log_obj.last_error = ""
        log_obj.dispatched_at = timezone.now()
        log_obj.save(update_fields=["status", "attempts", "last_error", "dispatched_at", "updated_at"])
        return {"status": "sent", "notification_id": str(notif.pk), "attempts": log_obj.attempts}
    except Exception as exc:
        err_msg = f"{type(exc).__name__}: {exc}"[:250]
        retries_used = int(getattr(self.request, "retries", 0) or 0)
        if retries_used < self.max_retries:
            log_obj.status = NotificationDeliveryLog.Status.RETRYING
            log_obj.last_error = err_msg
            log_obj.save(update_fields=["status", "attempts", "last_error", "updated_at"])
            logger.warning("Retrying email delivery for notification %s (%s)", notif.pk, err_msg)
            raise self.retry(exc=exc, countdown=min(300, 15 * (2 ** retries_used)))
        log_obj.status = NotificationDeliveryLog.Status.FAILED
        log_obj.last_error = err_msg
        log_obj.save(update_fields=["status", "attempts", "last_error", "updated_at"])
        logger.error("Email delivery permanently failed for notification %s: %s", notif.pk, err_msg)
        return {"status": "failed", "notification_id": str(notif.pk), "error": err_msg}


@shared_task
def send_scheduled_fee_due_reminders_task() -> dict:
    """Celery Beat periodic job notifying students & parents about upcoming/overdue fee balances."""
    from apps.fees.models import StudentFeeAccount
    from apps.fees.services import compute_account_financials
    from apps.notifications.models import Notification
    from apps.notifications.services import create_user_notification

    today = timezone.localdate()
    cutoff = today + timedelta(days=3)
    accounts = list(
        StudentFeeAccount.objects.filter(
            status__in=[
                StudentFeeAccount.Status.UNPAID,
                StudentFeeAccount.Status.PARTIAL,
                StudentFeeAccount.Status.OVERDUE,
            ],
            due_date__lte=cutoff,
        )
        .select_related("student", "student__user", "fee_structure__semester")
        .prefetch_related("transactions", "student__parents__user")
    )

    sent_count = 0
    for acc in accounts:
        fin = compute_account_financials(acc)
        if fin["outstanding"] <= Decimal("0.00"):
            continue
        sem_lbl = f"Sem {acc.fee_structure.semester.number}"
        prefix = "Overdue Fee Balance" if fin["is_overdue"] else "Upcoming Fee Due Date"
        msg = (
            f"{prefix} for {acc.student.register_number} ({sem_lbl}): "
            f"INR {fin['outstanding']} due on {acc.due_date:%d %b %Y}."
        )
        ev_key = f"fee_due:{acc.pk}:{today.isoformat()}"

        if create_user_notification(
            recipient=acc.student.user,
            title=f"{prefix}: {sem_lbl}",
            message=msg,
            notification_type=Notification.NotificationType.SYSTEM,
            event_type=Notification.EventType.FEE_DUE,
            event_key=ev_key,
            link_url=reverse("fees:accounts"),
        ):
            sent_count += 1

        for parent in acc.student.parents.all():
            if create_user_notification(
                recipient=parent.user,
                title=f"Ward {prefix}: {acc.student.user.full_name}",
                message=msg,
                notification_type=Notification.NotificationType.SYSTEM,
                event_type=Notification.EventType.FEE_DUE,
                event_key=f"{ev_key}:parent",
                link_url=reverse("fees:accounts"),
            ):
                sent_count += 1

    return {"accounts_scanned": len(accounts), "notifications_sent": sent_count}


@shared_task
def send_scheduled_assignment_deadline_reminders_task() -> dict:
    """Celery Beat periodic job reminding students of published assignments due within 24 hours."""
    from apps.assignments.models import Assignment, AssignmentSubmission
    from apps.notifications.models import Notification
    from apps.notifications.services import create_user_notification
    from apps.students.models import StudentEnrollment

    now = timezone.now()
    horizon = now + timedelta(hours=24)
    due_soon = list(
        Assignment.objects.filter(
            is_published=True,
            is_archived=False,
            due_at__gte=now,
            due_at__lte=horizon,
        ).select_related("section", "subject")
    )
    sent_count = 0
    for assignment in due_soon:
        enrollments = (
            StudentEnrollment.objects.filter(
                section=assignment.section,
                status=StudentEnrollment.Status.ENROLLED,
                student__is_archived=False,
            )
            .select_related("student", "student__user")
        )
        submitted_ids = set(
            AssignmentSubmission.objects.filter(assignment=assignment).values_list("student_id", flat=True)
        )
        for enr in enrollments:
            if enr.student_id in submitted_ids:
                continue
            ev_key = f"assign_deadline:{assignment.pk}:{enr.student_id}"
            due_str = timezone.localtime(assignment.due_at).strftime("%d %b %Y, %I:%M %p")
            if create_user_notification(
                recipient=enr.student.user,
                title=f"Assignment Due Soon: {assignment.subject.code}",
                message=f"'{assignment.title}' for {assignment.subject.name} is due at {due_str}.",
                notification_type=Notification.NotificationType.ACADEMIC,
                event_type=Notification.EventType.ASSIGNMENT_DEADLINE,
                event_key=ev_key,
                link_url=reverse("assignments:detail", kwargs={"pk": assignment.pk}),
            ):
                sent_count += 1
    return {"assignments_scanned": len(due_soon), "notifications_sent": sent_count}


@shared_task
def send_scheduled_attendance_shortage_reminders_task() -> dict:
    """Celery Beat daily attendance threshold check dispatching deduplicated monthly shortage reminders."""
    from apps.attendance.calculator import compute_student_attendance_summary
    from apps.notifications.models import Notification
    from apps.notifications.services import create_user_notification
    from apps.students.models import StudentProfile

    month_key = timezone.localdate().strftime("%Y-%m")
    students = list(
        StudentProfile.objects.filter(
            is_archived=False,
            academic_status=StudentProfile.AcademicStatus.ACTIVE,
        )
        .select_related("user", "department")
        .prefetch_related("parents__user")
    )
    sent_count = 0
    for stu in students:
        summary = compute_student_attendance_summary(stu)
        ov = summary["overall"]
        if ov["total"] == 0 or ov["is_eligible"]:
            continue
        ev_key = f"sched_att_shortage:{stu.pk}:{month_key}"
        msg = (
            f"Overall attendance for {stu.register_number} is {ov['percentage']}% "
            f"({ov['attended']}/{ov['total']}), below {ov['threshold']}%. "
            f"Attend {ov['required_consecutive']} consecutive classes to regain eligibility."
        )
        if create_user_notification(
            recipient=stu.user,
            title=f"Attendance Shortage Reminder ({ov['percentage']}%)",
            message=msg,
            notification_type=Notification.NotificationType.ACADEMIC,
            event_type=Notification.EventType.ATTENDANCE_SHORTAGE,
            event_key=ev_key,
            link_url=reverse("attendance:student_dashboard"),
        ):
            sent_count += 1
        for parent in stu.parents.all():
            if create_user_notification(
                recipient=parent.user,
                title=f"Ward Attendance Alert: {stu.user.full_name} ({ov['percentage']}%)",
                message=msg,
                notification_type=Notification.NotificationType.ACADEMIC,
                event_type=Notification.EventType.ATTENDANCE_SHORTAGE,
                event_key=f"{ev_key}:parent",
                link_url=reverse("attendance:student_dashboard"),
            ):
                sent_count += 1
    return {"students_scanned": len(students), "notifications_sent": sent_count}
