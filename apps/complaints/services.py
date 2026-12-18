"""Services for Complaint Ticket IDs, Privacy Scoping, State Transitions, Escalation & Feedback."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q, QuerySet
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AdminAuditLog, User
from apps.accounts.services import record_admin_audit
from apps.complaints.models import Complaint, ComplaintActivity
from apps.notifications.models import Notification
from apps.notifications.services import create_user_notification


def scope_complaints_queryset(user: User) -> QuerySet[Complaint]:
    """Protect complaint details strictly from unauthorized users."""
    base = Complaint.objects.select_related("submitted_by", "department", "assigned_to")
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.HOD:
        return base.filter(
            Q(submitted_by=user) | Q(department__hod=user) | Q(assigned_to=user)
        ).distinct()
    if user.role in {User.Role.FACULTY, User.Role.PLACEMENT_OFFICER}:
        return base.filter(Q(submitted_by=user) | Q(assigned_to=user)).distinct()
    # Students & Parents ONLY view complaints they submitted
    return base.filter(submitted_by=user)


def can_view_complaint(user: User, complaint: Complaint) -> bool:
    return scope_complaints_queryset(user).filter(pk=complaint.pk).exists()


def can_manage_complaint_staff(user: User, complaint: Complaint) -> bool:
    if not user.is_authenticated:
        return False
    if user.is_institutional_admin:
        return True
    if user.role == User.Role.HOD and complaint.department_id and complaint.department.hod_id == user.pk:
        return True
    return complaint.assigned_to_id == user.pk


def _generate_next_ticket_id() -> str:
    year = timezone.localdate().year
    prefix = f"CMP-{year}-"
    existing_count = Complaint.objects.filter(ticket_id__startswith=prefix).count()
    seq = existing_count + 1
    while Complaint.objects.filter(ticket_id=f"{prefix}{seq:04d}").exists():
        seq += 1
    return f"{prefix}{seq:04d}"


@transaction.atomic
def create_complaint_ticket(
    *,
    submitted_by: User,
    category: str,
    priority: str,
    title: str,
    description: str,
    location_detail: str = "",
    department=None,
    attachment=None,
    attachment_meta: tuple[str, int, str] | None = None,
    request=None,
) -> Complaint:
    """Register a campus complaint with automatic ticket ID, private image attachment & notifications."""
    orig_name, size, ctype = attachment_meta or ("", 0, "")
    ticket_id = _generate_next_ticket_id()

    complaint = Complaint.objects.create(
        ticket_id=ticket_id,
        submitted_by=submitted_by,
        category=category,
        priority=priority,
        title=title.strip(),
        description=description.strip(),
        location_detail=location_detail.strip(),
        department=department,
        attachment=attachment,
        attachment_name=orig_name,
        attachment_size=size,
        attachment_content_type=ctype,
        status=Complaint.Status.OPEN,
    )
    ComplaintActivity.objects.create(
        complaint=complaint,
        actor=submitted_by,
        action="CREATED",
        from_status="",
        to_status=Complaint.Status.OPEN,
        comment=f"Ticket {ticket_id} registered under {complaint.get_category_display()} ({complaint.get_priority_display()}).",
    )

    detail_url = reverse("complaints:detail", kwargs={"pk": complaint.pk})
    if department and department.hod_id:
        create_user_notification(
            recipient=department.hod,
            title=f"New Complaint {ticket_id}: {complaint.get_category_display()}",
            message=f"{complaint.title} ({complaint.get_priority_display()}) submitted by {submitted_by.full_name}.",
            notification_type=Notification.NotificationType.SYSTEM,
            link_url=detail_url,
        )
    else:
        for admin in User.objects.filter(role__in=[User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN], is_active=True)[:3]:
            create_user_notification(
                recipient=admin,
                title=f"New Campus Ticket {ticket_id}",
                message=f"{complaint.title} ({complaint.get_priority_display()}) requires routing.",
                notification_type=Notification.NotificationType.SYSTEM,
                link_url=detail_url,
            )

    record_admin_audit(
        request,
        actor=submitted_by,
        action=AdminAuditLog.Action.CREATE,
        target_model="Complaint",
        target_id=str(complaint.pk),
        summary=f"Registered complaint {ticket_id}: {complaint.title}",
    )
    return complaint


@transaction.atomic
def assign_complaint(
    *,
    complaint: Complaint,
    department=None,
    assigned_to: User | None = None,
    actor: User,
    comment: str = "",
    request=None,
) -> Complaint:
    """Assign complaint to a department and staff handler (Admin/HOD only)."""
    if not (actor.is_institutional_admin or (actor.role == User.Role.HOD and (not complaint.department_id or complaint.department.hod_id == actor.pk))):
        raise PermissionDenied("Only Institutional Admins or Department HODs can assign complaints.")
    if complaint.status == Complaint.Status.CLOSED:
        raise ValidationError("Closed complaints cannot be reassigned without reopening first.")

    prev_status = complaint.status
    if department is not None:
        complaint.department = department
    if assigned_to is not None:
        complaint.assigned_to = assigned_to
    if complaint.status in {Complaint.Status.OPEN, Complaint.Status.REOPENED} and (assigned_to or department):
        complaint.status = Complaint.Status.ASSIGNED
    complaint.save()

    ComplaintActivity.objects.create(
        complaint=complaint,
        actor=actor,
        action="ASSIGNED",
        from_status=prev_status,
        to_status=complaint.status,
        comment=comment.strip() or f"Assigned to {assigned_to.full_name if assigned_to else getattr(department, 'code', 'Department')}",
    )

    detail_url = reverse("complaints:detail", kwargs={"pk": complaint.pk})
    if assigned_to and assigned_to.pk != actor.pk:
        create_user_notification(
            recipient=assigned_to,
            title=f"Complaint Assigned: {complaint.ticket_id}",
            message=f"You were assigned to handle '{complaint.title}' ({complaint.get_priority_display()}).",
            notification_type=Notification.NotificationType.SYSTEM,
            link_url=detail_url,
        )
    if complaint.submitted_by_id != actor.pk:
        create_user_notification(
            recipient=complaint.submitted_by,
            title=f"Complaint Update: {complaint.ticket_id}",
            message=f"Your ticket has been assigned ({complaint.get_status_display()}).",
            notification_type=Notification.NotificationType.SYSTEM,
            link_url=detail_url,
        )
    return complaint


@transaction.atomic
def transition_complaint_status(
    *,
    complaint: Complaint,
    target_status: str,
    actor: User,
    comment: str = "",
    request=None,
) -> Complaint:
    """Enforce strict complaint lifecycle transitions and authorization rules."""
    prev_status = complaint.status
    if target_status not in dict(Complaint.Status.choices):
        raise ValidationError(f"Unknown complaint status '{target_status}'.")
    if target_status == prev_status:
        raise ValidationError(f"Complaint is already in '{complaint.get_status_display()}' status.")

    allowed_next = Complaint.VALID_TRANSITIONS.get(prev_status, set())
    if target_status not in allowed_next:
        raise ValidationError(
            f"Invalid status transition from '{prev_status}' to '{target_status}'."
        )

    is_submitter = complaint.submitted_by_id == actor.pk
    is_staff = can_manage_complaint_staff(actor, complaint)

    if target_status in {Complaint.Status.ASSIGNED, Complaint.Status.IN_PROGRESS, Complaint.Status.RESOLVED}:
        if not is_staff:
            raise PermissionDenied("Only assigned staff, Department HOD, or Admin can progress or resolve complaints.")
    elif target_status == Complaint.Status.CLOSED:
        if not (is_submitter or is_staff):
            raise PermissionDenied("Only the submitter or authorized staff can close a resolved complaint.")
    elif target_status == Complaint.Status.REOPENED:
        if not (is_submitter or actor.is_institutional_admin):
            raise PermissionDenied("Only the complaint submitter or Institutional Admin can reopen a ticket.")

    now = timezone.now()
    complaint.status = target_status
    clean_comment = comment.strip()
    if target_status == Complaint.Status.RESOLVED:
        complaint.resolved_at = now
        if clean_comment:
            complaint.resolution_summary = clean_comment
    elif target_status == Complaint.Status.CLOSED:
        complaint.closed_at = now
    complaint.save()

    ComplaintActivity.objects.create(
        complaint=complaint,
        actor=actor,
        action="REOPENED" if target_status == Complaint.Status.REOPENED else "STATUS_CHANGED",
        from_status=prev_status,
        to_status=target_status,
        comment=clean_comment or f"Status updated from {prev_status} to {target_status}.",
    )

    detail_url = reverse("complaints:detail", kwargs={"pk": complaint.pk})
    if complaint.submitted_by_id != actor.pk:
        create_user_notification(
            recipient=complaint.submitted_by,
            title=f"Complaint {complaint.ticket_id}: {complaint.get_status_display()}",
            message=clean_comment or f"Ticket status updated to {complaint.get_status_display()}.",
            notification_type=Notification.NotificationType.SYSTEM,
            event_type=Notification.EventType.COMPLAINT_UPDATE,
            link_url=detail_url,
        )
    record_admin_audit(
        request,
        actor=actor,
        action=AdminAuditLog.Action.UPDATE,
        target_model="Complaint",
        target_id=str(complaint.pk),
        summary=f"{complaint.ticket_id}: {prev_status} -> {target_status}",
    )
    return complaint


@transaction.atomic
def escalate_complaint(*, complaint: Complaint, actor: User, reason: str = "") -> Complaint:
    """Escalate an unresolved complaint up the SLA chain and notify College Admin."""
    if not can_view_complaint(actor, complaint):
        raise PermissionDenied("You are not authorized to escalate this complaint.")
    if complaint.status == Complaint.Status.CLOSED:
        raise ValidationError("Cannot escalate a closed complaint.")

    complaint.escalation_level = min(3, complaint.escalation_level + 1)
    complaint.escalated_at = timezone.now()
    complaint.escalation_reason = (reason or "Escalated for priority administrative attention.").strip()[:255]
    if complaint.priority != Complaint.Priority.URGENT:
        complaint.priority = Complaint.Priority.HIGH if complaint.escalation_level == 1 else Complaint.Priority.URGENT
    complaint.save()

    ComplaintActivity.objects.create(
        complaint=complaint,
        actor=actor,
        action="ESCALATED",
        from_status=complaint.status,
        to_status=complaint.status,
        comment=f"Escalated to Level {complaint.escalation_level}: {complaint.escalation_reason}",
    )
    detail_url = reverse("complaints:detail", kwargs={"pk": complaint.pk})
    for admin in User.objects.filter(role__in=[User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN], is_active=True)[:3]:
        create_user_notification(
            recipient=admin,
            title=f"[Escalated L{complaint.escalation_level}] {complaint.ticket_id}",
            message=f"{complaint.title} — {complaint.escalation_reason}",
            notification_type=Notification.NotificationType.SYSTEM,
            link_url=detail_url,
        )
    return complaint
