"""Role-scoped views for Examinations, Marks Entry, Bulk CSV, Approval Workflow, GPA/CGPA, and PDF Reports."""
import csv
import json
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View
from django.views.generic import ListView, TemplateView

from apps.academics.models import Department
from apps.accounts.models import AdminAuditLog, User
from apps.accounts.permissions import RoleRequiredMixin
from apps.accounts.scoping import get_faculty_profile, get_hod_department, scope_departments_queryset, scope_students_queryset
from apps.accounts.services import record_admin_audit
from apps.analytics.academic_analytics import build_smart_academic_analytics
from apps.examinations.forms import (
    BulkMarksCSVUploadForm,
    ExaminationCreateForm,
    GradeScaleBandForm,
    GradingSchemeForm,
)
from apps.examinations.grading import (
    calculate_custom_cgpa,
    compute_credit_gpa,
    compute_student_academic_performance,
    get_effective_grading_scheme,
)
from apps.examinations.models import Examination, GradeScaleBand, GradingScheme, StudentMark
from apps.examinations.services import (
    build_department_exam_pdf_bytes,
    build_exam_marks_csv_response,
    build_hod_department_performance,
    build_student_marksheet_pdf_bytes,
    can_approve_examination,
    can_edit_examination_marks,
    can_manage_examination,
    parse_and_validate_marks_csv,
    save_exam_marks,
    scope_examinations_queryset,
    transition_exam_status,
)
from apps.students.models import StudentEnrollment, StudentProfile

STAFF_EXAM_ROLES = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD, User.Role.FACULTY)


def _resolve_target_student(user: User, student_id: str | None = None) -> tuple[StudentProfile | None, list[StudentProfile]]:
    scoped = list(scope_students_queryset(user).select_related("user", "department", "course"))
    if student_id:
        match = next((s for s in scoped if str(s.pk) == str(student_id)), None)
        if match is None:
            raise PermissionDenied("You are not authorized to access this student's academic records.")
        return match, scoped
    return (scoped[0] if scoped else None), scoped


class ExaminationIndexView(View):
    """Redirect authenticated users to their primary examination workspace."""

    def get(self, request):
        if request.user.is_institutional_admin or request.user.role == User.Role.HOD:
            return redirect("examinations:hod_dashboard")
        if request.user.role == User.Role.FACULTY:
            return redirect("examinations:list")
        if request.user.role in {User.Role.STUDENT, User.Role.PARENT}:
            return redirect("examinations:student_results")
        return redirect("examinations:timetable")


class ExaminationListView(RoleRequiredMixin, ListView):
    """Filterable examination register list for Faculty, HOD, and Institutional Admins."""

    allowed_roles = STAFF_EXAM_ROLES
    model = Examination
    template_name = "examinations/exam_list.html"
    context_object_name = "examinations"
    paginate_by = 15

    def get_queryset(self):
        qs = scope_examinations_queryset(self.request.user)
        status_f = self.request.GET.get("status", "").strip()
        type_f = self.request.GET.get("exam_type", "").strip()
        dept_f = self.request.GET.get("department", "").strip()
        q = self.request.GET.get("q", "").strip()
        if status_f:
            qs = qs.filter(result_status=status_f)
        if type_f:
            qs = qs.filter(exam_type=type_f)
        if dept_f:
            qs = qs.filter(department_id=dept_f)
        if q:
            qs = qs.filter(title__icontains=q) | qs.filter(subject__code__icontains=q)
        return qs.distinct().order_by("-exam_date", "subject__code")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["status_choices"] = Examination.ResultStatus.choices
        ctx["type_choices"] = Examination.ExamType.choices
        ctx["departments"] = scope_departments_queryset(self.request.user)
        ctx["selected_status"] = self.request.GET.get("status", "")
        ctx["selected_type"] = self.request.GET.get("exam_type", "")
        ctx["selected_department"] = self.request.GET.get("department", "")
        ctx["search_query"] = self.request.GET.get("q", "")
        return ctx


