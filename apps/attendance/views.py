"""Web views for Campus360 Phase 4 Smart Attendance Management."""
import calendar as py_calendar
from datetime import date

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views import View
from django.views.generic import ListView

from apps.academics.models import AcademicEvent, Department, Section, Semester, Subject
from apps.accounts.models import User
from apps.accounts.permissions import RoleRequiredMixin
from apps.accounts.scoping import (
    get_faculty_profile,
    get_hod_department,
    scope_departments_queryset,
    scope_sections_queryset,
    scope_students_queryset,
    scope_subjects_queryset,
)
from apps.attendance.calculator import (
    calculate_attendance_metrics,
    compute_student_attendance_summary,
    count_attendance_buckets,
    get_attendance_settings,
)
from apps.attendance.forms import (
    AttendanceCorrectionSubmitForm,
    AttendanceSessionSelectForm,
    AttendanceSettingsForm,
    QRSessionCreateForm,
)
from apps.attendance.models import (
    AttendanceAlertLog,
    AttendanceCorrectionAudit,
    AttendanceCorrectionRequest,
    AttendanceRecord,
    AttendanceSession,
    AttendanceSettings,
)
from apps.attendance.qr import (
    generate_qr_session_token,
    render_qr_svg,
    verify_qr_session_token,
)
from apps.attendance.services import (
    build_attendance_csv_response,
    build_attendance_pdf_bytes,
    build_shortage_csv_response,
    can_edit_attendance_session,
    compute_shortage_students_bulk,
    _buckets_from_status_counts,
    process_qr_checkin,
    review_correction_request,
    save_session_attendance,
    scope_attendance_records_queryset,
    scope_attendance_sessions_queryset,
    scope_correction_requests_queryset,
)
from apps.faculty.models import FacultyProfile
from apps.students.models import StudentEnrollment, StudentProfile

ATTENDANCE_STAFF_ROLES = (
    User.Role.SUPER_ADMIN,
    User.Role.COLLEGE_ADMIN,
    User.Role.HOD,
    User.Role.FACULTY,
)


def _scope_session_form(form, user: User) -> None:
    """Restrict form dropdowns to the caller's authorized departments, sections, and subjects."""
    form.fields["department"].queryset = scope_departments_queryset(user)
    form.fields["section"].queryset = scope_sections_queryset(user)
    form.fields["subject"].queryset = scope_subjects_queryset(user)
    current_sem = Semester.objects.filter(is_current=True, is_archived=False).first()
    if current_sem and not form.initial.get("semester"):
        form.fields["semester"].initial = current_sem


def _resolve_faculty_for_session(user: User, section: Section, subject: Subject) -> FacultyProfile | None:
    """Resolve the FacultyProfile recording the session (self for faculty, or assigned/first in dept)."""
    own = get_faculty_profile(user)
    if own is not None:
        return own
    from apps.faculty.models import FacultySubjectAssignment

    assign = FacultySubjectAssignment.objects.filter(
        section=section, subject=subject, is_active=True
    ).select_related("faculty").first()
    if assign:
        return assign.faculty
    if section.class_advisor:
        return section.class_advisor
    return FacultyProfile.objects.filter(department=section.course.department, is_archived=False).first()


class AttendanceIndexView(View):
    """Route each authenticated user to their primary Phase 4 attendance workspace."""

    def get(self, request):
        user = request.user
        if user.is_institutional_admin or user.role == User.Role.HOD:
            return redirect("attendance:admin_dashboard")
        if user.role == User.Role.FACULTY:
            return redirect("attendance:take")
        if user.role in {User.Role.STUDENT, User.Role.PARENT}:
            return redirect("attendance:student_dashboard")
        return redirect("attendance:shortage")


