"""Transactional services, Smart Alerts, RBAC scoping, and CSV/PDF reports for Attendance."""
import csv

from django.db import IntegrityError, transaction
from django.db.models import Q, QuerySet
from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone
from fpdf import FPDF

from apps.accounts.models import AdminAuditLog, User
from apps.accounts.scoping import get_faculty_assigned_section_ids
from apps.accounts.services import record_admin_audit
from apps.attendance.calculator import (
    calculate_attendance_metrics,
    compute_consecutive_absences,
    count_attendance_buckets,
    get_attendance_settings,
)
from apps.attendance.models import (
    AttendanceAlertLog,
    AttendanceCorrectionAudit,
    AttendanceCorrectionRequest,
    AttendanceRecord,
    AttendanceSession,
)
from apps.notifications.models import Notification
from apps.notifications.services import create_user_notification
from apps.students.models import StudentEnrollment, StudentProfile


def scope_attendance_sessions_queryset(user: User) -> QuerySet[AttendanceSession]:
    """Scope AttendanceSession objects strictly by role."""
    base = AttendanceSession.objects.select_related(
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
        section_ids = get_faculty_assigned_section_ids(user)
        return base.filter(Q(faculty__user=user) | Q(section_id__in=section_ids)).distinct()
    if user.role == User.Role.STUDENT:
        return base.filter(records__student__user=user).distinct()
    if user.role == User.Role.PARENT:
        return base.filter(records__student__parents__user=user).distinct()
    return base.none()


def scope_attendance_records_queryset(user: User) -> QuerySet[AttendanceRecord]:
    """Scope AttendanceRecord objects strictly by role."""
    base = AttendanceRecord.objects.select_related(
        "session",
        "session__department",
        "session__section",
        "session__subject",
        "session__faculty__user",
        "student",
        "student__user",
    )
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.HOD:
        return base.filter(session__department__hod=user)
    if user.role == User.Role.FACULTY:
        section_ids = get_faculty_assigned_section_ids(user)
        return base.filter(Q(session__faculty__user=user) | Q(session__section_id__in=section_ids)).distinct()
    if user.role == User.Role.STUDENT:
        return base.filter(student__user=user)
    if user.role == User.Role.PARENT:
        return base.filter(student__parents__user=user).distinct()
    return base.none()


def scope_correction_requests_queryset(user: User) -> QuerySet[AttendanceCorrectionRequest]:
    """Scope AttendanceCorrectionRequest records by role."""
    base = AttendanceCorrectionRequest.objects.select_related(
        "record",
        "record__student",
        "record__student__user",
        "record__session",
        "record__session__subject",
        "record__session__section",
        "requested_by",
        "reviewed_by",
    )
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.HOD:
        return base.filter(record__session__department__hod=user)
    if user.role == User.Role.FACULTY:
        return base.filter(Q(requested_by=user) | Q(record__session__faculty__user=user)).distinct()
    if user.role == User.Role.STUDENT:
        return base.filter(record__student__user=user)
    return base.none()


def can_edit_attendance_session(user: User, session: AttendanceSession) -> bool:
    """Return True if user is authorized to mark or edit the given session."""
    if not user.is_authenticated:
        return False
    if user.is_institutional_admin:
        return True
    if user.role == User.Role.HOD:
        return session.department.hod_id == user.pk
    if user.role == User.Role.FACULTY:
        return session.faculty.user_id == user.pk
    return False


def _emit_dedup_alert(
    *,
    student: StudentProfile,
    subject,
    scope_key: str,
    alert_type: str,
    state_fingerprint: str,
    title: str,
    message: str,
) -> AttendanceAlertLog | None:
    """Create an alert and notify student + linked parents if not already emitted for this state."""
    log, created = AttendanceAlertLog.objects.get_or_create(
        student=student,
        scope_key=scope_key,
        alert_type=alert_type,
        state_fingerprint=state_fingerprint,
        defaults={"subject": subject},
    )
    if not created:
        return None

    link = reverse("attendance:student_dashboard")
    notif = create_user_notification(
        recipient=student.user,
        title=title,
        message=message,
        notification_type=Notification.NotificationType.ACADEMIC,
        event_type=Notification.EventType.ATTENDANCE_SHORTAGE,
        event_key=f"att_alert:{log.pk}:{student.user_id}",
        link_url=link,
    )
    log.notification = notif
    log.save(update_fields=["notification"])

    for parent in student.parents.select_related("user").all():
        create_user_notification(
            recipient=parent.user,
            title=f"[Ward Alert] {title}",
            message=f"{student.user.full_name} ({student.register_number}): {message}",
            notification_type=Notification.NotificationType.ACADEMIC,
            event_type=Notification.EventType.ATTENDANCE_SHORTAGE,
            event_key=f"att_alert:{log.pk}:{parent.user_id}",
            link_url=link,
        )
    return log


def evaluate_student_smart_alerts(student: StudentProfile, *, subject=None) -> list[AttendanceAlertLog]:
    """Evaluate shortage, approaching shortage, restoration, and consecutive absence alerts."""
    cfg = get_attendance_settings(student.department)
    emitted: list[AttendanceAlertLog] = []

    scopes: list[tuple[object | None, str, str]] = [(None, "OVERALL", "Overall Attendance")]
    if subject is not None:
        scopes.append((subject, str(subject.pk), f"{subject.code} ({subject.name})"))

    for subj_obj, scope_key, scope_label in scopes:
        qs = AttendanceRecord.objects.filter(student=student).select_related("session")
        if subj_obj is not None:
            qs = qs.filter(session__subject=subj_obj)
        records = list(qs.order_by("session__date", "session__period_number"))
        if not records:
            continue

        buckets = count_attendance_buckets(records, cfg.on_duty_treatment)
        metrics = calculate_attendance_metrics(
            attended=buckets["attended"],
            total=buckets["total_counted"],
            threshold=cfg.minimum_percentage,
            warning_buffer=cfg.warning_buffer_percentage,
        )
        if not metrics["has_classes"]:
            continue

        restored_count = AttendanceAlertLog.objects.filter(
            student=student,
            scope_key=scope_key,
            alert_type=AttendanceAlertLog.AlertType.ELIGIBILITY_RESTORED,
        ).count()
        episode_fp = f"ep{restored_count}"

        last_elig_alert = (
            AttendanceAlertLog.objects.filter(
                student=student,
                scope_key=scope_key,
                alert_type__in=[
                    AttendanceAlertLog.AlertType.BELOW_MINIMUM,
                    AttendanceAlertLog.AlertType.ELIGIBILITY_RESTORED,
                ],
            )
            .order_by("-created_at")
            .first()
        )

        if metrics["status"] == "SHORTAGE":
            alert = _emit_dedup_alert(
                student=student,
                subject=subj_obj,
                scope_key=scope_key,
                alert_type=AttendanceAlertLog.AlertType.BELOW_MINIMUM,
                state_fingerprint=episode_fp,
                title=f"Attendance Shortage: {scope_label}",
                message=(
                    f"Your {scope_label.lower()} is {metrics['percentage']}% "
                    f"({metrics['attended']}/{metrics['total']}), below the {cfg.minimum_percentage}% minimum. "
                    f"Attend {metrics['required_consecutive']} consecutive classes to restore eligibility."
                ),
            )
            if alert:
                emitted.append(alert)
        elif metrics["status"] == "APPROACHING":
            alert = _emit_dedup_alert(
                student=student,
                subject=subj_obj,
                scope_key=scope_key,
                alert_type=AttendanceAlertLog.AlertType.APPROACHING_SHORTAGE,
                state_fingerprint=episode_fp,
                title=f"Approaching Attendance Shortage: {scope_label}",
                message=(
                    f"Your {scope_label.lower()} is {metrics['percentage']}%, "
                    f"close to the {cfg.minimum_percentage}% threshold."
                ),
            )
            if alert:
                emitted.append(alert)

        if (
            metrics["is_eligible"]
            and last_elig_alert is not None
            and last_elig_alert.alert_type == AttendanceAlertLog.AlertType.BELOW_MINIMUM
        ):
            alert = _emit_dedup_alert(
                student=student,
                subject=subj_obj,
                scope_key=scope_key,
                alert_type=AttendanceAlertLog.AlertType.ELIGIBILITY_RESTORED,
                state_fingerprint=episode_fp,
                title=f"Eligibility Restored: {scope_label}",
                message=(
                    f"Your {scope_label.lower()} has recovered to {metrics['percentage']}% "
                    f"({metrics['attended']}/{metrics['total']}), meeting the {cfg.minimum_percentage}% requirement."
                ),
            )
            if alert:
                emitted.append(alert)

    # Consecutive absence check across overall latest sessions
    all_records_desc = list(
        AttendanceRecord.objects.filter(student=student)
        .select_related("session")
        .order_by("-session__date", "-session__period_number")
    )
    streak, latest_absent_session_id = compute_consecutive_absences(all_records_desc)
    if streak >= cfg.consecutive_absence_threshold and latest_absent_session_id:
        alert = _emit_dedup_alert(
            student=student,
            subject=None,
            scope_key="OVERALL",
            alert_type=AttendanceAlertLog.AlertType.CONSECUTIVE_ABSENCE,
            state_fingerprint=f"streak:{streak}:{latest_absent_session_id}",
            title="Consecutive Absence Alert",
            message=f"You have {streak} consecutive recorded absences. Please contact your faculty advisor.",
        )
        if alert:
            emitted.append(alert)

    return emitted


@transaction.atomic
def save_session_attendance(
    *,
    session: AttendanceSession,
    status_by_student_id: dict[str, str],
    remarks_by_student_id: dict[str, str] | None = None,
    actor: User,
    reason: str = "Attendance register saved",
    finalize: bool = True,
    request=None,
) -> tuple[int, list[StudentProfile]]:
    """Save or update attendance records for a session with audit logging and smart alerts."""
    normalized_status = {str(k): v for k, v in status_by_student_id.items()}
    remarks_map = {str(k): v for k, v in (remarks_by_student_id or {}).items()}
    enrolled_students = list(
        StudentProfile.objects.filter(
            enrollments__section=session.section,
            enrollments__status=StudentEnrollment.Status.ENROLLED,
            is_archived=False,
        )
        .select_related("user", "department")
        .distinct()
    )

    existing_records = {
        str(rec.student_id): rec
        for rec in AttendanceRecord.objects.filter(session=session)
    }

    affected_students: list[StudentProfile] = []
    updated_count = 0

    for student in enrolled_students:
        sid = str(student.pk)
        new_status = normalized_status.get(sid)
        if new_status not in dict(AttendanceRecord.Status.choices):
            continue
        remark = (remarks_map.get(sid) or "").strip()
        existing = existing_records.get(sid)

        if existing is None:
            rec = AttendanceRecord.objects.create(
                session=session,
                student=student,
                status=new_status,
                marked_via=AttendanceRecord.MarkedVia.MANUAL,
                remarks=remark,
                marked_by=actor,
            )
            AttendanceCorrectionAudit.objects.create(
                record=rec,
                changed_by=actor,
                old_status="",
                new_status=new_status,
                reason=reason[:255],
            )
            updated_count += 1
            affected_students.append(student)
        elif existing.status != new_status or existing.remarks != remark:
            old_status = existing.status
            existing.status = new_status
            existing.remarks = remark
            existing.marked_by = actor
            existing.save(update_fields=["status", "remarks", "marked_by", "updated_at"])
            AttendanceCorrectionAudit.objects.create(
                record=existing,
                changed_by=actor,
                old_status=old_status,
                new_status=new_status,
                reason=reason[:255],
            )
            updated_count += 1
            affected_students.append(student)

    if finalize:
        session.is_finalized = True
        session.qr_is_active = False
        session.save(update_fields=["is_finalized", "qr_is_active", "updated_at"])

    for student in affected_students:
        evaluate_student_smart_alerts(student, subject=session.subject)

    record_admin_audit(
        request,
        actor=actor,
        action=AdminAuditLog.Action.UPDATE if existing_records else AdminAuditLog.Action.CREATE,
        target_model="AttendanceSession",
        target_id=str(session.pk),
        summary=f"Saved attendance for {session} ({updated_count} entries)",
    )
    return updated_count, affected_students


@transaction.atomic
def process_qr_checkin(student: StudentProfile, session: AttendanceSession, actor_user: User) -> tuple[AttendanceRecord | None, str | None]:
    """Record a student QR check-in after verifying QR state, active section enrollment, and duplicates."""
    if not session.qr_is_active or session.is_finalized:
        return None, "This QR attendance session is closed."
    if session.qr_expires_at and timezone.now() > session.qr_expires_at:
        return None, "This QR attendance code has expired."

    is_enrolled = StudentEnrollment.objects.filter(
        student=student,
        section=session.section,
        status=StudentEnrollment.Status.ENROLLED,
    ).exists()
    if not is_enrolled:
        return None, "You are not actively enrolled in the section for this QR session."

    if AttendanceRecord.objects.filter(session=session, student=student).exists():
        return None, "Attendance has already been submitted for this session."

    try:
        record = AttendanceRecord.objects.create(
            session=session,
            student=student,
            status=AttendanceRecord.Status.PRESENT,
            marked_via=AttendanceRecord.MarkedVia.QR,
            marked_by=actor_user,
        )
    except IntegrityError:
        return None, "Duplicate attendance submission blocked."

    AttendanceCorrectionAudit.objects.create(
        record=record,
        changed_by=actor_user,
        old_status="",
        new_status=AttendanceRecord.Status.PRESENT,
        reason="Student QR self check-in (awaiting faculty confirmation)",
    )
    return record, None


@transaction.atomic
def review_correction_request(
    correction: AttendanceCorrectionRequest,
    *,
    reviewer: User,
    approve: bool,
    review_notes: str = "",
    request=None,
) -> AttendanceCorrectionRequest:
    """Approve or reject an AttendanceCorrectionRequest with immutable audit logging."""
    correction.approval_status = (
        AttendanceCorrectionRequest.ApprovalStatus.APPROVED
        if approve
        else AttendanceCorrectionRequest.ApprovalStatus.REJECTED
    )
    correction.reviewed_by = reviewer
    correction.review_notes = review_notes.strip()
    correction.reviewed_at = timezone.now()
    correction.save()

    record = correction.record
    if approve:
        old_status = record.status
        record.status = correction.requested_status
        record.marked_via = AttendanceRecord.MarkedVia.CORRECTION
        record.marked_by = reviewer
        record.save(update_fields=["status", "marked_via", "marked_by", "updated_at"])

        AttendanceCorrectionAudit.objects.create(
            record=record,
            correction_request=correction,
            changed_by=reviewer,
            old_status=old_status,
            new_status=correction.requested_status,
            reason=f"Approved correction: {correction.reason[:180]}",
        )
        evaluate_student_smart_alerts(record.student, subject=record.session.subject)
    else:
        AttendanceCorrectionAudit.objects.create(
            record=record,
            correction_request=correction,
            changed_by=reviewer,
            old_status=record.status,
            new_status=record.status,
            reason=f"Rejected correction request: {review_notes[:180]}",
        )

    create_user_notification(
        recipient=correction.requested_by,
        title=f"Attendance Correction {'Approved' if approve else 'Rejected'}",
        message=(
            f"{record.student.register_number} ({record.session.subject.code} on {record.session.date}): "
            f"{correction.previous_status} -> {correction.requested_status} was {correction.get_approval_status_display().lower()}."
        ),
        notification_type=Notification.NotificationType.ACADEMIC,
        link_url=reverse("attendance:corrections"),
    )

    record_admin_audit(
        request,
        actor=reviewer,
        action=AdminAuditLog.Action.UPDATE,
        target_model="AttendanceCorrectionRequest",
        target_id=str(correction.pk),
        summary=f"{'Approved' if approve else 'Rejected'} attendance correction for {record.student.register_number}",
    )
    return correction


def _sanitize_csv(val) -> str:
    txt = "" if val is None else str(val)
    return f"'{txt}" if txt and txt[0] in ("=", "+", "-", "@") else txt


def build_attendance_csv_response(records_qs, *, filename: str = "campus360_attendance_report.csv") -> HttpResponse:
    """Export scoped AttendanceRecord queryset to CSV."""
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    writer = csv.writer(response)
    writer.writerow([
        "Date",
        "Period",
        "Department",
        "Section",
        "Subject Code",
        "Subject Name",
        "Register Number",
        "Student Name",
        "Status",
        "Marked Via",
        "Faculty",
        "Remarks",
    ])
    for rec in records_qs:
        writer.writerow([
            _sanitize_csv(rec.session.date),
            _sanitize_csv(rec.session.period_number),
            _sanitize_csv(rec.session.department.code),
            _sanitize_csv(rec.session.section.name),
            _sanitize_csv(rec.session.subject.code),
            _sanitize_csv(rec.session.subject.name),
            _sanitize_csv(rec.student.register_number),
            _sanitize_csv(rec.student.user.full_name),
            _sanitize_csv(rec.get_status_display()),
            _sanitize_csv(rec.get_marked_via_display()),
            _sanitize_csv(rec.session.faculty.user.full_name),
            _sanitize_csv(rec.remarks),
        ])
    return response


def build_attendance_pdf_bytes(records_qs, *, exported_by: User, title: str = "Campus360 Attendance Report") -> bytes:
    """Render scoped attendance report PDF using fpdf2."""
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    pdf.set_fill_color(15, 23, 42)
    pdf.rect(0, 0, 297, 22, style="F")
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 14)
    pdf.set_xy(12, 6)
    pdf.cell(0, 7, title.encode("latin-1", "replace").decode("latin-1"))
    pdf.set_font("Helvetica", "", 9)
    pdf.set_xy(12, 13)
    meta = f"Exported by: {exported_by.full_name} ({exported_by.get_role_display()}) | {timezone.now():%Y-%m-%d %H:%M}"
    pdf.cell(0, 5, meta.encode("latin-1", "replace").decode("latin-1"))

    pdf.set_y(28)
    cols = [24, 14, 22, 26, 26, 48, 30, 32, 50]
    headers = ["Date", "Per.", "Dept", "Section", "Subject", "Student", "Reg No.", "Status", "Faculty"]
    pdf.set_fill_color(79, 70, 229)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 8.5)
    for w, h in zip(cols, headers):
        pdf.cell(w, 8, h, border=1, fill=True)
    pdf.ln()

    pdf.set_text_color(30, 41, 59)
    pdf.set_font("Helvetica", "", 8)
    for rec in records_qs[:500]:
        vals = [
            str(rec.session.date),
            f"P{rec.session.period_number}",
            rec.session.department.code,
            rec.session.section.name,
            rec.session.subject.code,
            rec.student.user.full_name[:26],
            rec.student.register_number,
            rec.get_status_display(),
            rec.session.faculty.user.full_name[:26],
        ]
        for w, v in zip(cols, vals):
            pdf.cell(w, 6.5, str(v).encode("latin-1", "replace").decode("latin-1"), border=1)
        pdf.ln()

    return bytes(pdf.output())


