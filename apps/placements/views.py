"""Role-scoped views for Training & Placement Cell, Student Portal, Eligibility Screening & Reports."""
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.dateparse import parse_datetime
from django.views import View
from django.views.generic import TemplateView

from apps.accounts.models import User
from apps.accounts.permissions import RoleRequiredMixin
from apps.accounts.scoping import get_hod_department
from apps.assignments.services import build_private_file_response
from apps.placements.analytics import build_placement_analytics
from apps.placements.eligibility import evaluate_student_eligibility
from apps.placements.forms import CompanyForm, PlacementDriveForm, StudentPlacementProfileForm
from apps.placements.models import (
    Company,
    PlacementApplication,
    PlacementDrive,
    StudentPlacementProfile,
)
from apps.placements.services import (
    apply_to_placement_drive,
    build_placement_csv_response,
    build_placement_report_pdf_bytes,
    update_placement_application_stage,
)
from apps.students.models import StudentProfile

PLACEMENT_STAFF_ROLES = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.PLACEMENT_OFFICER)


class PlacementIndexView(View):
    def get(self, request):
        if request.user.role == User.Role.STUDENT:
            return redirect("placements:student_portal")
        return redirect("placements:officer_dashboard")


class PlacementOfficerDashboardView(RoleRequiredMixin, TemplateView):
    """Interactive Placement Analytics Dashboard, Companies, Drives & Department Stats."""

    allowed_roles = (
        User.Role.SUPER_ADMIN,
        User.Role.COLLEGE_ADMIN,
        User.Role.PLACEMENT_OFFICER,
        User.Role.HOD,
        User.Role.FACULTY,
    )
    template_name = "placements/officer_dashboard.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        analytics = build_placement_analytics()
        ctx["analytics"] = analytics
        ctx["can_manage"] = (
            self.request.user.is_institutional_admin or self.request.user.role == User.Role.PLACEMENT_OFFICER
        )
        ctx["companies"] = Company.objects.filter(is_active=True).order_by("name")
        ctx["drives"] = (
            PlacementDrive.objects.filter(is_active=True)
            .select_related("company")
            .prefetch_related("eligible_departments", "applications")
            .order_by("-created_at")
        )
        ctx["dept_placement_chart"] = {
            "type": "bar",
            "labels": [d["department"].code for d in analytics["department_stats"]],
            "datasets": [
                {"label": "Registered", "data": [d["registered"] for d in analytics["department_stats"]]},
                {"label": "Placed", "data": [d["placed"] for d in analytics["department_stats"]]},
            ],
        }
        ctx["dept_salary_chart"] = {
            "type": "bar",
            "labels": [d["department"].code for d in analytics["department_stats"]],
            "datasets": [{"label": "Avg Salary (LPA)", "data": [float(d["avg_package_lpa"]) for d in analytics["department_stats"]]}],
        }
        return ctx


class CompanyManageView(RoleRequiredMixin, View):
    """Add and list partner companies (Placement Officer / Admin)."""

    allowed_roles = PLACEMENT_STAFF_ROLES
    template_name = "placements/companies.html"

    def get(self, request):
        return render(
            request,
            self.template_name,
            {"companies": Company.objects.all(), "form": CompanyForm()},
        )

    def post(self, request):
        form = CompanyForm(request.POST, request.FILES)
        if form.is_valid():
            comp = form.save(commit=False)
            comp.created_by = request.user
            comp.save()
            messages.success(request, f"Added company '{comp.name}'.")
            return redirect("placements:companies")
        return render(
            request,
            self.template_name,
            {"companies": Company.objects.all(), "form": form},
            status=400,
        )


class DriveCreateView(RoleRequiredMixin, View):
    """Publish a job opportunity with eligibility requirements & recruitment rounds."""

    allowed_roles = PLACEMENT_STAFF_ROLES
    template_name = "placements/drive_form.html"

    def get(self, request):
        return render(request, self.template_name, {"form": PlacementDriveForm()})

    def post(self, request):
        form = PlacementDriveForm(request.POST)
        if form.is_valid():
            drive = form.save(commit=False)
            drive.created_by = request.user
            drive.save()
            form.save_m2m()
            messages.success(request, f"Published placement drive '{drive.job_title}' at {drive.company.name}.")
            return redirect("placements:drive_detail", pk=drive.pk)
        return render(request, self.template_name, {"form": form}, status=400)