class TakeAttendanceView(RoleRequiredMixin, View):
    """Faculty / HOD / Admin period-wise manual attendance register."""

    allowed_roles = ATTENDANCE_STAFF_ROLES
    template_name = "attendance/take_attendance.html"

    def _build_register_context(self, request, select_form):
        dept_id = request.GET.get("department") or request.POST.get("department")
        sem_id = request.GET.get("semester") or request.POST.get("semester")
        sec_id = request.GET.get("section") or request.POST.get("section")
        subj_id = request.GET.get("subject") or request.POST.get("subject")
        date_str = request.GET.get("date") or request.POST.get("date") or date.today().isoformat()
        period_str = request.GET.get("period_number") or request.POST.get("period_number") or "1"

        roster_rows = []
        selected_section = None
        selected_subject = None
        existing_session = None

        if sec_id and subj_id and date_str and period_str:
            selected_section = scope_sections_queryset(request.user).filter(pk=sec_id).first()
            selected_subject = scope_subjects_queryset(request.user).filter(pk=subj_id).first()
            if selected_section and selected_subject:
                try:
                    target_date = date.fromisoformat(date_str)
                    period_num = int(period_str)
                except ValueError:
                    target_date = date.today()
                    period_num = 1

                existing_session = AttendanceSession.objects.filter(
                    section=selected_section,
                    subject=selected_subject,
                    date=target_date,
                    period_number=period_num,
                ).first()

                existing_map = {}
                if existing_session:
                    existing_map = {
                        str(r.student_id): r
                        for r in AttendanceRecord.objects.filter(session=existing_session)
                    }

                students = (
                    StudentProfile.objects.filter(
                        enrollments__section=selected_section,
                        enrollments__status=StudentEnrollment.Status.ENROLLED,
                        is_archived=False,
                    )
                    .select_related("user")
                    .order_by("register_number")
                    .distinct()
                )
                for stu in students:
                    rec = existing_map.get(str(stu.pk))
                    roster_rows.append({
                        "student": stu,
                        "status": rec.status if rec else AttendanceRecord.Status.PRESENT,
                        "remarks": rec.remarks if rec else "",
                    })

        return {
            "select_form": select_form,
            "roster_rows": roster_rows,
            "selected_section": selected_section,
            "selected_subject": selected_subject,
            "existing_session": existing_session,
            "selected_date": date_str,
            "selected_period": period_str,
            "selected_department": dept_id,
            "selected_semester": sem_id,
            "status_choices": AttendanceRecord.Status.choices,
        }

    def get(self, request):
        initial = {
            "date": request.GET.get("date") or date.today().isoformat(),
            "period_number": request.GET.get("period_number") or 1,
        }
        for key in ("department", "semester", "section", "subject"):
            if request.GET.get(key):
                initial[key] = request.GET.get(key)
        form = AttendanceSessionSelectForm(initial=initial)
        _scope_session_form(form, request.user)
        return render(request, self.template_name, self._build_register_context(request, form))

    def post(self, request):
        form = AttendanceSessionSelectForm(request.POST)
        _scope_session_form(form, request.user)
        if not form.is_valid():
            messages.error(request, "Please select a valid department, semester, section, subject, date, and period.")
            return render(request, self.template_name, self._build_register_context(request, form), status=400)

        data = form.cleaned_data
        section = data["section"]
        subject = data["subject"]
        department = data["department"]
        semester = data["semester"]

        if not scope_sections_queryset(request.user).filter(pk=section.pk).exists():
            raise PermissionDenied("You are not authorized to record attendance for this section.")
        if not scope_subjects_queryset(request.user).filter(pk=subject.pk).exists():
            raise PermissionDenied("You are not authorized to record attendance for this subject.")

        existing = AttendanceSession.objects.filter(
            section=section,
            subject=subject,
            date=data["date"],
            period_number=data["period_number"],
        ).first()

        if existing is not None:
            if not can_edit_attendance_session(request.user, existing):
                raise PermissionDenied("Another faculty member owns this attendance session.")
            session = existing
            if data.get("topic"):
                session.topic = data["topic"]
                session.save(update_fields=["topic", "updated_at"])
        else:
            faculty_prof = _resolve_faculty_for_session(request.user, section, subject)
            if faculty_prof is None:
                messages.error(request, "No FacultyProfile could be resolved for this department/section.")
                return render(request, self.template_name, self._build_register_context(request, form), status=400)
            session = AttendanceSession.objects.create(
                department=department,
                academic_year=semester.academic_year,
                semester=semester,
                section=section,
                subject=subject,
                faculty=faculty_prof,
                date=data["date"],
                period_number=data["period_number"],
                topic=data.get("topic", ""),
                mode=AttendanceSession.Mode.MANUAL,
                created_by=request.user,
            )

        status_map = {}
        remarks_map = {}
        for key, val in request.POST.items():
            if key.startswith("status_"):
                sid = key.replace("status_", "", 1)
                status_map[sid] = val
            elif key.startswith("remarks_"):
                sid = key.replace("remarks_", "", 1)
                remarks_map[sid] = val

        saved_count, _ = save_session_attendance(
            session=session,
            status_by_student_id=status_map,
            remarks_by_student_id=remarks_map,
            actor=request.user,
            reason="Manual attendance register saved",
            finalize=True,
            request=request,
        )
        messages.success(request, f"Attendance saved for {session} ({saved_count} student record(s)).")
        return redirect("attendance:history")


