"""Role-scoped Student management, ID card, bulk CSV import, and CSV/PDF export views."""
import csv

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View
from django.views.generic import DetailView, ListView

from apps.academics.models import Department
from apps.accounts.models import AdminAuditLog, User
from apps.accounts.permissions import InstitutionalAdminRequiredMixin
from apps.accounts.scoping import (
    scope_assignments_queryset,
    scope_departments_queryset,
    scope_enrollments_queryset,
    scope_students_queryset,
)
from apps.accounts.services import record_admin_audit
from apps.students.forms import StudentCSVUploadForm, StudentCreateForm, StudentUpdateForm
from apps.students.models import StudentProfile
from apps.students.services import (
    CSV_TEMPLATE_HEADERS,
    build_student_id_card_pdf_bytes,
    build_students_csv_response,
    build_students_pdf_bytes,
    commit_student_csv_import,
    create_student_record,
    set_student_archive_state,
    update_student_record,
    validate_student_csv,
)

EXPORT_ALLOWED_ROLES = {
    User.Role.SUPER_ADMIN,
    User.Role.COLLEGE_ADMIN,
    User.Role.HOD,
    User.Role.FACULTY,
    User.Role.PLACEMENT_OFFICER,
}


def _filter_students_qs(request, base_qs):
    query = request.GET.get("q", "").strip()
    status = request.GET.get("status", "").strip()
    dept_id = request.GET.get("department", "").strip()
    semester = request.GET.get("semester", "").strip()
    sort = request.GET.get("sort", "register_number")
    direction = request.GET.get("dir", "asc")

    if query:
        base_qs = base_qs.filter(
            Q(register_number__icontains=query)
            | Q(roll_number__icontains=query)
            | Q(user__full_name__icontains=query)
            | Q(user__email__icontains=query)
        )
    if status:
        base_qs = base_qs.filter(academic_status=status)
    if dept_id:
        base_qs = base_qs.filter(department_id=dept_id)
    if semester:
        try:
            base_qs = base_qs.filter(current_semester_number=int(semester))
        except ValueError:
            pass

    sort_map = {
        "register_number": "register_number",
        "full_name": "user__full_name",
        "department": "department__code",
        "semester": "current_semester_number",
        "status": "academic_status",
    }
    order_field = sort_map.get(sort, "register_number")
    return base_qs.order_by(order_field if direction == "asc" else f"-{order_field}")