class DriveDetailView(View):
    """Placement Drive detail: Staff candidate shortlist/interviews & eligibility list, or Student apply view."""

    template_name = "placements/drive_detail.html"

    def get(self, request, pk):
        drive = get_object_or_404(
            PlacementDrive.objects.select_related("company").prefetch_related("eligible_departments"),
            pk=pk,
        )
        can_manage = request.user.is_institutional_admin or request.user.role == User.Role.PLACEMENT_OFFICER

        if request.user.role == User.Role.STUDENT:
            student = StudentProfile.objects.filter(user=request.user, is_archived=False).first()
            elig = evaluate_student_eligibility(student, drive) if student else None
            my_app = PlacementApplication.objects.filter(drive=drive, student=student).first() if student else None
            return render(
                request,
                self.template_name,
                {
                    "drive": drive,
                    "can_manage": False,
                    "student": student,
                    "eligibility": elig,
                    "my_application": my_app,
                },
            )

        if not (can_manage or request.user.role == User.Role.HOD):
            raise PermissionDenied("Only Placement Officers, Admins, or HODs can inspect drive candidate rosters.")

        applications = (
            drive.applications.select_related("student", "student__user", "student__department", "student__placement_profile")
            .order_by("student__register_number")
        )
        if request.user.role == User.Role.HOD:
            dept = get_hod_department(request.user)
            applications = applications.filter(student__department=dept) if dept else applications.none()

        # Screen registered cohort for staff preview
        cohort_qs = StudentProfile.objects.filter(
            is_archived=False, academic_status=StudentProfile.AcademicStatus.ACTIVE
        ).select_related("user", "department", "placement_profile")
        if request.user.role == User.Role.HOD:
            dept = get_hod_department(request.user)
            cohort_qs = cohort_qs.filter(department=dept) if dept else cohort_qs.none()

        perf_cache = {}
        screened_cohort = []
        for stu in cohort_qs[:50]:
            screened_cohort.append(
                {
                    "student": stu,
                    "eligibility": evaluate_student_eligibility(stu, drive, perf_cache=perf_cache),
                }
            )

        return render(
            request,
            self.template_name,
            {
                "drive": drive,
                "can_manage": can_manage,
                "applications": applications,
                "screened_cohort": screened_cohort,
                "status_choices": PlacementApplication.Status.choices,
            },
        )

    def post(self, request, pk):
        drive = get_object_or_404(PlacementDrive, pk=pk)
        action = request.POST.get("action", "")

        if action == "apply":
            if request.user.role != User.Role.STUDENT:
                raise PermissionDenied("Only students can apply to placement drives.")
            student = get_object_or_404(StudentProfile, user=request.user, is_archived=False)
            try:
                apply_to_placement_drive(student=student, drive=drive, actor=request.user)
                messages.success(request, f"Applied successfully to {drive.company.name} — {drive.job_title}.")
            except ValidationError as exc:
                messages.error(request, "; ".join(exc.messages))
            return redirect("placements:drive_detail", pk=drive.pk)

        if action == "update_application":
            app = get_object_or_404(PlacementApplication, pk=request.POST.get("application_id"), drive=drive)
            raw_dt = (request.POST.get("interview_at") or "").strip()
            dt_val = parse_datetime(raw_dt) if raw_dt else None
            raw_pkg = (request.POST.get("offered_package_lpa") or "").strip()
            pkg_val = None
            if raw_pkg:
                try:
                    pkg_val = Decimal(raw_pkg)
                except InvalidOperation:
                    messages.error(request, "Invalid salary package value.")
                    return redirect("placements:drive_detail", pk=drive.pk)

            update_placement_application_stage(
                application=app,
                status_val=request.POST.get("status", app.status),
                current_round=request.POST.get("current_round", ""),
                interview_at=dt_val,
                interview_venue=request.POST.get("interview_venue", ""),
                offered_package_lpa=pkg_val,
                officer_notes=request.POST.get("officer_notes", ""),
                actor=request.user,
                request=request,
            )
            messages.success(request, f"Updated candidate status for {app.student.register_number}.")
            return redirect("placements:drive_detail", pk=drive.pk)

        return redirect("placements:drive_detail", pk=drive.pk)