class AttendanceHistoryView(RoleRequiredMixin, ListView):
    """View past attendance sessions with filters, counts, edit links, and report export."""

    allowed_roles = ATTENDANCE_STAFF_ROLES
    model = AttendanceSession
    template_name = "attendance/history.html"
    context_object_name = "sessions"
    paginate_by = 15

    def get_queryset(self):
        qs = scope_attendance_sessions_queryset(self.request.user).annotate(
            present_count=Count("records", filter=Q(records__status=AttendanceRecord.Status.PRESENT)),
            absent_count=Count("records", filter=Q(records__status=AttendanceRecord.Status.ABSENT)),
            od_count=Count("records", filter=Q(records__status=AttendanceRecord.Status.ON_DUTY)),
        )
        dept_id = self.request.GET.get("department", "").strip()
        sec_id = self.request.GET.get("section", "").strip()
        subj_id = self.request.GET.get("subject", "").strip()
        dt_from = self.request.GET.get("date_from", "").strip()
        dt_to = self.request.GET.get("date_to", "").strip()

        if dept_id:
            qs = qs.filter(department_id=dept_id)
        if sec_id:
            qs = qs.filter(section_id=sec_id)
        if subj_id:
            qs = qs.filter(subject_id=subj_id)
        if dt_from:
            qs = qs.filter(date__gte=dt_from)
        if dt_to:
            qs = qs.filter(date__lte=dt_to)
        return qs.order_by("-date", "-period_number")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["departments"] = scope_departments_queryset(self.request.user)
        ctx["sections"] = scope_sections_queryset(self.request.user)
        ctx["subjects"] = scope_subjects_queryset(self.request.user)
        ctx["selected_department"] = self.request.GET.get("department", "")
        ctx["selected_section"] = self.request.GET.get("section", "")
        ctx["selected_subject"] = self.request.GET.get("subject", "")
        ctx["date_from"] = self.request.GET.get("date_from", "")
        ctx["date_to"] = self.request.GET.get("date_to", "")
        return ctx


class SessionEditView(RoleRequiredMixin, View):
    """Edit an existing authorized AttendanceSession with immutable audit logging."""

    allowed_roles = ATTENDANCE_STAFF_ROLES
    template_name = "attendance/session_edit.html"

    def get_session(self, request, pk):
        session = get_object_or_404(
            AttendanceSession.objects.select_related("department", "section", "subject", "faculty__user", "semester"),
            pk=pk,
        )
        if not can_edit_attendance_session(request.user, session):
            raise PermissionDenied("You are not authorized to edit this attendance session.")
        return session

    def get(self, request, pk):
        session = self.get_session(request, pk)
        existing_map = {str(r.student_id): r for r in AttendanceRecord.objects.filter(session=session)}
        students = (
            StudentProfile.objects.filter(
                enrollments__section=session.section,
                enrollments__status=StudentEnrollment.Status.ENROLLED,
                is_archived=False,
            )
            .select_related("user")
            .order_by("register_number")
            .distinct()
        )
        rows = []
        for stu in students:
            rec = existing_map.get(str(stu.pk))
            rows.append({
                "student": stu,
                "record": rec,
                "status": rec.status if rec else AttendanceRecord.Status.ABSENT,
                "remarks": rec.remarks if rec else "",
            })
        audit_entries = AttendanceCorrectionAudit.objects.filter(record__session=session).select_related("changed_by", "record__student")[:25]
        return render(
            request,
            self.template_name,
            {
                "session": session,
                "rows": rows,
                "status_choices": AttendanceRecord.Status.choices,
                "audit_entries": audit_entries,
            },
        )

    def post(self, request, pk):
        session = self.get_session(request, pk)
        reason = (request.POST.get("audit_reason") or "Authorized session update").strip()
        status_map = {}
        remarks_map = {}
        for key, val in request.POST.items():
            if key.startswith("status_"):
                status_map[key.replace("status_", "", 1)] = val
            elif key.startswith("remarks_"):
                remarks_map[key.replace("remarks_", "", 1)] = val

        save_session_attendance(
            session=session,
            status_by_student_id=status_map,
            remarks_by_student_id=remarks_map,
            actor=request.user,
            reason=reason,
            finalize=True,
            request=request,
        )
        messages.success(request, f"Updated attendance records for {session} (audit trail logged).")
        return redirect("attendance:session_edit", pk=session.pk)