class StudentListView(ListView):
    """List students strictly scoped to the authenticated user's role with filters & actions."""

    model = StudentProfile
    template_name = "students/student_list.html"
    context_object_name = "students"
    paginate_by = 15

    def get_queryset(self):
        show_archived = self.request.GET.get("archived") == "1" and self.request.user.is_institutional_admin
        qs = scope_students_queryset(self.request.user, include_archived=show_archived)
        if show_archived:
            qs = qs.filter(is_archived=True)
        return _filter_students_qs(self.request, qs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["search_query"] = self.request.GET.get("q", "")
        ctx["selected_status"] = self.request.GET.get("status", "")
        ctx["selected_department"] = self.request.GET.get("department", "")
        ctx["selected_semester"] = self.request.GET.get("semester", "")
        ctx["show_archived"] = self.request.GET.get("archived") == "1" and self.request.user.is_institutional_admin
        ctx["current_sort"] = self.request.GET.get("sort", "register_number")
        ctx["current_dir"] = self.request.GET.get("dir", "asc")
        ctx["status_choices"] = StudentProfile.AcademicStatus.choices
        ctx["departments"] = scope_departments_queryset(self.request.user)
        ctx["semester_numbers"] = range(1, 9)
        ctx["can_export"] = self.request.user.is_superuser or self.request.user.role in EXPORT_ALLOWED_ROLES
        return ctx


class StudentCreateView(InstitutionalAdminRequiredMixin, View):
    """Admin-only Student creation form with optional photo, enrollment, and parent link."""

    template_name = "students/student_form.html"

    def get(self, request):
        form = StudentCreateForm()
        return render(request, self.template_name, {"form": form, "is_edit": False})

    def post(self, request):
        form = StudentCreateForm(request.POST, request.FILES)
        if not form.is_valid():
            messages.error(request, "Please review the highlighted student fields.")
            return render(request, self.template_name, {"form": form, "is_edit": False}, status=400)

        student, _ = create_student_record(form.cleaned_data, actor=request.user, request=request)
        messages.success(request, f"Student {student.register_number} ({student.user.full_name}) added successfully.")
        return redirect("students:detail", pk=student.pk)


class StudentDetailView(DetailView):
    """View a student's profile if permitted by strict RBAC scoping (403 otherwise)."""

    model = StudentProfile
    template_name = "students/student_detail.html"
    context_object_name = "student"

    def get_object(self, queryset=None):
        include_archived = self.request.user.is_institutional_admin
        student = get_object_or_404(
            StudentProfile.objects.select_related("user", "department", "course", "archived_by"),
            pk=self.kwargs["pk"],
        )
        if not scope_students_queryset(self.request.user, include_archived=include_archived).filter(pk=student.pk).exists():
            raise PermissionDenied("You are not authorized to access this student's record.")
        return student

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        student = self.object
        ctx["enrollments"] = scope_enrollments_queryset(self.request.user).filter(student=student)
        ctx["parents"] = student.parents.select_related("user").all()
        active_enrollment = ctx["enrollments"].filter(status="ENROLLED").first()
        ctx["active_enrollment"] = active_enrollment
        ctx["section_assignments"] = (
            scope_assignments_queryset(self.request.user).filter(section=active_enrollment.section)
            if active_enrollment
            else []
        )
        return ctx


class StudentUpdateView(InstitutionalAdminRequiredMixin, View):
    """Admin-only student update form supporting photo upload and section assignment."""

    template_name = "students/student_form.html"

    def get_student(self, pk):
        return get_object_or_404(
            StudentProfile.objects.select_related("user", "department", "course"),
            pk=pk,
        )

    def get(self, request, pk):
        student = self.get_student(pk)
        active_enrollment = student.enrollments.filter(status="ENROLLED").select_related("section").first()
        form = StudentUpdateForm(
            student=student,
            initial={
                "full_name": student.user.full_name,
                "phone_number": student.user.phone_number,
                "register_number": student.register_number,
                "roll_number": student.roll_number,
                "department": student.department,
                "course": student.course,
                "admission_year": student.admission_year,
                "admission_date": student.admission_date,
                "admission_type": student.admission_type,
                "current_semester_number": student.current_semester_number,
                "academic_status": student.academic_status,
                "is_placement_eligible": student.is_placement_eligible,
                "date_of_birth": student.date_of_birth,
                "gender": student.gender,
                "blood_group": student.blood_group,
                "guardian_phone": student.guardian_phone,
                "address": student.address,
                "section": active_enrollment.section if active_enrollment else None,
            },
        )
        return render(request, self.template_name, {"form": form, "student": student, "is_edit": True})

    def post(self, request, pk):
        student = self.get_student(pk)
        form = StudentUpdateForm(request.POST, request.FILES, student=student)
        if not form.is_valid():
            messages.error(request, "Please correct the highlighted student fields.")
            return render(
                request,
                self.template_name,
                {"form": form, "student": student, "is_edit": True},
                status=400,
            )
        update_student_record(student, form.cleaned_data, actor=request.user, request=request)
        messages.success(request, f"Updated profile for {student.register_number}.")
        return redirect("students:detail", pk=student.pk)


class StudentArchiveToggleView(InstitutionalAdminRequiredMixin, View):
    """POST-only soft archival / restoration for StudentProfile."""

    http_method_names = ["post"]

    def post(self, request, pk):
        student = get_object_or_404(StudentProfile.objects.select_related("user"), pk=pk)
        archive_target = not student.is_archived
        set_student_archive_state(student, archive=archive_target, actor=request.user, request=request)
        label = "archived" if archive_target else "restored"
        messages.success(request, f"Student {student.register_number} has been {label}.")
        return redirect("students:list")


class StudentIDCardView(DetailView):
    """Printable Digital Student ID Card enforcing strict RBAC ownership."""

    model = StudentProfile
    template_name = "students/id_card.html"
    context_object_name = "student"

    def get_object(self, queryset=None):
        student = get_object_or_404(
            StudentProfile.objects.select_related("user", "department", "course"),
            pk=self.kwargs["pk"],
        )
        if not scope_students_queryset(
            self.request.user, include_archived=self.request.user.is_institutional_admin
        ).filter(pk=student.pk).exists():
            raise PermissionDenied("You are not authorized to view this student's ID card.")
        return student

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["active_enrollment"] = self.object.enrollments.filter(status="ENROLLED").select_related("section").first()
        return ctx


class StudentIDCardPDFView(View):
    """Downloadable PDF Digital Student ID Card protected by RBAC scoping."""

    def get(self, request, pk):
        student = get_object_or_404(
            StudentProfile.objects.select_related("user", "department", "course"),
            pk=pk,
        )
        if not scope_students_queryset(
            request.user, include_archived=request.user.is_institutional_admin
        ).filter(pk=student.pk).exists():
            raise PermissionDenied("You are not authorized to download this student's ID card.")

        active_enr = student.enrollments.filter(status="ENROLLED").select_related("section").first()
        section_name = active_enr.section.name if active_enr else "Unassigned"
        pdf_bytes = build_student_id_card_pdf_bytes(student, active_section=section_name)
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{student.register_number}_id_card.pdf"'
        return response


class StudentBulkImportView(InstitutionalAdminRequiredMixin, View):
    """Two-step transactional CSV bulk import with row-level preview validation."""

    template_name = "students/student_import.html"
    SESSION_KEY = "campus360_student_csv_preview"

    def get(self, request):
        form = StudentCSVUploadForm()
        return render(request, self.template_name, {"form": form, "preview": None})

    def post(self, request):
        step = request.POST.get("step", "preview")
        if step == "commit":
            payloads = request.session.get(self.SESSION_KEY)
            if not payloads:
                messages.error(request, "No validated CSV import preview found. Please upload your CSV again.")
                return redirect("students:import")
            try:
                created_count = commit_student_csv_import(payloads, actor=request.user, request=request)
            except ValidationError as exc:
                messages.error(request, f"Import rolled back: {exc}")
                return redirect("students:import")
            request.session.pop(self.SESSION_KEY, None)
            messages.success(request, f"Successfully imported {created_count} student records.")
            return redirect("students:list")

        form = StudentCSVUploadForm(request.POST, request.FILES)
        if not form.is_valid():
            return render(request, self.template_name, {"form": form, "preview": None}, status=400)

        preview = validate_student_csv(form.cleaned_data["csv_file"].read())
        if preview["error_count"] == 0 and preview["valid_count"] > 0:
            request.session[self.SESSION_KEY] = preview["valid_payloads"]
        else:
            request.session.pop(self.SESSION_KEY, None)
        return render(request, self.template_name, {"form": form, "preview": preview})


class StudentImportTemplateView(InstitutionalAdminRequiredMixin, View):
    """Download sample CSV template for student bulk import."""

    def get(self, request):
        response = HttpResponse(content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = 'attachment; filename="campus360_student_import_template.csv"'
        writer = csv.writer(response)
        writer.writerow(CSV_TEMPLATE_HEADERS)
        writer.writerow([
            "new.student@campus360.edu",
            "Priya Natarajan",
            "26IT105",
            "IT05",
            "IT",
            "BTECH-IT",
            "2026",
            "1",
            "",
            "+91-9840030001",
            "+91-9840030002",
            "2008-05-14",
            "Female",
            "O+",
            "REGULAR",
            "parent.priya@campus360.edu",
            "Natarajan K",
        ])
        return response


class StudentExportCSVView(View):
    """Permission-protected scoped CSV export."""

    def get(self, request):
        if not (request.user.is_superuser or request.user.role in EXPORT_ALLOWED_ROLES):
            raise PermissionDenied("Your role is not permitted to export student rosters.")
        qs = _filter_students_qs(request, scope_students_queryset(request.user))
        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.EXPORT,
            target_model="StudentProfile",
            summary=f"Exported {qs.count()} student records to CSV",
        )
        return build_students_csv_response(qs)


class StudentExportPDFView(View):
    """Permission-protected scoped PDF roster export."""

    def get(self, request):
        if not (request.user.is_superuser or request.user.role in EXPORT_ALLOWED_ROLES):
            raise PermissionDenied("Your role is not permitted to export student rosters.")
        qs = _filter_students_qs(request, scope_students_queryset(request.user))
        pdf_bytes = build_students_pdf_bytes(qs, exported_by=request.user)
        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.EXPORT,
            target_model="StudentProfile",
            summary=f"Exported {qs.count()} student records to PDF",
        )
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = 'attachment; filename="campus360_students_roster.pdf"'
        return response
