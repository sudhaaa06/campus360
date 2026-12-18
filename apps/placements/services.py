"""Services for Placement Applications, Shortlisting, Interview Scheduling, Notifications & PDF Reports."""
import csv

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import HttpResponse
from django.urls import reverse
from fpdf import FPDF

from apps.accounts.models import AdminAuditLog, User
from apps.accounts.services import record_admin_audit
from apps.notifications.models import Notification
from apps.notifications.services import create_user_notification
from apps.placements.analytics import build_placement_analytics
from apps.placements.eligibility import evaluate_student_eligibility
from apps.placements.models import PlacementApplication, PlacementDrive
from apps.students.models import StudentProfile


def _safe_pdf(value) -> str:
    return ("" if value is None else str(value)).encode("latin-1", "replace").decode("latin-1")


@transaction.atomic
def apply_to_placement_drive(*, student: StudentProfile, drive: PlacementDrive, actor: User) -> PlacementApplication:
    """Validate eligibility engine status and submit student job application."""
    if PlacementApplication.objects.filter(drive=drive, student=student).exists():
        raise ValidationError("You have already applied to this placement drive.")

    elig = evaluate_student_eligibility(student, drive)
    if not elig["is_eligible"]:
        raise ValidationError("Not eligible to apply: " + "; ".join(elig["reasons"]))

    first_round = (drive.recruitment_rounds or ["Applied"])[0]
    app = PlacementApplication.objects.create(
        drive=drive,
        student=student,
        status=PlacementApplication.Status.APPLIED,
        current_round=first_round,
    )
    create_user_notification(
        recipient=student.user,
        title=f"Applied: {drive.company.name} ({drive.job_title})",
        message=f"Application submitted for {drive.job_title} ({drive.salary_package_lpa} LPA).",
        notification_type=Notification.NotificationType.SYSTEM,
        link_url=reverse("placements:student_portal"),
    )
    return app


@transaction.atomic
def update_placement_application_stage(
    *,
    application: PlacementApplication,
    status_val: str,
    current_round: str = "",
    interview_at=None,
    interview_venue: str = "",
    offered_package_lpa=None,
    officer_notes: str = "",
    actor: User,
    request=None,
) -> PlacementApplication:
    """Update candidate shortlist, interview schedule, or selection outcome & notify student + parents."""
    if not (actor.is_institutional_admin or actor.role == User.Role.PLACEMENT_OFFICER):
        raise PermissionDenied("Only Placement Officers or Institutional Admins can update candidate selection stages.")

    application.status = status_val
    if current_round.strip():
        application.current_round = current_round.strip()
    if interview_at is not None:
        application.interview_at = interview_at
    if interview_venue.strip():
        application.interview_venue = interview_venue.strip()
    if offered_package_lpa is not None:
        application.offered_package_lpa = offered_package_lpa
    elif status_val == PlacementApplication.Status.SELECTED and application.offered_package_lpa is None:
        application.offered_package_lpa = application.drive.salary_package_lpa
    if officer_notes.strip():
        application.officer_notes = officer_notes.strip()
    application.save()

    link = reverse("placements:student_portal")
    title = f"Placement Update: {application.drive.company.name} — {application.get_status_display()}"
    msg = f"{application.drive.job_title} ({application.current_round or 'Update'})."
    if application.interview_at:
        msg += f" Interview: {application.interview_at:%Y-%m-%d %H:%M} @ {application.interview_venue or 'Campus Placement Cell'}."
    if application.status == PlacementApplication.Status.SELECTED:
        msg += f" Offer Package: {application.offered_package_lpa} LPA."

    ev_type = (
        Notification.EventType.INTERVIEW_SCHEDULE
        if application.status == PlacementApplication.Status.INTERVIEW_SCHEDULED
        else Notification.EventType.PLACEMENT_OPPORTUNITY
    )
    create_user_notification(
        recipient=application.student.user,
        title=title,
        message=msg,
        notification_type=Notification.NotificationType.SYSTEM,
        event_type=ev_type,
        link_url=link,
    )
    if application.status in {PlacementApplication.Status.INTERVIEW_SCHEDULED, PlacementApplication.Status.SELECTED}:
        for parent in application.student.parents.select_related("user"):
            create_user_notification(
                recipient=parent.user,
                title=f"[Ward Placement] {application.student.register_number}: {application.get_status_display()}",
                message=msg,
                notification_type=Notification.NotificationType.SYSTEM,
                event_type=ev_type,
                link_url=link,
            )

    record_admin_audit(
        request,
        actor=actor,
        action=AdminAuditLog.Action.UPDATE,
        target_model="PlacementApplication",
        target_id=str(application.pk),
        summary=f"{application.student.register_number} @ {application.drive.company.name} -> {status_val}",
    )
    return application


