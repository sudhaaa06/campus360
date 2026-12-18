"""RBAC scoping, secure file delivery, submission, and evaluation services for Assignments & Study Materials."""
import os
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q, QuerySet
from django.http import FileResponse, Http404
from django.urls import reverse
from django.utils import timezone

from apps.accounts.models import AdminAuditLog, User
from apps.accounts.services import record_admin_audit
from apps.assignments.models import Assignment, AssignmentSubmission, StudyMaterial
from apps.notifications.models import Notification
from apps.notifications.services import create_user_notification
from apps.students.models import StudentEnrollment, StudentProfile


def scope_study_materials_queryset(user: User) -> QuerySet[StudyMaterial]:
    """Scope StudyMaterial rows strictly to authorized institutional roles and enrollments."""
    base = StudyMaterial.objects.filter(is_archived=False).select_related(
        "department",
        "semester",
        "section",
        "subject",
        "uploaded_by",
    )
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.HOD:
        return base.filter(department__hod=user)
    if user.role == User.Role.FACULTY:
        return base.filter(
            Q(uploaded_by=user)
            | Q(subject__faculty_assignments__faculty__user=user, subject__faculty_assignments__is_active=True)
        ).distinct()
    if user.role == User.Role.STUDENT:
        enrolled_sections = StudentEnrollment.objects.filter(
            student__user=user,
            status=StudentEnrollment.Status.ENROLLED,
        ).values_list("section_id", flat=True)
        enrolled_courses = StudentEnrollment.objects.filter(
            student__user=user,
            status=StudentEnrollment.Status.ENROLLED,
        ).values_list("section__course_id", flat=True)
        return base.filter(
            is_published=True,
            subject__course_id__in=enrolled_courses,
        ).filter(
            Q(section__isnull=True) | Q(section_id__in=enrolled_sections)
        ).distinct()
    if user.role == User.Role.PARENT:
        enrolled_sections = StudentEnrollment.objects.filter(
            student__parents__user=user,
            status=StudentEnrollment.Status.ENROLLED,
        ).values_list("section_id", flat=True)
        enrolled_courses = StudentEnrollment.objects.filter(
            student__parents__user=user,
            status=StudentEnrollment.Status.ENROLLED,
        ).values_list("section__course_id", flat=True)
        return base.filter(
            is_published=True,
            subject__course_id__in=enrolled_courses,
        ).filter(
            Q(section__isnull=True) | Q(section_id__in=enrolled_sections)
        ).distinct()
    return base.none()


def scope_assignments_queryset_p5(user: User) -> QuerySet[Assignment]:
    """Scope coursework Assignments strictly to authorized roles and section enrollments."""
    base = Assignment.objects.filter(is_archived=False).select_related(
        "department",
        "academic_year",
        "semester",
        "section",
        "subject",
        "faculty",
        "faculty__user",
    )
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.HOD:
        return base.filter(department__hod=user)
    if user.role == User.Role.FACULTY:
        return base.filter(
            Q(faculty__user=user)
            | Q(created_by=user)
            | Q(section__faculty_assignments__faculty__user=user, section__faculty_assignments__is_active=True)
        ).distinct()
    if user.role == User.Role.STUDENT:
        return base.filter(
            is_published=True,
            section__enrollments__student__user=user,
            section__enrollments__status=StudentEnrollment.Status.ENROLLED,
        ).distinct()
    if user.role == User.Role.PARENT:
        return base.filter(
            is_published=True,
            section__enrollments__student__parents__user=user,
            section__enrollments__status=StudentEnrollment.Status.ENROLLED,
        ).distinct()
    return base.none()


def can_manage_assignment(user: User, assignment: Assignment) -> bool:
    if not user.is_authenticated:
        return False
    if user.is_institutional_admin:
        return True
    if user.role == User.Role.HOD:
        return assignment.department.hod_id == user.pk
    if user.role == User.Role.FACULTY:
        if assignment.created_by_id == user.pk or (assignment.faculty and assignment.faculty.user_id == user.pk):
            return True
        return assignment.section.faculty_assignments.filter(
            faculty__user=user,
            subject=assignment.subject,
            is_active=True,
        ).exists()
    return False


def can_access_submission(user: User, submission: AssignmentSubmission) -> bool:
    if not user.is_authenticated:
        return False
    if submission.student.user_id == user.pk:
        return True
    if user.role == User.Role.PARENT and submission.student.parents.filter(user=user).exists():
        return True
    return can_manage_assignment(user, submission.assignment)


