"""Services for Examination scoping, marks validation, approval workflows, HOD analytics, and PDF reports."""
import csv
import io
from collections import defaultdict
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q, QuerySet
from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone
from fpdf import FPDF

from apps.academics.models import Department
from apps.accounts.models import AdminAuditLog, User
from apps.accounts.scoping import get_hod_department, scope_students_queryset
from apps.accounts.services import record_admin_audit
from apps.examinations.grading import (
    compute_student_academic_performance,
    evaluate_mark_against_scheme,
    get_effective_grading_scheme,
)
from apps.examinations.models import Examination, MarkAuditLog, StudentMark
from apps.notifications.models import Notification
from apps.notifications.services import create_user_notification
from apps.students.models import StudentEnrollment, StudentProfile


def _safe_pdf_text(value) -> str:
    return ("" if value is None else str(value)).encode("latin-1", "replace").decode("latin-1")


def _sanitize_csv_cell(value) -> str:
    text = "" if value is None else str(value)
    if text and text[0] in ("=", "+", "-", "@"):
        return f"'{text}"
    return text


def scope_examinations_queryset(user: User, *, published_only: bool = False) -> QuerySet[Examination]:
    """Scope Examinations visible to the authenticated user."""
    base = Examination.objects.filter(is_archived=False).select_related(
        "department",
        "academic_year",
        "semester",
        "course",
        "section",
        "subject",
        "faculty",
        "faculty__user",
    )
    if published_only:
        base = base.filter(result_status=Examination.ResultStatus.PUBLISHED)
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
            section__enrollments__student__user=user,
            section__enrollments__status=StudentEnrollment.Status.ENROLLED,
        ).distinct()
    if user.role == User.Role.PARENT:
        return base.filter(
            section__enrollments__student__parents__user=user,
            section__enrollments__status=StudentEnrollment.Status.ENROLLED,
        ).distinct()
    if user.role == User.Role.PLACEMENT_OFFICER:
        return base.filter(result_status=Examination.ResultStatus.PUBLISHED)
    return base.none()


def scope_student_marks_queryset(user: User) -> QuerySet[StudentMark]:
    """Scope StudentMark rows ensuring unpublished results stay strictly private from students/parents."""
    base = StudentMark.objects.filter(examination__is_archived=False).select_related(
        "examination",
        "examination__subject",
        "examination__semester",
        "examination__section",
        "examination__department",
        "student",
        "student__user",
    )
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.HOD:
        return base.filter(examination__department__hod=user)
    if user.role == User.Role.FACULTY:
        return base.filter(
            Q(examination__faculty__user=user)
            | Q(examination__created_by=user)
            | Q(
                examination__section__faculty_assignments__faculty__user=user,
                examination__section__faculty_assignments__is_active=True,
            )
        ).distinct()
    if user.role == User.Role.STUDENT:
        return base.filter(
            student__user=user,
            examination__result_status=Examination.ResultStatus.PUBLISHED,
        )
    if user.role == User.Role.PARENT:
        return base.filter(
            student__parents__user=user,
            examination__result_status=Examination.ResultStatus.PUBLISHED,
        )
    if user.role == User.Role.PLACEMENT_OFFICER:
        return base.filter(examination__result_status=Examination.ResultStatus.PUBLISHED)
    return base.none()


def can_manage_examination(user: User, exam: Examination) -> bool:
    """Return True if user belongs to the authorized staff able to manage this examination."""
    if not user.is_authenticated:
        return False
    if user.is_institutional_admin:
        return True
    if user.role == User.Role.HOD:
        return exam.department.hod_id == user.pk
    if user.role == User.Role.FACULTY:
        if exam.faculty and exam.faculty.user_id == user.pk:
            return True
        if exam.created_by_id == user.pk:
            return True
        return exam.section.faculty_assignments.filter(
            faculty__user=user,
            subject=exam.subject,
            is_active=True,
        ).exists()
    return False