class ExaminationCreateView(RoleRequiredMixin, View):
    """Create a new internal or semester examination with marks validation."""

    allowed_roles = STAFF_EXAM_ROLES
    template_name = "examinations/exam_form.html"

    def get(self, request):
        form = ExaminationCreateForm(user=request.user)
        return render(request, self.template_name, {"form": form})

    def post(self, request):
        form = ExaminationCreateForm(request.POST, user=request.user)
        if not form.is_valid():
            return render(request, self.template_name, {"form": form}, status=400)

        exam = form.save(commit=False)
        exam.created_by = request.user
        fac = get_faculty_profile(request.user)
        if fac is not None:
            exam.faculty = fac
        elif exam.section.faculty_assignments.filter(subject=exam.subject, is_active=True).exists():
            exam.faculty = exam.section.faculty_assignments.filter(subject=exam.subject, is_active=True).first().faculty
        if request.user.role == User.Role.HOD:
            dept = get_hod_department(request.user)
            if dept and exam.department_id != dept.pk:
                raise PermissionDenied("HODs can only create examinations within their department.")
        elif request.user.role == User.Role.FACULTY and not can_manage_examination(request.user, exam):
            raise PermissionDenied("You can only create examinations for your assigned sections and subjects.")

        exam.save()
        from apps.notifications.models import Notification
        from apps.notifications.services import create_user_notification
        from apps.students.models import StudentEnrollment

        exam_url = reverse("examinations:student_results")
        for enr in StudentEnrollment.objects.filter(
            section=exam.section, status=StudentEnrollment.Status.ENROLLED
        ).select_related("student__user"):
            create_user_notification(
                recipient=enr.student.user,
                title=f"Exam Scheduled: {exam.subject.code} — {exam.title}",
                message=f"Exam Date: {exam.exam_date:%d %b %Y}. Max Marks: {exam.max_marks}.",
                notification_type=Notification.NotificationType.ACADEMIC,
                event_type=Notification.EventType.EXAM_ANNOUNCEMENT,
                event_key=f"exam_ann:{exam.pk}:{enr.student_id}",
                link_url=exam_url,
            )
        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.CREATE,
            target_model="Examination",
            target_id=str(exam.pk),
            summary=f"Created examination {exam.title} ({exam.subject.code} / {exam.section.name})",
        )
        messages.success(request, f"Created examination '{exam.title}'. Enter student marks below.")
        return redirect("examinations:detail", pk=exam.pk)


class ExaminationDetailView(RoleRequiredMixin, View):
    """Marks entry, editing (when editable), workflow transition controls, and audit history."""

    allowed_roles = STAFF_EXAM_ROLES
    template_name = "examinations/exam_detail.html"

    def _get_authorized_exam(self, request, pk):
        exam = get_object_or_404(
            Examination.objects.select_related(
                "department", "semester", "section", "subject", "faculty__user", "submitted_by", "approved_by", "published_by"
            ),
            pk=pk,
            is_archived=False,
        )
        if not can_manage_examination(request.user, exam):
            raise PermissionDenied("You are not authorized to access this examination.")
        return exam

    def _build_context(self, request, exam):
        enrolled = list(
            StudentProfile.objects.filter(
                enrollments__section=exam.section,
                enrollments__status=StudentEnrollment.Status.ENROLLED,
                is_archived=False,
            )
            .select_related("user")
            .order_by("register_number")
            .distinct()
        )
        existing_marks = {str(m.student_id): m for m in exam.marks.select_related("student__user")}
        roster = []
        for stu in enrolled:
            mark_obj = existing_marks.get(str(stu.pk))
            roster.append({"student": stu, "mark": mark_obj})

        return {
            "exam": exam,
            "roster": roster,
            "can_edit_marks": can_edit_examination_marks(request.user, exam),
            "can_approve": can_approve_examination(request.user, exam),
            "can_manage": can_manage_examination(request.user, exam),
            "audit_logs": exam.audit_logs.select_related("changed_by", "student_mark__student")[:25],
            "scheme": get_effective_grading_scheme(exam.department),
        }

    def get(self, request, pk):
        exam = self._get_authorized_exam(request, pk)
        return render(request, self.template_name, self._build_context(request, exam))

    def post(self, request, pk):
        exam = self._get_authorized_exam(request, pk)
        if not can_edit_examination_marks(request.user, exam):
            raise PermissionDenied("Marks cannot be modified in the current result workflow state.")

        enrolled = StudentProfile.objects.filter(
            enrollments__section=exam.section,
            enrollments__status=StudentEnrollment.Status.ENROLLED,
            is_archived=False,
        ).distinct()

        payload = {}
        for stu in enrolled:
            sid = str(stu.pk)
            is_abs = request.POST.get(f"absent_{sid}") == "on"
            marks_raw = (request.POST.get(f"marks_{sid}") or "").strip()
            remarks = (request.POST.get(f"remarks_{sid}") or "").strip()
            if is_abs or marks_raw != "":
                payload[sid] = {
                    "is_absent": is_abs,
                    "marks_obtained": marks_raw,
                    "remarks": remarks,
                }

        try:
            count = save_exam_marks(exam=exam, marks_payload=payload, actor=request.user, request=request)
            messages.success(request, f"Saved draft marks for {count} student(s).")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
            return render(request, self.template_name, self._build_context(request, exam), status=400)

        return redirect("examinations:detail", pk=exam.pk)


