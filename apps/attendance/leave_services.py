"""Workflow, overlap checks, RBAC scoping, notifications, and private document services for Leaves."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q, QuerySet
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AdminAuditLog, User
from apps.accounts.services import record_admin_audit
from apps.attendance.leave_models import LeaveApplication, LeaveApprovalHistory
from apps.notifications.models import Notification
from apps.notifications.services import create_user_notification
from apps.students.models import StudentEnrollment, StudentProfile


def scope_leave_applications_queryset(user: User) -> QuerySet[LeaveApplication]:
    """Scope leave applications strictly to Student owner, Parent, Class Advisor, HOD, or Admin."""
    base = LeaveApplication.objects.select_related(
        "student",
        "student__user",
        "section",
        "class_advisor",
        "class_advisor__user",
        "department",
        "advisor_reviewed_by",
        "hod_reviewed_by",
    )
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.HOD:
        return base.filter(department__hod=user)
    if user.role == User.Role.FACULTY:
        return base.filter(
            Q(class_advisor__user=user) | Q(section__class_advisor__user=user)
        ).distinct()
    if user.role == User.Role.STUDENT:
        return base.filter(student__user=user)
    if user.role == User.Role.PARENT:
        return base.filter(student__parents__user=user).distinct()
    return base.none()


def can_access_leave_document(user: User, leave: LeaveApplication) -> bool:
    return scope_leave_applications_queryset(user).filter(pk=leave.pk).exists()


@transaction.atomic
def submit_leave_application(
    *,
    student: StudentProfile,
    leave_type: str,
    start_date,
    end_date,
    reason: str,
    document=None,
    document_meta: tuple[str, int, str] | None = None,
    actor: User,
    request=None,
) -> LeaveApplication:
    """Create a Student leave application, enforcing date validity and zero overlapping active leaves."""
    if end_date < start_date:
        raise ValidationError("End date cannot be earlier than start date.")

    enrollment = (
        StudentEnrollment.objects.filter(
            student=student,
            status=StudentEnrollment.Status.ENROLLED,
        )
        .select_related("section", "section__class_advisor", "section__class_advisor__user", "section__course__department")
        .order_by("-academic_year__start_date", "-semester__number")
        .first()
    )
    if enrollment is None:
        raise ValidationError("You must have an active section enrollment to submit a leave application.")

    overlap_exists = LeaveApplication.objects.filter(
        student=student,
        status__in=LeaveApplication.ACTIVE_NON_OVERLAP_STATUSES,
        start_date__lte=end_date,
        end_date__gte=start_date,
    ).exists()
    if overlap_exists:
        raise ValidationError(
            "You already have a pending or approved leave request overlapping these dates."
        )

    orig_name, fsize, ctype = document_meta or ("", 0, "")
    section = enrollment.section
    advisor = section.class_advisor
    dept = section.course.department

    leave = LeaveApplication.objects.create(
        student=student,
        section=section,
        class_advisor=advisor,
        department=dept,
        leave_type=leave_type,
        start_date=start_date,
        end_date=end_date,
        reason=reason.strip(),
        document=document,
        document_name=orig_name,
        document_size=fsize,
        document_content_type=ctype,
        status=LeaveApplication.Status.PENDING_ADVISOR,
    )

    LeaveApprovalHistory.objects.create(
        leave_application=leave,
        actor=actor,
        action="SUBMITTED",
        from_status="",
        to_status=LeaveApplication.Status.PENDING_ADVISOR,
        remarks=f"Submitted {leave.get_leave_type_display()} ({start_date} to {end_date})",
    )

    detail_url = reverse("attendance:leave_detail", kwargs={"pk": leave.pk})
    if advisor is not None:
        create_user_notification(
            recipient=advisor.user,
            title=f"Leave Approval Needed: {student.register_number}",
            message=f"{student.user.full_name} requested {leave.get_leave_type_display()} ({start_date} – {end_date}).",
            notification_type=Notification.NotificationType.ACADEMIC,
            link_url=detail_url,
        )
    return leave


@transaction.atomic
def review_leave_application(
    *,
    leave: LeaveApplication,
    action: str,
    reviewer: User,
    remarks: str = "",
    request=None,
) -> LeaveApplication:
    """Enforce Student -> Class Advisor -> HOD workflow with strict actor & transition guards."""
    prev_status = leave.status
    now = timezone.now()
    clean_remarks = (remarks or "").strip()
    detail_url = reverse("attendance:leave_detail", kwargs={"pk": leave.pk})

    if action == "cancel":
        if leave.student.user_id != reviewer.pk and not reviewer.is_institutional_admin:
            raise PermissionDenied("Only the applying student or an administrator can cancel this request.")
        if prev_status not in {LeaveApplication.Status.PENDING_ADVISOR, LeaveApplication.Status.PENDING_HOD}:
            raise ValidationError("Only pending leave applications can be cancelled.")
        leave.status = LeaveApplication.Status.CANCELLED
        leave.cancelled_at = now
        leave.save(update_fields=["status", "cancelled_at", "updated_at"])
        hist_action = "CANCELLED"

    elif action in {"approve", "reject"}:
        if prev_status == LeaveApplication.Status.PENDING_ADVISOR:
            is_assigned_advisor = bool(
                (leave.class_advisor and leave.class_advisor.user_id == reviewer.pk)
                or (leave.section.class_advisor and leave.section.class_advisor.user_id == reviewer.pk)
            )
            if not (is_assigned_advisor or reviewer.is_institutional_admin):
                raise PermissionDenied("Only the section Class Advisor can review this stage.")

            leave.advisor_reviewed_by = reviewer
            leave.advisor_remarks = clean_remarks
            leave.advisor_reviewed_at = now
            if action == "approve":
                leave.status = LeaveApplication.Status.PENDING_HOD
                hist_action = "ADVISOR_APPROVED"
            else:
                leave.status = LeaveApplication.Status.REJECTED
                hist_action = "ADVISOR_REJECTED"
            leave.save(
                update_fields=[
                    "status",
                    "advisor_reviewed_by",
                    "advisor_remarks",
                    "advisor_reviewed_at",
                    "updated_at",
                ]
            )

            # Notify HOD when forwarded, or Student if rejected at advisor stage
            if leave.status == LeaveApplication.Status.PENDING_HOD:
                if leave.department.hod_id:
                    create_user_notification(
                        recipient=leave.department.hod,
                        title=f"HOD Leave Verification: {leave.student.register_number}",
                        message=f"Advisor approved {leave.student.user.full_name}'s leave ({leave.start_date} – {leave.end_date}). Awaiting HOD decision.",
                        notification_type=Notification.NotificationType.ACADEMIC,
                        link_url=detail_url,
                    )
                create_user_notification(
                    recipient=leave.student.user,
                    title="Leave Forwarded to HOD",
                    message=f"Your Class Advisor forwarded your leave ({leave.start_date} – {leave.end_date}) to HOD.",
                    notification_type=Notification.NotificationType.ACADEMIC,
                    link_url=detail_url,
                )
            else:
                create_user_notification(
                    recipient=leave.student.user,
                    title="Leave Application Rejected by Advisor",
                    message=f"Remarks: {clean_remarks or 'No remarks provided.'}",
                    notification_type=Notification.NotificationType.ACADEMIC,
                    event_type=Notification.EventType.LEAVE_STATUS,
                    link_url=detail_url,
                )

        elif prev_status == LeaveApplication.Status.PENDING_HOD:
            is_dept_hod = reviewer.role == User.Role.HOD and leave.department.hod_id == reviewer.pk
            if not (is_dept_hod or reviewer.is_institutional_admin):
                raise PermissionDenied("Only the department HOD can perform final approval at this stage.")

            leave.hod_reviewed_by = reviewer
            leave.hod_remarks = clean_remarks
            leave.hod_reviewed_at = now
            if action == "approve":
                leave.status = LeaveApplication.Status.APPROVED
                hist_action = "HOD_APPROVED"
            else:
                leave.status = LeaveApplication.Status.REJECTED
                hist_action = "HOD_REJECTED"
            leave.save(
                update_fields=[
                    "status",
                    "hod_reviewed_by",
                    "hod_remarks",
                    "hod_reviewed_at",
                    "updated_at",
                ]
            )

            decision_word = "Approved" if leave.status == LeaveApplication.Status.APPROVED else "Rejected"
            create_user_notification(
                recipient=leave.student.user,
                title=f"Leave {decision_word} by HOD",
                message=f"Your {leave.get_leave_type_display()} ({leave.start_date} – {leave.end_date}) was {decision_word.lower()}. {clean_remarks}".strip(),
                notification_type=Notification.NotificationType.ACADEMIC,
                event_type=Notification.EventType.LEAVE_STATUS,
                link_url=detail_url,
            )
            for parent in leave.student.parents.select_related("user"):
                create_user_notification(
                    recipient=parent.user,
                    title=f"[Ward Leave {decision_word}] {leave.student.register_number}",
                    message=f"{leave.student.user.full_name}'s leave ({leave.start_date} – {leave.end_date}) was {decision_word.lower()}.",
                    notification_type=Notification.NotificationType.ACADEMIC,
                    event_type=Notification.EventType.LEAVE_STATUS,
                    link_url=detail_url,
                )
        else:
            raise ValidationError(f"Cannot {action} a leave request in '{leave.get_status_display()}' state.")
    else:
        raise ValidationError("Invalid leave workflow action.")

    LeaveApprovalHistory.objects.create(
        leave_application=leave,
        actor=reviewer,
        action=hist_action,
        from_status=prev_status,
        to_status=leave.status,
        remarks=clean_remarks,
    )
    record_admin_audit(
        request,
        actor=reviewer,
        action=AdminAuditLog.Action.UPDATE,
        target_model="LeaveApplication",
        target_id=str(leave.pk),
        summary=f"Leave {leave.student.register_number}: {prev_status} -> {leave.status}",
    )
    return leave