def can_edit_examination_marks(user: User, exam: Examination) -> bool:
    """Enforce workflow lock: faculty cannot alter marks after submission/approval/publication."""
    if not can_manage_examination(user, exam):
        return False
    if user.is_institutional_admin:
        return exam.result_status != Examination.ResultStatus.PUBLISHED
    if user.role == User.Role.HOD and exam.department.hod_id == user.pk:
        return exam.result_status in {Examination.ResultStatus.DRAFT, Examination.ResultStatus.SUBMITTED}
    return exam.result_status == Examination.ResultStatus.DRAFT


def can_approve_examination(user: User, exam: Examination) -> bool:
    """Only department HOD or Institutional Admin can verify and approve submitted results."""
    if not user.is_authenticated:
        return False
    if user.is_institutional_admin:
        return True
    return user.role == User.Role.HOD and exam.department.hod_id == user.pk


@transaction.atomic
def save_exam_marks(
    *,
    exam: Examination,
    marks_payload: dict[str, dict],
    actor: User,
    action_label: str = "MARKS_SAVED",
    request=None,
) -> int:
    """Validate and save student marks for an Examination, computing configured letter grades."""
    if not can_edit_examination_marks(actor, exam):
        raise PermissionDenied("Results are locked in the current workflow state or you lack authorization.")

    scheme = get_effective_grading_scheme(exam.department)
    enrolled_students = list(
        StudentProfile.objects.filter(
            enrollments__section=exam.section,
            enrollments__status=StudentEnrollment.Status.ENROLLED,
            is_archived=False,
        )
        .select_related("user")
        .distinct()
    )
    existing_map = {str(m.student_id): m for m in StudentMark.objects.filter(examination=exam)}
    normalized_payload = {str(k): v for k, v in marks_payload.items()}

    saved_count = 0
    for student in enrolled_students:
        sid = str(student.pk)
        entry = normalized_payload.get(sid)
        if not entry:
            continue

        is_absent = bool(entry.get("is_absent"))
        raw_marks = entry.get("marks_obtained")
        remarks = (entry.get("remarks") or "").strip()[:200]

        marks_dec: Decimal | None = None
        if not is_absent:
            if raw_marks in ("", None):
                continue
            try:
                marks_dec = Decimal(str(raw_marks)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            except (InvalidOperation, ValueError):
                raise ValidationError(f"Invalid numeric marks '{raw_marks}' for {student.register_number}.")
            if marks_dec < 0 or marks_dec > exam.max_marks:
                raise ValidationError(
                    f"Marks {marks_dec} for {student.register_number} must be between 0 and {exam.max_marks}."
                )

        graded = evaluate_mark_against_scheme(
            marks_obtained=marks_dec,
            is_absent=is_absent,
            max_marks=exam.max_marks,
            passing_marks=exam.passing_marks,
            scheme=scheme,
        )

        existing = existing_map.get(sid)
        new_repr = "AB" if is_absent else str(marks_dec)
        if existing is None:
            mark_obj = StudentMark.objects.create(
                examination=exam,
                student=student,
                marks_obtained=None if is_absent else marks_dec,
                is_absent=is_absent,
                remarks=remarks,
                percentage=graded["percentage"],
                letter_grade=graded["letter_grade"],
                grade_point=graded["grade_point"],
                is_pass=graded["is_pass"],
                entered_by=actor,
            )
            MarkAuditLog.objects.create(
                examination=exam,
                student_mark=mark_obj,
                changed_by=actor,
                action=action_label,
                previous_marks="",
                new_marks=new_repr,
                previous_status=exam.result_status,
                new_status=exam.result_status,
                notes=f"Entered {new_repr} ({graded['letter_grade']})",
            )
            saved_count += 1
        else:
            prev_repr = "AB" if existing.is_absent else str(existing.marks_obtained)
            if (
                existing.is_absent != is_absent
                or existing.marks_obtained != (None if is_absent else marks_dec)
                or existing.remarks != remarks
                or existing.letter_grade != graded["letter_grade"]
            ):
                existing.marks_obtained = None if is_absent else marks_dec
                existing.is_absent = is_absent
                existing.remarks = remarks
                existing.percentage = graded["percentage"]
                existing.letter_grade = graded["letter_grade"]
                existing.grade_point = graded["grade_point"]
                existing.is_pass = graded["is_pass"]
                existing.entered_by = actor
                existing.save()
                MarkAuditLog.objects.create(
                    examination=exam,
                    student_mark=existing,
                    changed_by=actor,
                    action=action_label,
                    previous_marks=prev_repr,
                    new_marks=new_repr,
                    previous_status=exam.result_status,
                    new_status=exam.result_status,
                    notes=f"Updated marks from {prev_repr} to {new_repr} ({graded['letter_grade']})",
                )
                saved_count += 1

    record_admin_audit(
        request,
        actor=actor,
        action=AdminAuditLog.Action.UPDATE,
        target_model="Examination",
        target_id=str(exam.pk),
        summary=f"Saved {saved_count} marks for {exam.title} ({exam.subject.code})",
    )
    return saved_count


def parse_and_validate_marks_csv(exam: Examination, csv_bytes: bytes) -> dict:
    """Parse and validate a bulk marks CSV file against section enrollments and max_marks."""
    try:
        decoded = csv_bytes.decode("utf-8-sig")
    except UnicodeDecodeError:
        return {"rows": [], "errors": ["CSV file must be UTF-8 encoded."]}

    reader = csv.DictReader(io.StringIO(decoded))
    if not reader.fieldnames:
        return {"rows": [], "errors": ["CSV file is empty or missing header row."]}

    headers = {h.strip().lower() for h in reader.fieldnames if h}
    if "register_number" not in headers or "marks_obtained" not in headers:
        return {
            "rows": [],
            "errors": ["CSV must include 'register_number' and 'marks_obtained' columns."],
        }

    enrolled_by_reg = {
        enr.student.register_number.upper(): enr.student
        for enr in StudentEnrollment.objects.filter(
            section=exam.section,
            status=StudentEnrollment.Status.ENROLLED,
            student__is_archived=False,
        ).select_related("student", "student__user")
    }

    parsed_rows = []
    errors = []
    seen_regs = set()

    for line_no, raw in enumerate(reader, start=2):
        row = {str(k).strip().lower(): (v or "").strip() for k, v in raw.items() if k}
        reg = row.get("register_number", "").upper()
        if not reg:
            errors.append(f"Row {line_no}: missing register_number.")
            continue
        if reg in seen_regs:
            errors.append(f"Row {line_no}: duplicate register_number '{reg}'.")
            continue
        seen_regs.add(reg)

        student = enrolled_by_reg.get(reg)
        if student is None:
            errors.append(f"Row {line_no}: student '{reg}' is not enrolled in {exam.section.name}.")
            continue

        absent_flag = row.get("is_absent", "").lower() in {"1", "true", "yes", "y", "ab", "absent"}
        raw_mark = row.get("marks_obtained", "")
        if raw_mark.upper() == "AB":
            absent_flag = True

        marks_val = None
        if not absent_flag:
            if raw_mark == "":
                errors.append(f"Row {line_no} ({reg}): marks_obtained required unless is_absent is true.")
                continue
            try:
                marks_val = Decimal(raw_mark).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            except InvalidOperation:
                errors.append(f"Row {line_no} ({reg}): '{raw_mark}' is not a valid number.")
                continue
            if marks_val < 0 or marks_val > exam.max_marks:
                errors.append(
                    f"Row {line_no} ({reg}): marks {marks_val} out of bounds [0, {exam.max_marks}]."
                )
                continue

        parsed_rows.append(
            {
                "student": student,
                "marks_obtained": marks_val,
                "is_absent": absent_flag,
                "remarks": row.get("remarks", "")[:200],
            }
        )

    return {"rows": parsed_rows, "errors": errors}


@transaction.atomic
def transition_exam_status(
    *,
    exam: Examination,
    target_status: str,
    actor: User,
    review_notes: str = "",
    request=None,
) -> Examination:
    """Enforce DRAFT -> SUBMITTED -> APPROVED -> PUBLISHED workflow with strict RBAC guards."""
    prev_status = exam.result_status
    now = timezone.now()

    if target_status == Examination.ResultStatus.SUBMITTED:
        if not can_manage_examination(actor, exam):
            raise PermissionDenied("You are not authorized to submit these results.")
        if prev_status != Examination.ResultStatus.DRAFT:
            raise ValidationError("Only draft results can be submitted for approval.")
        if not exam.marks.exists():
            raise ValidationError("Enter marks for at least one student before submitting for approval.")
        exam.result_status = Examination.ResultStatus.SUBMITTED
        exam.submitted_by = actor
        exam.submitted_at = now
        exam.review_notes = review_notes.strip()
        exam.save(update_fields=["result_status", "submitted_by", "submitted_at", "review_notes", "updated_at"])

        if exam.department.hod_id and exam.department.hod_id != actor.pk:
            create_user_notification(
                recipient=exam.department.hod,
                title=f"Exam Results Awaiting Verification: {exam.subject.code}",
                message=f"{actor.full_name} submitted {exam.title} ({exam.section.name}) for HOD approval.",
                notification_type=Notification.NotificationType.ACADEMIC,
                link_url=reverse("examinations:hod_dashboard"),
            )

    elif target_status == Examination.ResultStatus.APPROVED:
        if not can_approve_examination(actor, exam):
            raise PermissionDenied("Only the department HOD or Institutional Admin can approve results.")
        if prev_status != Examination.ResultStatus.SUBMITTED:
            raise ValidationError("Only submitted results can be approved.")
        exam.result_status = Examination.ResultStatus.APPROVED
        exam.approved_by = actor
        exam.approved_at = now
        exam.review_notes = review_notes.strip()
        exam.save(update_fields=["result_status", "approved_by", "approved_at", "review_notes", "updated_at"])

        if exam.submitted_by_id and exam.submitted_by_id != actor.pk:
            create_user_notification(
                recipient=exam.submitted_by,
                title=f"Exam Results Approved: {exam.subject.code}",
                message=f"{exam.title} ({exam.section.name}) was approved by {actor.full_name} and is ready to publish.",
                notification_type=Notification.NotificationType.ACADEMIC,
                link_url=reverse("examinations:detail", kwargs={"pk": exam.pk}),
            )

    elif target_status == Examination.ResultStatus.DRAFT:
        if not can_approve_examination(actor, exam):
            raise PermissionDenied("Only the department HOD or Institutional Admin can return results to draft.")
        if prev_status not in {Examination.ResultStatus.SUBMITTED, Examination.ResultStatus.APPROVED}:
            raise ValidationError("Only submitted or approved results can be returned to draft.")
        exam.result_status = Examination.ResultStatus.DRAFT
        exam.review_notes = review_notes.strip() or "Returned to draft for revision."
        exam.save(update_fields=["result_status", "review_notes", "updated_at"])

    elif target_status == Examination.ResultStatus.PUBLISHED:
        if not (can_approve_examination(actor, exam) or can_manage_examination(actor, exam)):
            raise PermissionDenied("You are not authorized to publish these results.")
        if prev_status != Examination.ResultStatus.APPROVED:
            raise ValidationError("Results must be verified and approved by HOD before publication.")
        exam.result_status = Examination.ResultStatus.PUBLISHED
        exam.published_by = actor
        exam.published_at = now
        if review_notes.strip():
            exam.review_notes = review_notes.strip()
        exam.save(update_fields=["result_status", "published_by", "published_at", "review_notes", "updated_at"])

        # Notify evaluated students & linked parents upon official publication
        pub_link = reverse("examinations:student_results")
        for mark in exam.marks.select_related("student__user").prefetch_related("student__parents__user"):
            create_user_notification(
                recipient=mark.student.user,
                title=f"Result Published: {exam.subject.code} — {exam.title}",
                message=f"Grade: {mark.letter_grade} ({mark.percentage}%). View your official marksheet.",
                notification_type=Notification.NotificationType.ACADEMIC,
                event_type=Notification.EventType.RESULT_PUBLICATION,
                event_key=f"result_pub:{exam.pk}:{mark.student_id}",
                link_url=pub_link,
            )
            for parent in mark.student.parents.all():
                create_user_notification(
                    recipient=parent.user,
                    title=f"[Ward Result] {exam.subject.code} — {exam.title}",
                    message=f"{mark.student.user.full_name} scored {mark.percentage}% (Grade {mark.letter_grade}).",
                    notification_type=Notification.NotificationType.ACADEMIC,
                    event_type=Notification.EventType.RESULT_PUBLICATION,
                    event_key=f"result_pub:{exam.pk}:{mark.student_id}:{parent.pk}",
                    link_url=pub_link,
                )
    else:
        raise ValidationError("Unsupported result status transition.")

    MarkAuditLog.objects.create(
        examination=exam,
        changed_by=actor,
        action=f"STATUS_{target_status}",
        previous_status=prev_status,
        new_status=exam.result_status,
        notes=review_notes.strip()[:255] or f"Transitioned from {prev_status} to {exam.result_status}",
    )
    record_admin_audit(
        request,
        actor=actor,
        action=AdminAuditLog.Action.UPDATE,
        target_model="Examination",
        target_id=str(exam.pk),
        summary=f"{exam.title} status changed: {prev_status} -> {exam.result_status}",
    )
    return exam


def build_hod_department_performance(user: User, department: Department | None = None) -> dict:
    """Compute department pass %, subject-wise performance, and students needing academic support."""
    exams_qs = scope_examinations_queryset(user)
    if department is not None:
        exams_qs = exams_qs.filter(department=department)

    pending_approvals = list(exams_qs.filter(result_status=Examination.ResultStatus.SUBMITTED))
    ready_to_publish = list(exams_qs.filter(result_status=Examination.ResultStatus.APPROVED))
    published_exams = list(exams_qs.filter(result_status=Examination.ResultStatus.PUBLISHED))

    pub_marks = list(
        StudentMark.objects.filter(examination__in=published_exams)
        .select_related("examination", "examination__subject", "student", "student__user")
    )

    total_entries = len(pub_marks)
    pass_entries = sum(1 for m in pub_marks if m.is_pass)
    pass_percentage = (
        ((Decimal(pass_entries) * Decimal("100")) / Decimal(total_entries)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if total_entries > 0
        else Decimal("0.00")
    )

    # Subject-wise aggregation across published exams
    subj_buckets: dict[str, dict] = {}
    for m in pub_marks:
        subj = m.examination.subject
        bucket = subj_buckets.setdefault(
            str(subj.pk),
            {
                "subject": subj,
                "count": 0,
                "passes": 0,
                "pct_sum": Decimal("0.00"),
                "max_pct": Decimal("0.00"),
            },
        )
        bucket["count"] += 1
        if m.is_pass:
            bucket["passes"] += 1
        bucket["pct_sum"] += m.percentage
        if m.percentage > bucket["max_pct"]:
            bucket["max_pct"] = m.percentage

    subject_performance = []
    for b in subj_buckets.values():
        cnt = b["count"]
        avg = (b["pct_sum"] / Decimal(cnt)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        p_rate = ((Decimal(b["passes"]) * Decimal("100")) / Decimal(cnt)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        subject_performance.append(
            {
                "subject": b["subject"],
                "evaluated": cnt,
                "passed": b["passes"],
                "failed": cnt - b["passes"],
                "average_percentage": avg,
                "pass_percentage": p_rate,
                "highest_percentage": b["max_pct"],
            }
        )
    subject_performance.sort(key=lambda x: x["subject"].code)

    # Identify students requiring academic support (fails >= 1 published exam OR average < 55%)
    students_qs = scope_students_queryset(user)
    if department is not None:
        students_qs = students_qs.filter(department=department)

    stu_marks_map: dict[str, list[StudentMark]] = defaultdict(list)
    for m in pub_marks:
        stu_marks_map[str(m.student_id)].append(m)

    support_students = []
    for stu in students_qs.select_related("user", "department"):
        s_marks = stu_marks_map.get(str(stu.pk), [])
        if not s_marks:
            continue
        failed_exams = [m for m in s_marks if not m.is_pass]
        avg_pct = (sum(m.percentage for m in s_marks) / Decimal(len(s_marks))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if failed_exams or avg_pct < Decimal("55.00"):
            support_students.append(
                {
                    "student": stu,
                    "average_percentage": avg_pct,
                    "failed_count": len(failed_exams),
                    "total_evaluated": len(s_marks),
                    "failed_subjects": sorted({m.examination.subject.code for m in failed_exams}),
                }
            )
    support_students.sort(key=lambda x: (-x["failed_count"], x["average_percentage"]))

    return {
        "pending_approvals": pending_approvals,
        "ready_to_publish": ready_to_publish,
        "published_count": len(published_exams),
        "total_marks_evaluated": total_entries,
        "department_pass_percentage": pass_percentage,
        "subject_performance": subject_performance,
        "support_students": support_students,
    }


def build_student_marksheet_pdf_bytes(student: StudentProfile) -> bytes:
    """Render an official Campus360 PDF marksheet & transcript using ONLY published results."""
    perf = compute_student_academic_performance(student, include_unpublished=False)

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    # Header band
    pdf.set_fill_color(15, 23, 42)
    pdf.rect(0, 0, 210, 28, style="F")
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 15)
    pdf.set_xy(12, 7)
    pdf.cell(0, 7, "CAMPUS360 ACADEMIC TRANSCRIPT & MARKSHEET", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_x(12)
    pdf.cell(0, 5, _safe_pdf_text(f"Generated on {timezone.localdate().isoformat()} | Grading Scale: {perf['scheme'].name}"))

    # Student metadata
    pdf.set_y(34)
    pdf.set_text_color(15, 23, 42)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(95, 6, _safe_pdf_text(f"Student Name: {student.user.full_name}"))
    pdf.cell(95, 6, _safe_pdf_text(f"Register Number: {student.register_number}"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(95, 6, _safe_pdf_text(f"Department: {student.department.code} - {student.department.name}"))
    pdf.cell(95, 6, _safe_pdf_text(f"Course / Semester: {student.course.code} | Sem {student.current_semester_number}"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    # KPI summary banner
    pdf.set_fill_color(241, 245, 249)
    pdf.set_font("Helvetica", "B", 9)
    pdf.cell(47, 8, _safe_pdf_text(f"CGPA: {perf['cgpa']}"), border=1, fill=True)
    pdf.cell(47, 8, _safe_pdf_text(f"Latest SGPA: {perf['latest_sgpa']}"), border=1, fill=True)
    pdf.cell(47, 8, _safe_pdf_text(f"Avg %: {perf['overall_average_percentage']}%"), border=1, fill=True)
    pdf.cell(49, 8, _safe_pdf_text(f"Credits Earned: {perf['total_credits']}"), border=1, fill=True, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)

    # Published results table
    rows = perf["semester_marks"] or perf["all_marks"]
    if rows:
        pdf.set_fill_color(79, 70, 229)
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Helvetica", "B", 8)
        headers = [("Sem", 12), ("Code", 20), ("Subject", 64), ("Exam", 28), ("Marks", 22), ("%", 16), ("Grade", 14), ("Status", 14)]
        for title, w in headers:
            pdf.cell(w, 7, title, border=1, fill=True)
        pdf.ln()

        pdf.set_text_color(15, 23, 42)
        pdf.set_font("Helvetica", "", 8)
        for mark in rows:
            ex = mark.examination
            marks_str = "AB" if mark.is_absent else f"{mark.marks_obtained}/{ex.max_marks}"
            pdf.cell(12, 6, str(ex.semester.number), border=1)
            pdf.cell(20, 6, _safe_pdf_text(ex.subject.code), border=1)
            pdf.cell(64, 6, _safe_pdf_text(ex.subject.name[:34]), border=1)
            pdf.cell(28, 6, _safe_pdf_text(ex.get_exam_type_display()[:15]), border=1)
            pdf.cell(22, 6, _safe_pdf_text(marks_str), border=1)
            pdf.cell(16, 6, f"{mark.percentage}%", border=1)
            pdf.cell(14, 6, _safe_pdf_text(mark.letter_grade), border=1)
            pdf.cell(14, 6, "PASS" if mark.is_pass else "FAIL", border=1, new_x="LMARGIN", new_y="NEXT")
    else:
        pdf.set_font("Helvetica", "I", 9)
        pdf.cell(0, 8, "No published examination results available yet.", new_x="LMARGIN", new_y="NEXT")

    return bytes(pdf.output())


def build_department_exam_pdf_bytes(user: User, department: Department | None = None) -> bytes:
    """Generate an HOD/Admin academic performance PDF report."""
    hod_data = build_hod_department_performance(user, department)
    dept_label = f"{department.code} - {department.name}" if department else "Institutional Scope"

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()
    pdf.set_fill_color(15, 23, 42)
    pdf.rect(0, 0, 210, 24, style="F")
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 14)
    pdf.set_xy(12, 6)
    pdf.cell(0, 6, "CAMPUS360 ACADEMIC PERFORMANCE REPORT", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_x(12)
    pdf.cell(0, 5, _safe_pdf_text(f"Scope: {dept_label} | Generated: {timezone.localdate().isoformat()}"))

    pdf.set_y(30)
    pdf.set_text_color(15, 23, 42)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(0, 6, _safe_pdf_text(
        f"Published Exams: {hod_data['published_count']} | Overall Pass Rate: {hod_data['department_pass_percentage']}% | Support Flagged Students: {len(hod_data['support_students'])}"
    ), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    pdf.set_fill_color(79, 70, 229)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 8)
    for title, w in [("Code", 22), ("Subject Name", 76), ("Evaluated", 22), ("Pass %", 22), ("Avg %", 22), ("Highest %", 26)]:
        pdf.cell(w, 7, title, border=1, fill=True)
    pdf.ln()

    pdf.set_text_color(15, 23, 42)
    pdf.set_font("Helvetica", "", 8)
    for row in hod_data["subject_performance"]:
        pdf.cell(22, 6, _safe_pdf_text(row["subject"].code), border=1)
        pdf.cell(76, 6, _safe_pdf_text(row["subject"].name[:40]), border=1)
        pdf.cell(22, 6, str(row["evaluated"]), border=1)
        pdf.cell(22, 6, f"{row['pass_percentage']}%", border=1)
        pdf.cell(22, 6, f"{row['average_percentage']}%", border=1)
        pdf.cell(26, 6, f"{row['highest_percentage']}%", border=1, new_x="LMARGIN", new_y="NEXT")

    if hod_data["support_students"]:
        pdf.ln(5)
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(0, 6, "Students Requiring Academic Support", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 8)
        for item in hod_data["support_students"][:25]:
            stu = item["student"]
            pdf.cell(
                0,
                5,
                _safe_pdf_text(
                    f"- {stu.register_number} ({stu.user.full_name}): Avg {item['average_percentage']}%, Failed {item['failed_count']} ({', '.join(item['failed_subjects'])})"
                ),
                new_x="LMARGIN",
                new_y="NEXT",
            )

    return bytes(pdf.output())


def build_exam_marks_csv_response(exam: Examination) -> HttpResponse:
    """Export an examination's mark register safely as CSV."""
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="exam_{exam.subject.code}_{exam.section.name}.csv"'
    writer = csv.writer(response)
    writer.writerow(["Register Number", "Student Name", "Marks Obtained", "Max Marks", "Absent", "Percentage", "Grade", "Grade Point", "Result", "Remarks"])
    for m in exam.marks.select_related("student__user").order_by("student__register_number"):
        writer.writerow([
            _sanitize_csv_cell(m.student.register_number),
            _sanitize_csv_cell(m.student.user.full_name),
            "AB" if m.is_absent else m.marks_obtained,
            exam.max_marks,
            "Yes" if m.is_absent else "No",
            m.percentage,
            m.letter_grade,
            m.grade_point,
            "PASS" if m.is_pass else "FAIL",
            _sanitize_csv_cell(m.remarks),
        ])
    return response