class QRSessionStartView(RoleRequiredMixin, View):
    """Faculty / HOD / Admin launches a short-lived signed QR attendance session."""

    allowed_roles = ATTENDANCE_STAFF_ROLES
    template_name = "attendance/qr_start.html"

    def get(self, request):
        form = QRSessionCreateForm(initial={"date": date.today().isoformat(), "period_number": 1, "expiry_minutes": 5})
        _scope_session_form(form, request.user)
        return render(request, self.template_name, {"form": form})

    def post(self, request):
        form = QRSessionCreateForm(request.POST)
        _scope_session_form(form, request.user)
        if not form.is_valid():
            messages.error(request, "Please select valid QR session details.")
            return render(request, self.template_name, {"form": form}, status=400)

        data = form.cleaned_data
        section = data["section"]
        subject = data["subject"]
        if not scope_sections_queryset(request.user).filter(pk=section.pk).exists():
            raise PermissionDenied("You are not authorized to open a QR session for this section.")

        session = AttendanceSession.objects.filter(
            section=section,
            subject=subject,
            date=data["date"],
            period_number=data["period_number"],
        ).first()

        if session is not None and not can_edit_attendance_session(request.user, session):
            raise PermissionDenied("You do not own the existing session for this period.")

        if session is None:
            faculty_prof = _resolve_faculty_for_session(request.user, section, subject)
            if faculty_prof is None:
                messages.error(request, "No FacultyProfile found for this department.")
                return render(request, self.template_name, {"form": form}, status=400)
            session = AttendanceSession.objects.create(
                department=data["department"],
                academic_year=data["semester"].academic_year,
                semester=data["semester"],
                section=section,
                subject=subject,
                faculty=faculty_prof,
                date=data["date"],
                period_number=data["period_number"],
                topic=data.get("topic", ""),
                mode=AttendanceSession.Mode.QR,
                created_by=request.user,
            )

        token, expires_at = generate_qr_session_token(session, expiry_minutes=data["expiry_minutes"])
        session.mode = AttendanceSession.Mode.QR
        session.qr_token = token
        session.qr_expires_at = expires_at
        session.qr_is_active = True
        session.is_finalized = False
        session.save(update_fields=["mode", "qr_token", "qr_expires_at", "qr_is_active", "is_finalized", "updated_at"])

        messages.success(request, f"QR session active for {data['expiry_minutes']} minute(s).")
        return redirect("attendance:qr_live", pk=session.pk)


class QRSessionLiveView(RoleRequiredMixin, View):
    """Faculty live QR display, check-in monitor, manual fallback, and confirmation."""

    allowed_roles = ATTENDANCE_STAFF_ROLES
    template_name = "attendance/qr_live.html"

    def get(self, request, pk):
        session = get_object_or_404(
            AttendanceSession.objects.select_related("section", "subject", "department", "faculty__user"),
            pk=pk,
        )
        if not can_edit_attendance_session(request.user, session):
            raise PermissionDenied("You are not authorized to manage this QR session.")

        checkin_url = request.build_absolute_uri(f"{reverse('attendance:qr_scan')}?token={session.qr_token}")
        qr_svg = render_qr_svg(checkin_url) if session.qr_token else ""

        records_map = {str(r.student_id): r for r in AttendanceRecord.objects.filter(session=session)}
        enrolled = (
            StudentProfile.objects.filter(
                enrollments__section=session.section,
                enrollments__status=StudentEnrollment.Status.ENROLLED,
                is_archived=False,
            )
            .select_related("user")
            .order_by("register_number")
            .distinct()
        )
        roster_rows = []
        for stu in enrolled:
            rec = records_map.get(str(stu.pk))
            roster_rows.append({
                "student": stu,
                "record": rec,
                "status": rec.status if rec else AttendanceRecord.Status.ABSENT,
            })

        return render(
            request,
            self.template_name,
            {
                "session": session,
                "qr_svg": qr_svg,
                "checkin_url": checkin_url,
                "roster_rows": roster_rows,
                "checked_in_count": len(records_map),
                "total_enrolled": len(roster_rows),
                "is_expired": bool(session.qr_expires_at and timezone.now() > session.qr_expires_at),
                "status_choices": AttendanceRecord.Status.choices,
            },
        )

    def post(self, request, pk):
        """Faculty confirmation & manual fallback finalization."""
        session = get_object_or_404(AttendanceSession, pk=pk)
        if not can_edit_attendance_session(request.user, session):
            raise PermissionDenied("You are not authorized to finalize this QR session.")

        status_map = {
            key.replace("status_", "", 1): val
            for key, val in request.POST.items()
            if key.startswith("status_")
        }
        save_session_attendance(
            session=session,
            status_by_student_id=status_map,
            actor=request.user,
            reason="QR session confirmed & finalized by faculty",
            finalize=True,
            request=request,
        )
        messages.success(request, f"QR attendance session {session} confirmed and finalized.")
        return redirect("attendance:history")


class StudentQRScanView(RoleRequiredMixin, View):
    """Authenticated student QR check-in page (supports GET ?token=... and manual token POST)."""

    allowed_roles = (User.Role.STUDENT,)
    template_name = "attendance/qr_checkin.html"

    def get(self, request):
        token = request.GET.get("token", "").strip()
        session = None
        error = None
        if token:
            session, error = verify_qr_session_token(token)
        return render(request, self.template_name, {"token": token, "session": session, "error": error})

    def post(self, request):
        token = (request.POST.get("token") or "").strip()
        student = StudentProfile.objects.filter(user=request.user, is_archived=False).first()
        if student is None:
            raise PermissionDenied("No active StudentProfile is linked to your account.")

        session, error = verify_qr_session_token(token)
        if error:
            messages.error(request, error)
            return render(request, self.template_name, {"token": token, "session": None, "error": error}, status=400)

        record, checkin_error = process_qr_checkin(student, session, request.user)
        if checkin_error:
            status_code = 403 if "not actively enrolled" in checkin_error else 409
            messages.warning(request, checkin_error)
            return render(
                request,
                self.template_name,
                {"token": token, "session": session, "error": checkin_error},
                status=status_code,
            )

        messages.success(
            request,
            f"QR check-in recorded for {session.subject.code} (awaiting faculty confirmation).",
        )
        return redirect("attendance:student_dashboard")