class StudentPlacementPortalView(RoleRequiredMixin, View):
    """Student Placement Portal showing all active drives with live Eligibility Engine reasons & history."""

    allowed_roles = (User.Role.STUDENT,)
    template_name = "placements/student_portal.html"

    def get(self, request):
        student = StudentProfile.objects.filter(user=request.user, is_archived=False).first()
        profile = StudentPlacementProfile.objects.filter(student=student).first() if student else None
        drives = PlacementDrive.objects.filter(is_active=True).select_related("company").prefetch_related("eligible_departments")

        perf_cache = {}
        my_apps = {
            str(a.drive_id): a
            for a in PlacementApplication.objects.filter(student=student).select_related("drive", "drive__company")
        } if student else {}

        drive_cards = []
        for drv in drives:
            elig = evaluate_student_eligibility(student, drv, perf_cache=perf_cache) if student else None
            drive_cards.append(
                {
                    "drive": drv,
                    "eligibility": elig,
                    "application": my_apps.get(str(drv.pk)),
                }
            )

        return render(
            request,
            self.template_name,
            {
                "student": student,
                "placement_profile": profile,
                "drive_cards": drive_cards,
                "my_applications": list(my_apps.values()),
            },
        )


class StudentPlacementProfileEditView(RoleRequiredMixin, View):
    """Manage student technical skills and private PDF resume upload."""

    allowed_roles = (User.Role.STUDENT,)
    template_name = "placements/profile_form.html"

    def get(self, request):
        student = get_object_or_404(StudentProfile, user=request.user, is_archived=False)
        profile, _ = StudentPlacementProfile.objects.get_or_create(student=student)
        return render(request, self.template_name, {"form": StudentPlacementProfileForm(instance=profile), "profile": profile})

    def post(self, request):
        student = get_object_or_404(StudentProfile, user=request.user, is_archived=False)
        profile, _ = StudentPlacementProfile.objects.get_or_create(student=student)
        form = StudentPlacementProfileForm(request.POST, request.FILES, instance=profile)
        if not form.is_valid():
            return render(request, self.template_name, {"form": form, "profile": profile}, status=400)

        inst = form.save(commit=False)
        if hasattr(form, "_resume_meta"):
            orig, size, ctype = form._resume_meta
            inst.resume_filename = orig
            inst.resume_size = size
            inst.resume_content_type = ctype
        inst.save()
        messages.success(request, "Placement profile & resume updated cleanly.")
        return redirect("placements:student_portal")


class ResumeDownloadView(View):
    """Serve private student resume PDF strictly to owner student, Placement Officer, Admin, or dept HOD."""

    def get(self, request, student_id):
        profile = get_object_or_404(StudentPlacementProfile.objects.select_related("student"), student_id=student_id)
        allowed = (
            profile.student.user_id == request.user.pk
            or request.user.is_institutional_admin
            or request.user.role == User.Role.PLACEMENT_OFFICER
            or (request.user.role == User.Role.HOD and profile.student.department.hod_id == request.user.pk)
        )
        if not allowed:
            raise PermissionDenied("You are not authorized to download this student's resume.")
        return build_private_file_response(
            profile.resume,
            download_name=profile.resume_filename or "resume.pdf",
            content_type=profile.resume_content_type or "application/pdf",
        )


class PlacementReportExportView(RoleRequiredMixin, View):
    """Download CSV or PDF Placement Analytics & Selections Report."""

    allowed_roles = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.PLACEMENT_OFFICER, User.Role.HOD)

    def get(self, request, fmt: str):
        if fmt == "csv":
            return build_placement_csv_response()
        pdf_bytes = build_placement_report_pdf_bytes()
        resp = HttpResponse(pdf_bytes, content_type="application/pdf")
        resp["Content-Disposition"] = 'attachment; filename="campus360_placement_report.pdf"'
        return resp