def build_private_file_response(file_field, *, download_name: str, content_type: str = "") -> FileResponse:
    """Stream a privately stored file securely with nosniff and attachment headers."""
    if not file_field or not file_field.name or not file_field.storage.exists(file_field.name):
        raise Http404("Requested file is unavailable.")
    handle = file_field.open("rb")
    safe_name = os.path.basename(download_name or file_field.name).replace('"', "")
    response = FileResponse(
        handle,
        as_attachment=True,
        filename=safe_name,
        content_type=content_type or "application/octet-stream",
    )
    response["X-Content-Type-Options"] = "nosniff"
    response["Cache-Control"] = "private, no-store"
    return response


@transaction.atomic
def submit_student_assignment(
    *,
    assignment: Assignment,
    student: StudentProfile,
    uploaded_file,
    file_meta: tuple[str, int, str],
    notes: str = "",
    actor: User,
) -> AssignmentSubmission:
    """Save or update an enrolled student's assignment submission honoring deadline rules."""
    if not assignment.is_published or assignment.is_archived:
        raise PermissionDenied("This assignment is not currently accepting submissions.")

    is_enrolled = StudentEnrollment.objects.filter(
        student=student,
        section=assignment.section,
        status=StudentEnrollment.Status.ENROLLED,
    ).exists()
    if not is_enrolled:
        raise PermissionDenied("You are not actively enrolled in the section for this assignment.")

    now = timezone.now()
    is_late = now > assignment.due_at
    if is_late and not assignment.allow_late_submission:
        raise ValidationError("The submission deadline has passed and late submissions are closed.")

    orig_name, file_size, ctype = file_meta
    new_status = AssignmentSubmission.Status.LATE if is_late else AssignmentSubmission.Status.SUBMITTED

    existing = AssignmentSubmission.objects.filter(assignment=assignment, student=student).first()
    if existing is not None:
        if existing.status == AssignmentSubmission.Status.EVALUATED:
            raise ValidationError("This submission has already been evaluated and cannot be overwritten.")
        # Clean up replaced file from private storage cleanly
        old_name = existing.file.name if existing.file else ""
        storage = existing.file.storage if existing.file else None
        existing.file = uploaded_file
        existing.original_filename = orig_name
        existing.file_size = file_size
        existing.content_type = ctype
        existing.submission_notes = notes.strip()
        existing.is_late = is_late
        existing.status = new_status
        existing.save()
        if old_name and storage and old_name != existing.file.name and storage.exists(old_name):
            storage.delete(old_name)
        return existing

    return AssignmentSubmission.objects.create(
        assignment=assignment,
        student=student,
        file=uploaded_file,
        original_filename=orig_name,
        file_size=file_size,
        content_type=ctype,
        submission_notes=notes.strip(),
        is_late=is_late,
        status=new_status,
    )


@transaction.atomic
def evaluate_assignment_submission(
    *,
    submission: AssignmentSubmission,
    marks_obtained: Decimal,
    eval_status: str,
    feedback: str,
    evaluator: User,
    request=None,
) -> AssignmentSubmission:
    """Validate marks, save evaluation + feedback, and notify student."""
    if not can_manage_assignment(evaluator, submission.assignment):
        raise PermissionDenied("You are not authorized to evaluate this submission.")
    if marks_obtained < 0 or marks_obtained > submission.assignment.max_marks:
        raise ValidationError(f"Marks must be between 0 and {submission.assignment.max_marks}.")

    submission.marks_obtained = marks_obtained
    submission.status = eval_status
    submission.feedback = feedback.strip()
    submission.evaluated_by = evaluator
    submission.evaluated_at = timezone.now()
    submission.save()

    create_user_notification(
        recipient=submission.student.user,
        title=f"Assignment Evaluated: {submission.assignment.title}",
        message=f"Marks: {submission.marks_obtained}/{submission.assignment.max_marks}. Status: {submission.get_status_display()}.",
        notification_type=Notification.NotificationType.ACADEMIC,
        link_url=reverse("assignments:detail", kwargs={"pk": submission.assignment.pk}),
    )
    record_admin_audit(
        request,
        actor=evaluator,
        action=AdminAuditLog.Action.UPDATE,
        target_model="AssignmentSubmission",
        target_id=str(submission.pk),
        summary=f"Evaluated {submission.student.register_number} on {submission.assignment.title}: {marks_obtained}",
    )
    return submission