class StudentAttendanceDashboardView(View):
    """Student & Parent attendance dashboard with circular progress, calendar, and trends."""

    template_name = "attendance/student_dashboard.html"

    def get(self, request, student_id=None):
        user = request.user
        wards = list(scope_students_queryset(user))
        if not wards:
            return render(request, self.template_name, {"student": None, "wards": []})

        if student_id:
            student = get_object_or_404(StudentProfile, pk=student_id)
            if not scope_students_queryset(user).filter(pk=student.pk).exists():
                raise PermissionDenied("You are not authorized to view this student's attendance.")
        else:
            student = wards[0]

        summary = compute_student_attendance_summary(student)

        # Monthly calendar grid
        month_param = request.GET.get("month", "").strip()
        today = date.today()
        try:
            year_i, month_i = (int(p) for p in month_param.split("-")) if month_param else (today.year, today.month)
            cal_start = date(year_i, month_i, 1)
        except (ValueError, TypeError):
            year_i, month_i = today.year, today.month
            cal_start = date(year_i, month_i, 1)

        _, days_in_month = py_calendar.monthrange(year_i, month_i)
        cal_end = date(year_i, month_i, days_in_month)

        month_records = AttendanceRecord.objects.filter(
            student=student,
            session__date__range=(cal_start, cal_end),
        ).select_related("session", "session__subject")
        by_day: dict[date, list[AttendanceRecord]] = {}
        for rec in month_records:
            by_day.setdefault(rec.session.date, []).append(rec)

        holidays = {
            ev.start_date: ev.title
            for ev in AcademicEvent.objects.filter(
                is_holiday=True,
                is_archived=False,
                start_date__lte=cal_end,
                end_date__gte=cal_start,
            )
        }

        cal_obj = py_calendar.Calendar(firstweekday=0)
        calendar_weeks = []
        for week in cal_obj.monthdatescalendar(year_i, month_i):
            week_cells = []
            for day_dt in week:
                day_recs = by_day.get(day_dt, [])
                day_status = None
                if day_recs:
                    statuses = {r.status for r in day_recs}
                    if AttendanceRecord.Status.ABSENT in statuses and AttendanceRecord.Status.PRESENT not in statuses:
                        day_status = "ABSENT"
                    elif AttendanceRecord.Status.ABSENT in statuses:
                        day_status = "MIXED"
                    elif AttendanceRecord.Status.ON_DUTY in statuses and AttendanceRecord.Status.PRESENT not in statuses:
                        day_status = "ON_DUTY"
                    else:
                        day_status = "PRESENT"
                week_cells.append({
                    "date": day_dt,
                    "in_month": day_dt.month == month_i,
                    "records": day_recs,
                    "status": day_status,
                    "holiday_title": holidays.get(day_dt, ""),
                })
            calendar_weeks.append(week_cells)

        # Charts
        subj_chart = {
            "type": "bar",
            "labels": [s["subject"].code for s in summary["subjects"]],
            "datasets": [{"label": "Attendance %", "data": [s["percentage_float"] for s in summary["subjects"]]}],
        }
        trend_chart = {
            "type": "line",
            "labels": summary["trend"]["labels"],
            "datasets": [{"label": "Cumulative Attendance %", "data": summary["trend"]["values"]}],
        }
        monthly_chart = {
            "type": "bar",
            "labels": [m["month_label"] for m in summary["monthly"]],
            "datasets": [{"label": "Monthly %", "data": [m["percentage_float"] for m in summary["monthly"]]}],
        }

        # Filterable record history
        hist_subj = request.GET.get("subject", "").strip()
        hist_status = request.GET.get("status", "").strip()
        history_records = summary["records"]
        if hist_subj:
            history_records = [r for r in history_records if str(r.session.subject_id) == hist_subj]
        if hist_status:
            history_records = [r for r in history_records if r.status == hist_status]

        overall = summary["overall"]
        circumference = 251.2
        dash_offset = round(circumference * (1.0 - (overall["percentage_float"] / 100.0)), 2)

        alerts = AttendanceAlertLog.objects.filter(student=student).select_related("subject")[:6]

        return render(
            request,
            self.template_name,
            {
                "student": student,
                "wards": wards,
                "summary": summary,
                "overall": overall,
                "dash_offset": dash_offset,
                "dash_circumference": circumference,
                "subj_chart": subj_chart,
                "trend_chart": trend_chart,
                "monthly_chart": monthly_chart,
                "calendar_weeks": calendar_weeks,
                "calendar_month_str": f"{year_i:04d}-{month_i:02d}",
                "calendar_month_label": cal_start.strftime("%B %Y"),
                "history_records": history_records[:40],
                "selected_subject": hist_subj,
                "selected_status": hist_status,
                "status_choices": AttendanceRecord.Status.choices,
                "alerts": alerts,
            },
        )