class ExaminationBulkCSVView(RoleRequiredMixin, View):
    """Two-step preview and transactional commit for bulk CSV marks upload."""

    allowed_roles = STAFF_EXAM_ROLES
    template_name = "examinations/bulk_csv.html"

    def _get_exam(self, request, pk):
        exam = get_object_or_404(Examination, pk=pk, is_archived=False)
        if not can_edit_examination_marks(request.user, exam):
            raise PermissionDenied("You cannot bulk upload marks for this examination in its current state.")
        return exam

    def get(self, request, pk):
        exam = self._get_exam(request, pk)
        if request.GET.get("template") == "1":
            resp = HttpResponse(content_type="text/csv; charset=utf-8")
            resp["Content-Disposition"] = f'attachment; filename="marks_template_{exam.subject.code}.csv"'
            writer = csv.writer(resp)
            writer.writerow(["register_number", "marks_obtained", "is_absent", "remarks"])
            for enr in StudentEnrollment.objects.filter(
                section=exam.section, status=StudentEnrollment.Status.ENROLLED, student__is_archived=False
            ).select_related("student"):
                writer.writerow([enr.student.register_number, "", "false", ""])
            return resp
        return render(request, self.template_name, {"exam": exam, "form": BulkMarksCSVUploadForm()})

    def post(self, request, pk):
        exam = self._get_exam(request, pk)
        if request.POST.get("confirm_commit") == "1":
            raw_json = request.POST.get("staged_rows", "[]")
            try:
                staged = json.loads(raw_json)
            except json.JSONDecodeError:
                messages.error(request, "Invalid staged preview payload.")
                return redirect("examinations:bulk_csv", pk=exam.pk)

            payload = {
                row["student_id"]: {
                    "marks_obtained": row["marks_obtained"],
                    "is_absent": row["is_absent"],
                    "remarks": row["remarks"],
                }
                for row in staged
            }
            try:
                count = save_exam_marks(
                    exam=exam,
                    marks_payload=payload,
                    actor=request.user,
                    action_label="BULK_CSV_UPLOAD",
                    request=request,
                )
                messages.success(request, f"Bulk uploaded marks for {count} student(s).")
                return redirect("examinations:detail", pk=exam.pk)
            except ValidationError as exc:
                messages.error(request, "; ".join(exc.messages))
                return redirect("examinations:bulk_csv", pk=exam.pk)

        form = BulkMarksCSVUploadForm(request.POST, request.FILES)
        if not form.is_valid():
            return render(request, self.template_name, {"exam": exam, "form": form}, status=400)

        parsed = parse_and_validate_marks_csv(exam, form.cleaned_data["csv_file"].read())
        staged_rows = [
            {
                "student_id": str(r["student"].pk),
                "register_number": r["student"].register_number,
                "full_name": r["student"].user.full_name,
                "marks_obtained": "" if r["is_absent"] else str(r["marks_obtained"]),
                "is_absent": r["is_absent"],
                "remarks": r["remarks"],
            }
            for r in parsed["rows"]
        ]
        return render(
            request,
            self.template_name,
            {
                "exam": exam,
                "form": form,
                "preview_rows": staged_rows,
                "preview_errors": parsed["errors"],
                "staged_json": json.dumps(staged_rows),
            },
        )