def _buckets_from_status_counts(counts: dict[str, int], on_duty_treatment: str) -> dict:
    """Compute attendance bucket metrics from pre-aggregated status counts without looping ORM rows."""
    from apps.attendance.models import AttendanceSettings

    present = counts.get(AttendanceRecord.Status.PRESENT, 0)
    absent = counts.get(AttendanceRecord.Status.ABSENT, 0)
    on_duty = counts.get(AttendanceRecord.Status.ON_DUTY, 0)

    if on_duty_treatment == AttendanceSettings.OnDutyTreatment.COUNT_AS_ATTENDED:
        attended = present + on_duty
        total_counted = present + absent + on_duty
    elif on_duty_treatment == AttendanceSettings.OnDutyTreatment.EXCLUDE_FROM_TOTAL:
        attended = present
        total_counted = present + absent
    else:
        attended = present
        total_counted = present + absent + on_duty

    return {
        "present": present,
        "absent": absent,
        "on_duty": on_duty,
        "attended": attended,
        "total_counted": total_counted,
    }


def compute_shortage_students_bulk(students_qs, *, subject_obj=None) -> list[dict]:
    """Compute ineligible/shortage students using 2 SQL queries (eliminates per-student N+1 loops)."""
    from django.db.models import Count
    from apps.attendance.models import AttendanceSettings

    students = list(students_qs.select_related("user", "department", "course"))
    if not students:
        return []

    student_ids = [s.pk for s in students]
    settings_map = {cfg.department_id: cfg for cfg in AttendanceSettings.objects.all()}
    global_cfg = settings_map.get(None)

    rec_qs = AttendanceRecord.objects.filter(student_id__in=student_ids)
    if subject_obj is not None:
        rec_qs = rec_qs.filter(session__subject=subject_obj)
    counts_raw = rec_qs.values("student_id", "status").annotate(cnt=Count("id"))

    per_student_counts: dict = {}
    for row in counts_raw:
        per_student_counts.setdefault(row["student_id"], {})[row["status"]] = row["cnt"]

    shortage_rows = []
    for stu in students:
        cfg = settings_map.get(stu.department_id) or global_cfg or get_attendance_settings(stu.department)
        b = _buckets_from_status_counts(per_student_counts.get(stu.pk, {}), cfg.on_duty_treatment)
        if b["total_counted"] == 0:
            continue
        m = calculate_attendance_metrics(
            attended=b["attended"],
            total=b["total_counted"],
            threshold=cfg.minimum_percentage,
            warning_buffer=cfg.warning_buffer_percentage,
        )
        m.update(b)
        if not m["is_eligible"]:
            shortage_rows.append({"student": stu, "overall": m})

    shortage_rows.sort(key=lambda r: r["overall"]["percentage_float"])
    return shortage_rows


def build_shortage_csv_response(shortage_rows: list[dict], *, filename: str = "campus360_shortage_report.csv") -> HttpResponse:
    """Export shortage student list to CSV."""
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    writer = csv.writer(response)
    writer.writerow([
        "Register Number",
        "Student Name",
        "Department",
        "Course",
        "Semester",
        "Attended",
        "Total Counted",
        "Attendance %",
        "Required %",
        "Consecutive Classes Needed",
    ])
    for row in shortage_rows:
        stu = row["student"]
        ov = row["overall"]
        writer.writerow([
            _sanitize_csv(stu.register_number),
            _sanitize_csv(stu.user.full_name),
            _sanitize_csv(stu.department.code),
            _sanitize_csv(stu.course.code),
            _sanitize_csv(stu.current_semester_number),
            _sanitize_csv(ov["attended"]),
            _sanitize_csv(ov["total"]),
            _sanitize_csv(ov["percentage"]),
            _sanitize_csv(ov["threshold"]),
            _sanitize_csv(ov["required_consecutive"]),
        ])
    return response