class SmartAttendanceCalculatorView(View):
    """Interactive Smart Attendance Calculator pre-populated from PostgreSQL stats."""

    template_name = "attendance/calculator.html"

    def get(self, request):
        cfg = get_attendance_settings()
        student = scope_students_queryset(request.user).first()
        summary = compute_student_attendance_summary(student, settings_obj=cfg) if student else None

        default_attended = summary["overall"]["attended"] if summary else 32
        default_total = summary["overall"]["total"] if summary else 44
        default_threshold = float(cfg.minimum_percentage)

        try:
            attended = int(request.GET.get("attended", default_attended))
            total = int(request.GET.get("total", default_total))
            threshold = float(request.GET.get("threshold", default_threshold))
        except (ValueError, TypeError):
            attended, total, threshold = default_attended, default_total, default_threshold

        result = calculate_attendance_metrics(
            attended=attended,
            total=total,
            threshold=threshold,
            warning_buffer=cfg.warning_buffer_percentage,
        )
        return render(
            request,
            self.template_name,
            {
                "student": student,
                "summary": summary,
                "calc_attended": attended,
                "calc_total": total,
                "calc_threshold": threshold,
                "result": result,
                "settings_cfg": cfg,
            },
        )


class AdminAttendanceDashboardView(RoleRequiredMixin, View):
    """Admin & HOD attendance analytics, department comparison, and subject-wise reports."""

    allowed_roles = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD)
    template_name = "attendance/admin_dashboard.html"

    def get(self, request):
        from django.db.models import Count

        user = request.user
        departments = list(scope_departments_queryset(user))
        subjects = list(scope_subjects_queryset(user))
        students = list(scope_students_queryset(user).select_related("department"))

        cfg = get_attendance_settings(get_hod_department(user) if user.role == User.Role.HOD else None)
        records_qs = AttendanceRecord.objects.filter(
            id__in=scope_attendance_records_queryset(user).values("id")
        )

        # Single SQL aggregation per dimension eliminates 80+ N+1 queries
        overall_counts = {
            row["status"]: row["cnt"]
            for row in records_qs.values("status").annotate(cnt=Count("id"))
        }
        buckets_all = _buckets_from_status_counts(overall_counts, cfg.on_duty_treatment)
        overall_metrics = calculate_attendance_metrics(
            attended=buckets_all["attended"],
            total=buckets_all["total_counted"],
            threshold=cfg.minimum_percentage,
            warning_buffer=cfg.warning_buffer_percentage,
        )

        dept_counts_map: dict = {}
        for row in records_qs.values("session__department_id", "status").annotate(cnt=Count("id")):
            dept_counts_map.setdefault(row["session__department_id"], {})[row["status"]] = row["cnt"]

        dept_rows = []
        for dept in departments:
            b = _buckets_from_status_counts(dept_counts_map.get(dept.pk, {}), cfg.on_duty_treatment)
            m = calculate_attendance_metrics(
                attended=b["attended"],
                total=b["total_counted"],
                threshold=cfg.minimum_percentage,
            )
            dept_rows.append({"department": dept, "metrics": m, "buckets": b})

        subj_counts_map: dict = {}
        for row in records_qs.values("session__subject_id", "status").annotate(cnt=Count("id")):
            subj_counts_map.setdefault(row["session__subject_id"], {})[row["status"]] = row["cnt"]
        sess_counts_map = {
            row["subject_id"]: row["cnt"]
            for row in AttendanceSession.objects.filter(subject__in=subjects)
            .values("subject_id")
            .annotate(cnt=Count("id"))
        }

        subject_rows = []
        for subj in subjects:
            b = _buckets_from_status_counts(subj_counts_map.get(subj.pk, {}), cfg.on_duty_treatment)
            m = calculate_attendance_metrics(
                attended=b["attended"],
                total=b["total_counted"],
                threshold=cfg.minimum_percentage,
            )
            subject_rows.append(
                {"subject": subj, "sessions": sess_counts_map.get(subj.pk, 0), "metrics": m, "buckets": b}
            )

        stu_counts_map: dict = {}
        for row in records_qs.values("student_id", "status").annotate(cnt=Count("id")):
            stu_counts_map.setdefault(row["student_id"], {})[row["status"]] = row["cnt"]

        shortage_count = 0
        for stu in students:
            b = _buckets_from_status_counts(stu_counts_map.get(stu.pk, {}), cfg.on_duty_treatment)
            if b["total_counted"] > 0:
                m = calculate_attendance_metrics(attended=b["attended"], total=b["total_counted"], threshold=cfg.minimum_percentage)
                if not m["is_eligible"]:
                    shortage_count += 1

        pending_corrections = scope_correction_requests_queryset(user).filter(
            approval_status=AttendanceCorrectionRequest.ApprovalStatus.PENDING
        ).count()

        dept_chart = {
            "type": "bar",
            "labels": [r["department"].code for r in dept_rows],
            "datasets": [{"label": "Attendance %", "data": [r["metrics"]["percentage_float"] for r in dept_rows]}],
        }
        status_chart = {
            "type": "doughnut",
            "labels": ["Present", "Approved On-Duty", "Absent"],
            "datasets": [{"label": "Records", "data": [buckets_all["present"], buckets_all["on_duty"], buckets_all["absent"]]}],
        }

        return render(
            request,
            self.template_name,
            {
                "overall_metrics": overall_metrics,
                "total_sessions": scope_attendance_sessions_queryset(user).count(),
                "shortage_count": shortage_count,
                "pending_corrections": pending_corrections,
                "dept_rows": dept_rows,
                "subject_rows": subject_rows,
                "dept_chart": dept_chart,
                "status_chart": status_chart,
                "cfg": cfg,
            },
        )