class ExaminationWorkflowActionView(RoleRequiredMixin, View):
    """Handle submit, approve, reject-to-draft, and publish workflow transitions."""

    allowed_roles = STAFF_EXAM_ROLES

    def post(self, request, pk):
        exam = get_object_or_404(Examination, pk=pk, is_archived=False)
        action = (request.POST.get("action") or "").strip().lower()
        notes = (request.POST.get("review_notes") or "").strip()
        target_map = {
            "submit": Examination.ResultStatus.SUBMITTED,
            "approve": Examination.ResultStatus.APPROVED,
            "reject": Examination.ResultStatus.DRAFT,
            "publish": Examination.ResultStatus.PUBLISHED,
        }
        target_status = target_map.get(action)
        if not target_status:
            messages.error(request, "Invalid workflow action.")
            return redirect("examinations:detail", pk=exam.pk)

        try:
            transition_exam_status(
                exam=exam,
                target_status=target_status,
                actor=request.user,
                review_notes=notes,
                request=request,
            )
            messages.success(request, f"Examination status updated to {exam.get_result_status_display()}.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        return redirect("examinations:detail", pk=exam.pk)


class ExaminationExportCSVView(RoleRequiredMixin, View):
    """Export an examination register as CSV for authorized staff."""

    allowed_roles = STAFF_EXAM_ROLES

    def get(self, request, pk):
        exam = get_object_or_404(Examination, pk=pk, is_archived=False)
        if not can_manage_examination(request.user, exam):
            raise PermissionDenied("You are not authorized to export marks for this examination.")
        return build_exam_marks_csv_response(exam)


class ExaminationTimetableView(ListView):
    """Role-scoped Examination Timetable (displays schedule only; never exposes unpublished marks)."""

    model = Examination
    template_name = "examinations/timetable.html"
    context_object_name = "exams"

    def get_queryset(self):
        return scope_examinations_queryset(self.request.user).order_by("exam_date", "start_time", "subject__code")


class StudentResultsView(View):
    """Student/Parent academic results portal displaying ONLY published results, grade distribution, and history."""

    template_name = "examinations/student_results.html"

    def get(self, request, student_id=None):
        if request.user.role == User.Role.FACULTY and student_id is None:
            return redirect("examinations:list")
        student, scoped_students = _resolve_target_student(request.user, student_id=student_id)
        if student is None:
            return render(request, self.template_name, {"student": None, "scoped_students": []})

        # Strictly enforce published-only visibility!
        perf = compute_student_academic_performance(student, include_unpublished=False)
        smart = build_smart_academic_analytics(request.user, student_id=str(student.pk))
        grade_chart_spec = {
            "type": "doughnut",
            "labels": [g["grade"] for g in perf["grade_distribution"]],
            "datasets": [{"label": "Grades", "data": [g["count"] for g in perf["grade_distribution"]]}],
        }
        sgpa_chart_spec = {
            "type": "line",
            "labels": [f"Sem {s['semester_number']}" for s in perf["semester_summaries"]],
            "datasets": [{"label": "SGPA", "data": [float(s["sgpa"]) for s in perf["semester_summaries"]]}],
        }
        att_marks_chart_spec = {
            "type": "bar",
            "labels": [x["label"] for x in smart["attendance_vs_marks"]],
            "datasets": [
                {"label": "Attendance %", "data": [x["attendance_pct"] for x in smart["attendance_vs_marks"]]},
                {"label": "Marks %", "data": [x["marks_pct"] for x in smart["attendance_vs_marks"]]},
            ],
        }
        return render(
            request,
            self.template_name,
            {
                "student": student,
                "scoped_students": scoped_students,
                "perf": perf,
                "smart": smart,
                "grade_chart_spec": grade_chart_spec,
                "sgpa_chart_spec": sgpa_chart_spec,
                "att_marks_chart_spec": att_marks_chart_spec,
            },
        )


class GPACalculatorView(View):
    """Interactive Credit-Based GPA & CGPA Calculator supporting configurable university grading schemes."""

    template_name = "examinations/gpa_calculator.html"

    def get(self, request):
        schemes = list(GradingScheme.objects.filter(is_active=True).prefetch_related("bands"))
        selected_scheme_id = request.GET.get("scheme", "")
        active_scheme = (
            next((s for s in schemes if str(s.pk) == selected_scheme_id), None)
            or get_effective_grading_scheme(None)
        )
        bands = list(active_scheme.bands.all().order_by("display_order", "-min_percentage"))

        student, _ = _resolve_target_student(request.user) if request.user.role in {User.Role.STUDENT, User.Role.PARENT} else (None, [])
        perf = compute_student_academic_performance(student, include_unpublished=False) if student else None

        # Parse dynamic GPA subject rows from query params if submitted
        gpa_rows = []
        raw_credits = request.GET.getlist("credits")
        raw_grades = request.GET.getlist("grade")
        if raw_credits and raw_grades:
            gp_lookup = {b.letter_grade: (b.grade_point, b.is_pass) for b in bands}
            for c_str, g_str in zip(raw_credits, raw_grades):
                try:
                    c_dec = Decimal(c_str)
                except (InvalidOperation, ValueError):
                    c_dec = Decimal("0.0")
                gp, is_p = gp_lookup.get(g_str, (Decimal("0.00"), False))
                gpa_rows.append({"credits": c_dec, "grade": g_str, "grade_point": gp, "is_pass": is_p})
        elif perf and perf["semester_summaries"]:
            latest_sem = perf["semester_summaries"][-1]
            for m in latest_sem["marks"]:
                gpa_rows.append(
                    {
                        "subject": f"{m.examination.subject.code} — {m.examination.subject.name}",
                        "credits": m.examination.subject.credits,
                        "grade": m.letter_grade,
                        "grade_point": m.grade_point,
                        "is_pass": m.is_pass,
                    }
                )
        else:
            default_gp = bands[0].grade_point if bands else Decimal("10.00")
            default_lg = bands[0].letter_grade if bands else "O"
            gpa_rows = [
                {"subject": "Core Subject 1", "credits": Decimal("4.0"), "grade": default_lg, "grade_point": default_gp, "is_pass": True},
                {"subject": "Core Subject 2", "credits": Decimal("3.0"), "grade": default_lg, "grade_point": default_gp, "is_pass": True},
                {"subject": "Laboratory 1", "credits": Decimal("2.0"), "grade": default_lg, "grade_point": default_gp, "is_pass": True},
            ]

        gpa_result = compute_credit_gpa(gpa_rows)

        # Parse dynamic CGPA semester rows
        sem_credits = request.GET.getlist("sem_credits")
        sem_sgpas = request.GET.getlist("sem_sgpa")
        cgpa_rows = []
        if sem_credits and sem_sgpas:
            for sc_str, sg_str in zip(sem_credits, sem_sgpas):
                try:
                    cgpa_rows.append({"credits": Decimal(sc_str), "sgpa": Decimal(sg_str)})
                except (InvalidOperation, ValueError):
                    continue
        elif perf and perf["semester_summaries"]:
            for idx, s in enumerate(perf["semester_summaries"], start=1):
                cgpa_rows.append({"label": f"Semester {s['semester_number']}", "credits": s["total_credits"], "sgpa": s["sgpa"]})
        else:
            cgpa_rows = [
                {"label": "Semester 1", "credits": Decimal("20.0"), "sgpa": Decimal("8.25")},
                {"label": "Semester 2", "credits": Decimal("22.0"), "sgpa": gpa_result["gpa"]},
            ]
        cgpa_result = calculate_custom_cgpa(cgpa_rows)

        return render(
            request,
            self.template_name,
            {
                "schemes": schemes,
                "active_scheme": active_scheme,
                "bands": bands,
                "gpa_rows": gpa_rows,
                "gpa_result": gpa_result,
                "cgpa_rows": cgpa_rows,
                "cgpa_result": cgpa_result,
                "perf": perf,
            },
        )


class StudentMarksheetPDFView(View):
    """Download official PDF Marksheet containing ONLY published examination results."""

    def get(self, request, student_id=None):
        if request.user.role == User.Role.PLACEMENT_OFFICER:
            raise PermissionDenied("Placement officers cannot download personal student marksheets.")
        student, _ = _resolve_target_student(request.user, student_id=student_id)
        if student is None:
            raise PermissionDenied("No student record found in scope.")

        pdf_bytes = build_student_marksheet_pdf_bytes(student)
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="marksheet_{student.register_number}.pdf"'
        return response


class HODExaminationDashboardView(RoleRequiredMixin, TemplateView):
    """HOD & Institutional Admin result verification, department pass %, and support alerts."""

    allowed_roles = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD)
    template_name = "examinations/hod_dashboard.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        departments = scope_departments_queryset(self.request.user)
        dept = None
        if self.request.user.role == User.Role.HOD:
            dept = get_hod_department(self.request.user)
        else:
            dept_id = self.request.GET.get("department", "").strip()
            if dept_id:
                dept = departments.filter(pk=dept_id).first()

        hod_data = build_hod_department_performance(self.request.user, dept)
        ctx.update(hod_data)
        ctx["departments"] = departments
        ctx["selected_department"] = dept
        ctx["subject_perf_chart"] = {
            "type": "bar",
            "labels": [r["subject"].code for r in hod_data["subject_performance"]],
            "datasets": [
                {"label": "Average %", "data": [float(r["average_percentage"]) for r in hod_data["subject_performance"]]},
                {"label": "Pass Rate %", "data": [float(r["pass_percentage"]) for r in hod_data["subject_performance"]]},
            ],
        }
        return ctx