def build_placement_report_pdf_bytes() -> bytes:
    """Generate Placement Analytics & Selection PDF Report."""
    stats = build_placement_analytics()
    selected = list(
        PlacementApplication.objects.filter(status=PlacementApplication.Status.SELECTED)
        .select_related("student", "student__user", "student__department", "drive", "drive__company")
        .order_by("-offered_package_lpa", "student__register_number")
    )

    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()

    pdf.set_fill_color(15, 23, 42)
    pdf.rect(0, 0, 297, 22, style="F")
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 13)
    pdf.set_xy(10, 6)
    pdf.cell(0, 6, "CAMPUS360 PLACEMENT PERFORMANCE REPORT", new_x="LMARGIN", new_y="NEXT")

    pdf.set_y(28)
    pdf.set_text_color(15, 23, 42)
    pdf.set_font("Helvetica", "B", 9.5)
    pdf.cell(
        0,
        7,
        _safe_pdf(
            f"Companies: {stats['total_companies']} | Registered: {stats['registered_candidates']} | "
            f"Eligible: {stats['eligible_candidates']} | Placed: {stats['students_placed']} ({stats['placement_percentage']}%) | Avg Package: {stats['average_salary_lpa']} LPA"
        ),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(3)

    pdf.set_fill_color(79, 70, 229)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 8)
    for title, w in [("Reg No", 28), ("Student", 55), ("Dept", 24), ("Company", 60), ("Job Role", 72), ("Package (LPA)", 36)]:
        pdf.cell(w, 7, title, border=1, fill=True)
    pdf.ln()

    pdf.set_text_color(15, 23, 42)
    pdf.set_font("Helvetica", "", 8)
    for app in selected:
        pkg = app.offered_package_lpa if app.offered_package_lpa is not None else app.drive.salary_package_lpa
        pdf.cell(28, 6, _safe_pdf(app.student.register_number), border=1)
        pdf.cell(55, 6, _safe_pdf(app.student.user.full_name[:30]), border=1)
        pdf.cell(24, 6, _safe_pdf(app.student.department.code), border=1)
        pdf.cell(60, 6, _safe_pdf(app.drive.company.name[:32]), border=1)
        pdf.cell(72, 6, _safe_pdf(app.drive.job_title[:36]), border=1)
        pdf.cell(36, 6, f"{pkg:.2f}", border=1, new_x="LMARGIN", new_y="NEXT")

    return bytes(pdf.output())


def build_placement_csv_response() -> HttpResponse:
    selected = (
        PlacementApplication.objects.filter(status=PlacementApplication.Status.SELECTED)
        .select_related("student", "student__user", "student__department", "drive", "drive__company")
    )
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = 'attachment; filename="campus360_placements_report.csv"'
    writer = csv.writer(resp)
    writer.writerow(["Register Number", "Student Name", "Department", "Company", "Role", "Package (LPA)", "Status"])
    for app in selected:
        pkg = app.offered_package_lpa if app.offered_package_lpa is not None else app.drive.salary_package_lpa
        writer.writerow([
            app.student.register_number,
            app.student.user.full_name,
            app.student.department.code,
            app.drive.company.name,
            app.drive.job_title,
            f"{pkg:.2f}",
            app.status,
        ])
    return resp