class ShortageReportView(RoleRequiredMixin, View):
    """Shortage student list with department/subject filtering and CSV/PDF export."""

    allowed_roles = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD, User.Role.FACULTY, User.Role.PLACEMENT_OFFICER)
    template_name = "attendance/shortage_report.html"

    def get(self, request):
        user = request.user
        dept_id = request.GET.get("department", "").strip()
        subj_id = request.GET.get("subject", "").strip()
        students = scope_students_queryset(user)
        if dept_id:
            students = students.filter(department_id=dept_id)

        subject_obj = Subject.objects.filter(pk=subj_id).first() if subj_id else None
        shortage_rows = compute_shortage_students_bulk(students, subject_obj=subject_obj)

        if request.GET.get("export") == "csv":
            return build_shortage_csv_response(shortage_rows)

        return render(
            request,
            self.template_name,
            {
                "shortage_rows": shortage_rows,
                "departments": scope_departments_queryset(user),
                "subjects": scope_subjects_queryset(user),
                "selected_department": dept_id,
                "selected_subject": subj_id,
            },
        )


class CreateCorrectionRequestView(RoleRequiredMixin, View):
    """Faculty or Student submits a correction request for a recorded AttendanceRecord."""

    allowed_roles = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD, User.Role.FACULTY, User.Role.STUDENT)
    template_name = "attendance/correction_form.html"

    def get_record(self, request, pk):
        rec = get_object_or_404(
            AttendanceRecord.objects.select_related("student__user", "session__subject", "session__section"),
            pk=pk,
        )
        if not scope_attendance_records_queryset(request.user).filter(pk=rec.pk).exists():
            raise PermissionDenied("You are not authorized to request a correction for this record.")
        return rec

    def get(self, request, pk):
        rec = self.get_record(request, pk)
        form = AttendanceCorrectionSubmitForm(initial={"requested_status": rec.status})
        return render(request, self.template_name, {"record": rec, "form": form})

    def post(self, request, pk):
        rec = self.get_record(request, pk)
        form = AttendanceCorrectionSubmitForm(request.POST)
        if not form.is_valid():
            return render(request, self.template_name, {"record": rec, "form": form}, status=400)

        new_status = form.cleaned_data["requested_status"]
        if new_status == rec.status:
            form.add_error("requested_status", "Select a status different from the current status.")
            return render(request, self.template_name, {"record": rec, "form": form}, status=400)

        AttendanceCorrectionRequest.objects.create(
            record=rec,
            requested_by=request.user,
            previous_status=rec.status,
            requested_status=new_status,
            reason=form.cleaned_data["reason"].strip(),
        )
        messages.success(request, "Attendance correction request submitted for HOD/Admin approval.")
        return redirect("attendance:corrections")


class CorrectionRequestsView(View):
    """View correction requests & audit history; HOD/Admin can approve or reject."""

    template_name = "attendance/corrections.html"

    def get(self, request):
        requests_qs = scope_correction_requests_queryset(request.user)
        status_filter = request.GET.get("status", "").strip()
        if status_filter:
            requests_qs = requests_qs.filter(approval_status=status_filter)

        can_review = request.user.is_institutional_admin or request.user.role == User.Role.HOD
        audits = AttendanceCorrectionAudit.objects.filter(
            record__in=scope_attendance_records_queryset(request.user)
        ).select_related("record__student", "record__session__subject", "changed_by")[:25]

        return render(
            request,
            self.template_name,
            {
                "correction_requests": requests_qs[:50],
                "can_review": can_review,
                "selected_status": status_filter,
                "approval_choices": AttendanceCorrectionRequest.ApprovalStatus.choices,
                "audits": audits,
            },
        )