class HODPerformanceReportPDFView(RoleRequiredMixin, View):
    """Download PDF academic performance report for HOD or Institutional Admin."""

    allowed_roles = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD)

    def get(self, request):
        dept = get_hod_department(request.user) if request.user.role == User.Role.HOD else None
        dept_id = request.GET.get("department", "").strip()
        if dept is None and dept_id:
            dept = Department.objects.filter(pk=dept_id).first()
        pdf_bytes = build_department_exam_pdf_bytes(request.user, dept)
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="department_academic_report.pdf"'
        return response


class GradingSchemeConfigView(RoleRequiredMixin, View):
    """Configure university grading schemes and percentage-to-grade-point bands."""

    allowed_roles = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD)
    template_name = "examinations/grading_schemes.html"

    def get(self, request):
        schemes = GradingScheme.objects.prefetch_related("bands").select_related("department").all()
        return render(
            request,
            self.template_name,
            {
                "schemes": schemes,
                "scheme_form": GradingSchemeForm(),
                "band_form": GradeScaleBandForm(),
            },
        )

    def post(self, request):
        form_kind = request.POST.get("form_kind")
        if form_kind == "band":
            scheme = get_object_or_404(GradingScheme, pk=request.POST.get("scheme_id"))
            if request.user.role == User.Role.HOD:
                hod_dept = get_hod_department(request.user)
                if scheme.department_id != getattr(hod_dept, "pk", None):
                    raise PermissionDenied("HODs can only modify their own department's grading scheme.")
            band_form = GradeScaleBandForm(request.POST)
            if band_form.is_valid():
                band = band_form.save(commit=False)
                band.scheme = scheme
                band.save()
                messages.success(request, f"Added grade band {band.letter_grade} to {scheme.name}.")
            else:
                messages.error(request, "Invalid grade band parameters.")
            return redirect("examinations:grading_schemes")

        scheme_form = GradingSchemeForm(request.POST)
        if scheme_form.is_valid():
            scheme = scheme_form.save(commit=False)
            if request.user.role == User.Role.HOD:
                hod_dept = get_hod_department(request.user)
                if not hod_dept or scheme.department_id != hod_dept.pk:
                    raise PermissionDenied("HODs can only configure a grading scheme for their own department.")
            scheme.save()
            messages.success(request, f"Created grading scheme '{scheme.name}'.")
        else:
            messages.error(request, "Please check grading scheme fields (only one scheme per department).")
        return redirect("examinations:grading_schemes")