class CorrectionReviewActionView(RoleRequiredMixin, View):
    """POST-only approval or rejection of an AttendanceCorrectionRequest by HOD/Admin."""

    allowed_roles = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD)
    http_method_names = ["post"]

    def post(self, request, pk):
        corr = get_object_or_404(
            AttendanceCorrectionRequest.objects.select_related("record__session__department"),
            pk=pk,
        )
        if request.user.role == User.Role.HOD and corr.record.session.department.hod_id != request.user.pk:
            raise PermissionDenied("HODs can only review correction requests for their own department.")
        if corr.approval_status != AttendanceCorrectionRequest.ApprovalStatus.PENDING:
            messages.warning(request, "This correction request has already been reviewed.")
            return redirect("attendance:corrections")

        decision = request.POST.get("decision", "reject")
        notes = request.POST.get("review_notes", "")
        review_correction_request(
            corr,
            reviewer=request.user,
            approve=(decision == "approve"),
            review_notes=notes,
            request=request,
        )
        messages.success(request, f"Correction request {'approved' if decision == 'approve' else 'rejected'}.")
        return redirect("attendance:corrections")


class AttendanceSettingsView(RoleRequiredMixin, View):
    """Configure minimum percentage, warning buffer, consecutive absences, and OD treatment."""

    allowed_roles = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD)
    template_name = "attendance/settings.html"

    def get(self, request):
        form = AttendanceSettingsForm()
        if request.user.role == User.Role.HOD:
            dept = get_hod_department(request.user)
            form.fields["department"].queryset = Department.objects.filter(pk=dept.pk) if dept else Department.objects.none()
            form.fields["department"].initial = dept
            form.fields["department"].empty_label = None
        configs = AttendanceSettings.objects.select_related("department", "updated_by")
        if request.user.role == User.Role.HOD:
            configs = configs.filter(Q(department__hod=request.user) | Q(department__isnull=True))
        return render(request, self.template_name, {"form": form, "configs": configs})

    def post(self, request):
        form = AttendanceSettingsForm(request.POST)
        if request.user.role == User.Role.HOD:
            dept = get_hod_department(request.user)
            form.fields["department"].queryset = Department.objects.filter(pk=dept.pk) if dept else Department.objects.none()
            form.fields["department"].empty_label = None
        if not form.is_valid():
            messages.error(request, "Please correct the highlighted attendance settings.")
            return render(request, self.template_name, {"form": form, "configs": AttendanceSettings.objects.all()}, status=400)

        data = form.cleaned_data
        target_dept = data.get("department")
        if request.user.role == User.Role.HOD:
            hod_dept = get_hod_department(request.user)
            if not hod_dept or target_dept != hod_dept:
                raise PermissionDenied("HODs can only configure settings for their own department.")

        cfg, _ = AttendanceSettings.objects.update_or_create(
            department=target_dept,
            defaults={
                "minimum_percentage": data["minimum_percentage"],
                "warning_buffer_percentage": data["warning_buffer_percentage"],
                "consecutive_absence_threshold": data["consecutive_absence_threshold"],
                "on_duty_treatment": data["on_duty_treatment"],
                "updated_by": request.user,
            },
        )
        messages.success(request, f"Saved {cfg}.")
        return redirect("attendance:settings")


class AttendanceExportView(RoleRequiredMixin, View):
    """Permission-protected CSV/PDF export of scoped attendance records."""

    allowed_roles = ATTENDANCE_STAFF_ROLES

    def get(self, request, fmt: str):
        qs = scope_attendance_records_queryset(request.user).order_by("-session__date", "student__register_number")
        dept_id = request.GET.get("department", "").strip()
        sec_id = request.GET.get("section", "").strip()
        subj_id = request.GET.get("subject", "").strip()
        if dept_id:
            qs = qs.filter(session__department_id=dept_id)
        if sec_id:
            qs = qs.filter(session__section_id=sec_id)
        if subj_id:
            qs = qs.filter(session__subject_id=subj_id)

        if fmt == "csv":
            return build_attendance_csv_response(qs)
        if fmt == "pdf":
            pdf_bytes = build_attendance_pdf_bytes(qs, exported_by=request.user)
            response = HttpResponse(pdf_bytes, content_type="application/pdf")
            response["Content-Disposition"] = 'attachment; filename="campus360_attendance_report.pdf"'
            return response
        return HttpResponse("Unsupported format", status=400)
