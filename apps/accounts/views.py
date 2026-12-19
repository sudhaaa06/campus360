"""Web views for Campus360 authentication, Google Firebase login, dashboards & profiles."""
import json

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash
from django.contrib.auth.views import (
    PasswordChangeView,
    PasswordResetCompleteView,
    PasswordResetConfirmView,
    PasswordResetDoneView,
    PasswordResetView,
)
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db import DatabaseError
from django.db.models import Count, Q
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse, reverse_lazy
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View
from django.views.generic import ListView, TemplateView

from apps.academics.models import AcademicYear, Course, Department, Section, Semester, Subject
from apps.accounts.forms import (
    AccountProfileForm,
    CampusPasswordChangeForm,
    CampusPasswordResetForm,
    CampusSetPasswordForm,
    EmailLoginForm,
    FacultyProfileEditForm,
    InstitutionalUserCreateForm,
    ParentProfileEditForm,
    StudentProfileEditForm,
    StudentRegisterForm,
)
from apps.accounts.models import AdminAuditLog, LoginActivity, User
from apps.accounts.permissions import InstitutionalAdminRequiredMixin
from apps.accounts.services import get_client_ip, record_admin_audit, record_login_activity
from apps.accounts.scoping import (
    can_manage_user,
    get_faculty_profile,
    get_hod_department,
    scope_assignments_queryset,
    scope_courses_queryset,
    scope_departments_queryset,
    scope_enrollments_queryset,
    scope_faculty_queryset,
    scope_login_activity_queryset,
    scope_sections_queryset,
    scope_students_queryset,
    scope_subjects_queryset,
)
from apps.accounts.search import execute_scoped_search
from apps.notifications.services import (
    can_create_announcement,
    scope_announcements_queryset,
)
from apps.students.models import ParentProfile, StudentProfile


class CampusLoginView(View):
    """Split-screen institutional login with rate limiting, Remember Me, and Firebase Google Sign-In."""

    template_name = "accounts/login.html"

    def _safe_next_url(self, request) -> str:
        next_url = request.POST.get("next") or request.GET.get("next") or ""
        if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
            return next_url
        return ""

    def _firebase_client_config(self) -> dict | None:
        from campus360.firebase_client import get_firebase_web_config

        return get_firebase_web_config()

    def _context(self, request, form: EmailLoginForm, status_code: int = 200):
        from campus360.firebase_client import validate_firebase_config

        web_cfg = self._firebase_client_config()
        return render(
            request,
            self.template_name,
            {
                "form": form,
                "next_url": self._safe_next_url(request),
                "firebase_web_config": web_cfg,
                "google_signin_enabled": web_cfg is not None,
                "firebase_diagnostics": validate_firebase_config(log_warnings=False),
            },
            status=status_code,
        )

    def get(self, request):
        if getattr(settings, "OPEN_ACCESS_MODE", False):
            return redirect("accounts:dashboard_redirect")
        if getattr(request, "user", None) and request.user.is_authenticated:
            return redirect("accounts:dashboard_redirect")
        return self._context(request, EmailLoginForm())

    def post(self, request):
        if getattr(settings, "OPEN_ACCESS_MODE", False):
            return redirect("accounts:dashboard_redirect")
        form = EmailLoginForm(request.POST)
        if not form.is_valid():
            return self._context(request, form, status_code=400)

        email = form.cleaned_data["email"].strip().lower()
        password = form.cleaned_data["password"]
        remember_me = bool(form.cleaned_data.get("remember_me"))
        ip = get_client_ip(request) or "unknown"
        rate_key = f"campus360:login_attempts:{email}:{ip}"
        max_attempts = int(getattr(settings, "LOGIN_MAX_ATTEMPTS", 8))
        lock_seconds = int(getattr(settings, "LOGIN_LOCKOUT_SECONDS", 300))

        attempts = int(cache.get(rate_key, 0))
        if attempts >= max_attempts:
            record_login_activity(
                request,
                attempted_email=email,
                status=LoginActivity.Status.LOCKED,
                failure_reason="Too many failed login attempts.",
            )
            form.add_error(None, f"Too many failed attempts. Please wait {max(1, lock_seconds // 60)} minute(s) before trying again.")
            return self._context(request, form, status_code=429)

        try:
            existing = User.objects.filter(email__iexact=email).first()
            if existing is not None and not existing.is_active:
                record_login_activity(
                    request,
                    attempted_email=email,
                    user=existing,
                    status=LoginActivity.Status.INACTIVE,
                    failure_reason="Institutional account is deactivated.",
                )
                form.add_error(None, "This institutional account has been deactivated. Contact your administrator.")
                return self._context(request, form, status_code=403)

            user = authenticate(request, username=email, password=password)
            if user is None:
                attempts += 1
                cache.set(rate_key, attempts, timeout=lock_seconds)
                record_login_activity(
                    request,
                    attempted_email=email,
                    user=existing,
                    status=LoginActivity.Status.FAILED,
                    failure_reason="Invalid email or password.",
                )
                form.add_error(None, "Invalid institutional email or password.")
                return self._context(request, form, status_code=400)

            cache.delete(rate_key)
            login(request, user)
            request.session.set_expiry(int(getattr(settings, "SESSION_REMEMBER_AGE_SECONDS", 1209600)) if remember_me else 0)
            request.session["c360_show_landing_loader"] = True
            record_login_activity(request, attempted_email=user.email, user=user, status=LoginActivity.Status.SUCCESS)
        except DatabaseError:
            form.add_error(None, "Authentication service is temporarily unable to reach the database. Please try again.")
            return self._context(request, form, status_code=503)

        if user.must_change_password:
            messages.info(request, "Please update your initial password before continuing.")
            return redirect("accounts:password_change")

        target_next = self._safe_next_url(request)
        if target_next:
            return redirect(target_next)
        return redirect("accounts:dashboard_redirect")


class CampusRegisterView(View):
    """Self-service student account registration matching the dark glass auth interface."""

    template_name = "accounts/register.html"

    def get(self, request):
        if getattr(settings, "OPEN_ACCESS_MODE", False):
            return redirect("accounts:dashboard_redirect")
        if getattr(request, "user", None) and request.user.is_authenticated:
            return redirect("accounts:dashboard_redirect")
        return render(request, self.template_name, {"form": StudentRegisterForm()})

    def post(self, request):
        if getattr(settings, "OPEN_ACCESS_MODE", False):
            return redirect("accounts:dashboard_redirect")
        if getattr(request, "user", None) and request.user.is_authenticated:
            return redirect("accounts:dashboard_redirect")
        form = StudentRegisterForm(request.POST)
        if not form.is_valid():
            return render(request, self.template_name, {"form": form}, status=400)

        try:
            user = User.objects.create_user(
                email=form.cleaned_data["email"],
                password=form.cleaned_data["password"],
                full_name=form.cleaned_data["full_name"].strip(),
                role=User.Role.STUDENT,
                is_active=True,
                is_staff=False,
                is_superuser=False,
            )
            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            request.session.set_expiry(int(getattr(settings, "SESSION_REMEMBER_AGE_SECONDS", 1209600)))
            request.session["c360_show_landing_loader"] = True
            record_login_activity(
                request,
                attempted_email=user.email,
                user=user,
                status=LoginActivity.Status.SUCCESS,
                failure_reason="Self-service account registration",
            )
            messages.success(request, "Welcome to Campus360! Your student account is ready.")
            return redirect("accounts:dashboard_redirect")
        except DatabaseError:
            form.add_error(None, "Registration service is temporarily unable to reach the database. Please try again.")
            return render(request, self.template_name, {"form": form}, status=503)


class GoogleFirebaseLoginView(View):
    """Verify Firebase Google Sign-In ID token and establish a scoped Django session."""

    def post(self, request):
        if getattr(settings, "OPEN_ACCESS_MODE", False):
            return JsonResponse({"ok": True, "redirect_url": reverse("accounts:dashboard_redirect")})
        if not getattr(settings, "FIREBASE_ENABLED", False) or not getattr(settings, "FIREBASE_PROJECT_ID", ""):
            return JsonResponse({"error": "Firebase Sign-In is not enabled on this server."}, status=503)

        try:
            payload = json.loads(request.body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            return JsonResponse({"error": "Invalid JSON payload."}, status=400)

        id_token = (payload.get("idToken") or "").strip()
        access_token = (payload.get("accessToken") or "").strip()
        remember_me = bool(payload.get("remember_me", True))
        if not id_token:
            return JsonResponse({"error": "Missing Firebase ID token."}, status=400)

        try:
            from campus360.firebase_client import fetch_google_userinfo, verify_firebase_id_token

            claims = verify_firebase_id_token(id_token)
        except Exception as exc:
            err_msg = str(exc).lower()
            try:
                record_login_activity(
                    request,
                    attempted_email="google-oauth@unknown",
                    status=LoginActivity.Status.FAILED,
                    failure_reason=f"Firebase token rejected: {type(exc).__name__}",
                )
            except DatabaseError:
                pass
            if "expired" in err_msg:
                return JsonResponse({"error": "Your Google authentication session expired. Please sign in again."}, status=401)
            return JsonResponse({"error": "Google authentication token could not be verified."}, status=401)

        firebase_meta = claims.get("firebase") or {}
        identities = firebase_meta.get("identities") or {}
        identity_emails = identities.get("email") or []
        email = (claims.get("email") or (identity_emails[0] if identity_emails else "") or "").strip().lower()
        display_name = (claims.get("name") or "").strip()
        sign_in_provider = firebase_meta.get("sign_in_provider", "")
        if sign_in_provider and sign_in_provider != "google.com":
            return JsonResponse({"error": "Only Google Sign-In authentication is accepted on this endpoint."}, status=403)
        raw_verified = claims.get("email_verified")
        email_verified = bool(raw_verified) if raw_verified is not None else (sign_in_provider == "google.com")

        if (not email or not email_verified) and access_token:
            userinfo = fetch_google_userinfo(access_token)
            if not email and userinfo.get("email"):
                email = str(userinfo["email"]).strip().lower()
            if not display_name and userinfo.get("name"):
                display_name = str(userinfo["name"]).strip()
            if userinfo.get("email_verified") is not None:
                email_verified = bool(userinfo.get("email_verified"))

        if not email or not email_verified:
            return JsonResponse(
                {
                    "error": "Verified Google email address could not be retrieved. Enable the Email scope in Firebase Google Sign-In or try again."
                },
                status=400,
            )

        try:
            user = User.objects.filter(email__iexact=email).first()
            note = "Google Firebase Sign-In"
            if user is None:
                if getattr(settings, "FIREBASE_GOOGLE_AUTO_PROVISION", False):
                    user = User.objects.create_user(
                        email=email,
                        password=None,
                        full_name=display_name or email.split("@")[0].replace(".", " ").title(),
                        role=User.Role.STUDENT,
                        is_active=True,
                    )
                    note = "Google Firebase Sign-In (Auto-provisioned)"
                else:
                    record_login_activity(
                        request,
                        attempted_email=email,
                        status=LoginActivity.Status.FAILED,
                        failure_reason="Google account email is not registered in Campus360.",
                    )
                    return JsonResponse(
                        {
                            "error": f"No active Campus360 account found for {email}. Ask an institutional administrator to register this email first."
                        },
                        status=403,
                    )

            if not user.is_active:
                record_login_activity(
                    request,
                    attempted_email=email,
                    user=user,
                    status=LoginActivity.Status.INACTIVE,
                    failure_reason="Deactivated account attempted Google Sign-In.",
                )
                return JsonResponse({"error": "Your Campus360 account is deactivated."}, status=403)

            login(request, user, backend="django.contrib.auth.backends.ModelBackend")
            request.session.set_expiry(int(getattr(settings, "SESSION_REMEMBER_AGE_SECONDS", 1209600)) if remember_me else 0)
            request.session["c360_show_landing_loader"] = True
            record_login_activity(
                request,
                attempted_email=user.email,
                user=user,
                status=LoginActivity.Status.SUCCESS,
                failure_reason=note,
            )
        except DatabaseError:
            return JsonResponse(
                {"error": "Authentication service is temporarily unable to reach the database. Please try again shortly."},
                status=503,
            )
        redirect_target = reverse("accounts:password_change") if user.must_change_password else reverse("accounts:dashboard_redirect")
        if not user.must_change_password:
            next_url = (payload.get("next") or "").strip()
            if next_url and url_has_allowed_host_and_scheme(next_url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
                redirect_target = next_url
        return JsonResponse({"ok": True, "redirect_url": redirect_target, "role": user.get_role_display()})


class CampusLogoutView(View):
    """Secure POST-only logout recording session sign-out in LoginActivity."""

    def get(self, request):
        if getattr(settings, "OPEN_ACCESS_MODE", False):
            return redirect("accounts:dashboard_redirect")
        return redirect("accounts:login")

    def post(self, request):
        if getattr(settings, "OPEN_ACCESS_MODE", False):
            return redirect("accounts:dashboard_redirect")
        user = getattr(request, "user", None)
        if user and getattr(user, "is_authenticated", False):
            record_login_activity(request, attempted_email=user.email, user=user, status=LoginActivity.Status.LOGOUT)
        logout(request)
        messages.info(request, "You have been signed out cleanly.")
        return redirect("accounts:login")


class DashboardRedirectView(View):
    """Redirect authenticated user straight to their role dashboard."""

    def get(self, request):
        request.session["c360_show_landing_loader"] = True
        user = getattr(request, "user", None)
        if user and getattr(user, "is_authenticated", False):
            if user.role == User.Role.PARENT and not getattr(settings, "CAMPUS360_FEATURES", {}).get("PARENT_PORTAL", False):
                return redirect("students:list")
            slug = user.dashboard_slug
        else:
            slug = "college-admin"
        return redirect("accounts:dashboard_role", role_slug=slug)


class RoleDashboardView(TemplateView):
    """Role-specific dashboard shell powered by live RBAC-scoped database queries."""

    template_name = "dashboards/role_dashboard.html"

    def dispatch(self, request, *args, **kwargs):
        role_slug = kwargs.get("role_slug")
        valid_slugs = set(User.DASHBOARD_SLUGS.values())
        if role_slug not in valid_slugs:
            raise PermissionDenied("Unknown dashboard scope.")
        if role_slug == "parent" and not getattr(settings, "CAMPUS360_FEATURES", {}).get("PARENT_PORTAL", False):
            raise Http404("Parent portal has been disabled. Guardian details remain accessible within Student Profiles.")
        user = getattr(request, "user", None)
        if user and getattr(user, "is_authenticated", False):
            if not user.is_superuser and role_slug != user.dashboard_slug:
                raise PermissionDenied("You are not authorized to access another role's dashboard.")
        return super().dispatch(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        role_slug = kwargs.get("role_slug")
        role_display = dict(
            (slug, User.Role(role_key).label) for role_key, slug in User.DASHBOARD_SLUGS.items()
        ).get(role_slug, user.get_role_display())

        ctx["dashboard_role_slug"] = role_slug
        ctx["dashboard_role_title"] = role_display
        ctx["show_landing_loader"] = bool(self.request.session.pop("c360_show_landing_loader", False))
        ctx["recent_logins"] = scope_login_activity_queryset(user)[:6]
        ctx["recent_announcements"] = scope_announcements_queryset(user)[:5]
        ctx["can_publish_announcement"] = can_create_announcement(user)
        ctx["active_academic_year"] = AcademicYear.objects.filter(is_current=True).first()
        ctx["active_semester"] = Semester.objects.select_related("academic_year").filter(is_current=True).first()

        if role_slug in {"super-admin", "college-admin"}:
            ctx.update(self._build_admin_context(user, role_slug))
        elif role_slug == "hod":
            ctx.update(self._build_hod_context(user))
        elif role_slug == "faculty":
            ctx.update(self._build_faculty_context(user))
        elif role_slug == "student":
            ctx.update(self._build_student_context(user))
        elif role_slug == "placement":
            ctx.update(self._build_placement_context(user))

        ctx["is_super_admin"] = bool(
            role_slug == "super-admin" and (user.is_superuser or user.role == User.Role.SUPER_ADMIN)
        )
        return ctx

    def _build_admin_context(self, user: User, role_slug: str) -> dict:
        from apps.attendance.leave_models import LeaveApplication
        from apps.attendance.models import AttendanceCorrectionRequest, AttendanceRecord, AttendanceSession
        from apps.complaints.models import Complaint
        from apps.examinations.models import Examination

        total_users = User.objects.count()
        active_users = User.objects.filter(is_active=True).count()
        inactive_users = total_users - active_users
        active_year = AcademicYear.objects.filter(is_current=True).first()
        departments = list(
            Department.objects.filter(is_archived=False)
            .select_related("hod")
            .annotate(
                student_total=Count("students", distinct=True),
                faculty_total=Count("faculty_members", distinct=True),
            )
            .order_by("code")
        )

        dept_labels = [dept.code for dept in departments]
        dept_students = [dept.student_total for dept in departments]
        dept_faculty = [dept.faculty_total for dept in departments]

        total_students = StudentProfile.objects.filter(
            is_archived=False, academic_status=StudentProfile.AcademicStatus.ACTIVE
        ).count()
        total_faculty = scope_faculty_queryset(user).filter(is_active=True).count()

        # Real overall institutional attendance percentage
        att_agg = AttendanceRecord.objects.aggregate(
            total=Count("id"),
            attended=Count("id", filter=Q(status__in=[AttendanceRecord.Status.PRESENT, AttendanceRecord.Status.ON_DUTY])),
        )
        overall_att_pct = (
            round((att_agg["attended"] * 100.0) / att_agg["total"], 1) if att_agg["total"] else 0.0
        )

        # Real pending workflow requests
        pending_leaves = LeaveApplication.objects.filter(
            status__in=[LeaveApplication.Status.PENDING_ADVISOR, LeaveApplication.Status.PENDING_HOD]
        ).count()
        open_complaints = Complaint.objects.exclude(
            status__in=[Complaint.Status.RESOLVED, Complaint.Status.CLOSED]
        ).count()
        pending_corrections = AttendanceCorrectionRequest.objects.filter(
            approval_status=AttendanceCorrectionRequest.ApprovalStatus.PENDING
        ).count()
        pending_results = Examination.objects.filter(
            result_status=Examination.ResultStatus.SUBMITTED
        ).count()
        pending_requests_total = pending_leaves + open_complaints + pending_corrections

        # Attendance trend over recent active dates
        recent_sessions = list(
            AttendanceSession.objects.values("date")
            .annotate(
                total=Count("records"),
                attended=Count(
                    "records",
                    filter=Q(
                        records__status__in=[
                            AttendanceRecord.Status.PRESENT,
                            AttendanceRecord.Status.ON_DUTY,
                        ]
                    ),
                ),
            )
            .order_by("-date")[:10]
        )
        recent_sessions.reverse()
        att_trend_labels = [row["date"].strftime("%b %d") for row in recent_sessions]
        att_trend_values = [
            round((row["attended"] * 100.0) / row["total"], 1) if row["total"] else 0.0
            for row in recent_sessions
        ]

        quick_actions = [
            {"label": "Add Student", "url": reverse("students:create"), "icon": "user-plus", "tone": "indigo"},
            {"label": "Add Faculty", "url": reverse("faculty:create"), "icon": "briefcase", "tone": "violet"},
            {"label": "Create Announcement", "url": reverse("notifications:announcement_create"), "icon": "megaphone", "tone": "emerald"},
            {"label": "Generate Report", "url": reverse("analytics:overview"), "icon": "bar-chart-3", "tone": "amber"},
        ]

        return {
            "kpi_cards": [
                {"label": "Total Students", "value": total_students, "sub": f"{len(departments)} active departments", "icon": "graduation-cap", "tone": "indigo", "url": reverse("students:list")},
                {"label": "Total Faculty", "value": total_faculty, "sub": f"{active_users} active institutional users", "icon": "briefcase", "tone": "violet", "url": reverse("faculty:list")},
                {"label": "Overall Attendance", "value": f"{overall_att_pct}%" if att_agg["total"] else "N/A", "sub": f"{att_agg['attended']}/{att_agg['total']} counted records", "icon": "calendar-check", "tone": "emerald", "url": reverse("attendance:admin_dashboard")},
                {"label": "Pending Requests", "value": pending_requests_total, "sub": f"{pending_leaves} leaves • {open_complaints} complaints", "icon": "inbox", "tone": "amber", "url": reverse("attendance:leave_list")},
            ],
            "trend_chart": {
                "title": "Institutional Attendance Trends (%)",
                "type": "line",
                "labels": att_trend_labels,
                "datasets": [{"label": "Attendance %", "data": att_trend_values}],
            },
            "secondary_chart": {
                "title": "Department Distribution (Students vs Faculty)",
                "type": "bar",
                "labels": dept_labels,
                "datasets": [
                    {"label": "Students", "data": dept_students},
                    {"label": "Faculty", "data": dept_faculty},
                ],
            },
            "quick_actions": quick_actions,
            "departments_summary": departments,
            "pending_leaves_count": pending_leaves,
            "open_complaints_count": open_complaints,
            "pending_corrections_count": pending_corrections,
            "pending_results_count": pending_results,
            "failed_login_count": LoginActivity.objects.filter(status=LoginActivity.Status.FAILED).count(),
            "total_users_count": total_users,
            "inactive_users_count": inactive_users,
        }

    def _build_hod_context(self, user: User) -> dict:
        from apps.attendance.leave_models import LeaveApplication
        from apps.attendance.services import compute_shortage_students_bulk
        from apps.examinations.models import Examination

        department = get_hod_department(user)
        courses = scope_courses_queryset(user)
        subjects = scope_subjects_queryset(user)
        sections = list(
            scope_sections_queryset(user)
            .select_related("course", "class_advisor__user")
            .annotate(enrolled_count=Count("enrollments", filter=Q(enrollments__status="ENROLLED"), distinct=True))
        )
        faculty_qs = scope_faculty_queryset(user)
        students_qs = scope_students_queryset(user)
        shortage_rows = compute_shortage_students_bulk(students_qs)
        pending_hod_leaves = LeaveApplication.objects.filter(
            department=department, status=LeaveApplication.Status.PENDING_HOD
        ).count() if department else 0
        pending_exam_approvals = Examination.objects.filter(
            department=department, result_status=Examination.ResultStatus.SUBMITTED
        ).count() if department else 0

        subj_types = list(subjects.values("subject_type").annotate(total=Count("id")))
        return {
            "managed_department": department,
            "kpi_cards": [
                {"label": "Department Overview", "value": students_qs.count(), "sub": f"{department.code if department else 'N/A'} • {len(sections)} active sections", "icon": "building-2", "tone": "indigo", "url": reverse("academics:overview")},
                {"label": "Faculty Overview", "value": faculty_qs.count(), "sub": f"{courses.count()} degree courses", "icon": "briefcase", "tone": "violet", "url": reverse("faculty:list")},
                {"label": "Attendance Shortage", "value": len(shortage_rows), "sub": "Students below threshold", "icon": "alert-triangle", "tone": "danger" if shortage_rows else "emerald", "url": reverse("attendance:shortage")},
                {"label": "Pending Approvals", "value": pending_hod_leaves + pending_exam_approvals, "sub": f"{pending_hod_leaves} leaves • {pending_exam_approvals} exam batches", "icon": "file-clock", "tone": "amber", "url": reverse("attendance:leave_list")},
            ],
            "primary_chart": {
                "title": "Enrolled Students by Section",
                "type": "bar",
                "labels": [sec.name for sec in sections],
                "datasets": [{"label": "Enrolled Students", "data": [sec.enrolled_count for sec in sections]}],
            },
            "secondary_chart": {
                "title": "Subjects by Category",
                "type": "doughnut",
                "labels": [Subject.SubjectType(item["subject_type"]).label for item in subj_types],
                "datasets": [{"label": "Subjects", "data": [item["total"] for item in subj_types]}],
            },
            "quick_actions": [
                {"label": "Department Reports", "url": reverse("examinations:hod_dashboard"), "icon": "file-spreadsheet", "tone": "indigo"},
                {"label": "Attendance Shortage", "url": reverse("attendance:shortage"), "icon": "alert-triangle", "tone": "amber"},
                {"label": "HOD Leave Queue", "url": reverse("attendance:leave_list"), "icon": "file-clock", "tone": "emerald"},
                {"label": "Department PDF Report", "url": reverse("examinations:hod_report_pdf"), "icon": "file-down", "tone": "violet"},
            ],
            "sections_summary": sections,
            "faculty_summary": faculty_qs.select_related("user")[:8],
            "shortage_count": len(shortage_rows),
            "pending_hod_leaves": pending_hod_leaves,
            "pending_exam_approvals": pending_exam_approvals,
        }

    def _build_faculty_context(self, user: User) -> dict:
        from django.utils import timezone
        from apps.academics.timetable_models import TimetableEntry
        from apps.assignments.models import AssignmentSubmission
        from apps.attendance.leave_models import LeaveApplication

        profile = get_faculty_profile(user)
        assignments = scope_assignments_queryset(user).filter(is_active=True).select_related("subject", "section", "semester")
        sections = list(
            scope_sections_queryset(user)
            .select_related("course", "semester")
            .annotate(enrolled_count=Count("enrollments", filter=Q(enrollments__status="ENROLLED"), distinct=True))
        )
        students_count = scope_students_queryset(user).count()

        today_weekday = timezone.localdate().weekday()
        today_schedule = (
            list(
                TimetableEntry.objects.filter(faculty=profile, day_of_week=today_weekday)
                .select_related("subject", "section", "room")
                .order_by("period_number")
            )
            if profile
            else []
        )
        pending_evals = (
            AssignmentSubmission.objects.filter(
                assignment__faculty=profile,
                status__in=[AssignmentSubmission.Status.SUBMITTED, AssignmentSubmission.Status.LATE],
            ).count()
            if profile
            else 0
        )
        pending_leaves = (
            list(
                LeaveApplication.objects.filter(
                    section__class_advisor=profile,
                    status=LeaveApplication.Status.PENDING_ADVISOR,
                )
                .select_related("student__user", "section")
                .order_by("-created_at")[:5]
            )
            if profile
            else []
        )
        sub_type_counts = list(assignments.values("subject__subject_type").annotate(total=Count("id")))

        return {
            "faculty_profile": profile,
            "today_schedule": today_schedule,
            "pending_leaves_list": pending_leaves,
            "kpi_cards": [
                {"label": "Assigned Classes", "value": len(sections), "sub": f"{assignments.values('subject_id').distinct().count()} distinct subjects", "icon": "layers", "tone": "indigo", "url": reverse("academics:overview")},
                {"label": "Assigned Students", "value": students_count, "sub": "Enrolled across sections", "icon": "graduation-cap", "tone": "emerald", "url": reverse("students:list")},
                {"label": "Pending Evaluations", "value": pending_evals, "sub": "Coursework submissions to grade", "icon": "clipboard-check", "tone": "amber", "url": reverse("assignments:list")},
                {"label": "Pending Leave Requests", "value": len(pending_leaves), "sub": "Advisor review queue", "icon": "file-clock", "tone": "violet", "url": reverse("attendance:leave_list")},
            ],
            "primary_chart": {
                "title": "Student Strength Across Assigned Sections",
                "type": "bar",
                "labels": [sec.name for sec in sections],
                "datasets": [{"label": "Enrolled Students", "data": [sec.enrolled_count for sec in sections]}],
            },
            "secondary_chart": {
                "title": "Teaching Load by Subject Type",
                "type": "doughnut",
                "labels": [Subject.SubjectType(row["subject__subject_type"]).label for row in sub_type_counts],
                "datasets": [{"label": "Classes", "data": [row["total"] for row in sub_type_counts]}],
            },
            "quick_actions": [
                {"label": "Mark Attendance", "url": reverse("attendance:take"), "icon": "calendar-check", "tone": "indigo"},
                {"label": "Upload Marks", "url": reverse("examinations:list"), "icon": "file-spreadsheet", "tone": "emerald"},
                {"label": "Pending Evaluations", "url": reverse("assignments:list"), "icon": "clipboard-list", "tone": "amber"},
                {"label": "Leave Approvals", "url": reverse("attendance:leave_list"), "icon": "file-clock", "tone": "violet"},
            ],
            "assignments_summary": assignments,
            "sections_summary": sections,
        }

    def _build_student_context(self, user: User) -> dict:
        from decimal import Decimal
        from django.utils import timezone
        from apps.academics.timetable_models import TimetableEntry
        from apps.assignments.models import Assignment, AssignmentSubmission
        from apps.attendance.calculator import compute_student_attendance_summary
        from apps.examinations.grading import compute_student_academic_performance
        from apps.examinations.models import Examination
        from apps.fees.models import StudentFeeAccount
        from apps.fees.services import compute_account_financials

        profile = scope_students_queryset(user).select_related("department", "course").first()
        enrollments = scope_enrollments_queryset(user).select_related("section__class_advisor__user")
        current_enrollment = enrollments.filter(status="ENROLLED").first()
        assignments = scope_assignments_queryset(user).select_related("subject", "faculty__user")
        subjects_qs = scope_subjects_queryset(user)

        today = timezone.localdate()
        att_pct = "N/A"
        att_sub = "No sessions recorded"
        att_tone = "indigo"
        att_alerts: list[str] = []
        cgpa_val = "0.00"
        cgpa_sub = "No published results"
        pending_assignments_count = 0
        outstanding_fees = Decimal("0.00")
        today_timetable = []
        upcoming_exams = []

        if profile:
            att_summary = compute_student_attendance_summary(profile)
            overall = att_summary["overall"]
            if overall["total"] > 0:
                att_pct = f"{overall['percentage']}%"
                att_sub = f"{overall['attended']}/{overall['total']} classes ({overall['status_label']})"
                att_tone = "emerald" if overall["is_eligible"] else "danger"
                if not overall["is_eligible"]:
                    req_cnt = overall.get("required_consecutive")
                    req_note = f"attend {req_cnt} consecutive class(es)." if req_cnt is not None else "maintain 100% attendance."
                    att_alerts.append(
                        f"Attendance {overall['percentage']}% is below {overall['threshold']}% — {req_note}"
                    )
            for s in att_summary["subjects"]:
                if s["total"] > 0 and not s["is_eligible"]:
                    req_cnt = s.get("required_consecutive")
                    req_str = f"need {req_cnt} more" if req_cnt is not None else "shortage"
                    att_alerts.append(f"{s['subject'].code}: {s['percentage']}% ({req_str})")

            perf = compute_student_academic_performance(profile, include_unpublished=False)
            cgpa_val = str(perf["cgpa"])
            cgpa_sub = f"{perf['arrears_count']} active arrear(s)" if perf["all_marks"] else "Pending published results"

            if current_enrollment:
                active_assigns = Assignment.objects.filter(
                    section=current_enrollment.section, is_published=True, is_archived=False
                )
                submitted_ids = set(
                    AssignmentSubmission.objects.filter(student=profile).values_list("assignment_id", flat=True)
                )
                pending_assignments_count = active_assigns.exclude(id__in=submitted_ids).count()
                today_timetable = list(
                    TimetableEntry.objects.filter(
                        section=current_enrollment.section, day_of_week=today.weekday()
                    )
                    .select_related("subject", "faculty__user", "room")
                    .order_by("period_number")
                )
                upcoming_exams = list(
                    Examination.objects.filter(
                        section=current_enrollment.section, is_archived=False, exam_date__gte=today
                    )
                    .select_related("subject")
                    .order_by("exam_date", "start_time")[:5]
                )

            for acct in StudentFeeAccount.objects.filter(student=profile).prefetch_related("transactions"):
                outstanding_fees += compute_account_financials(acct)["outstanding"]

        type_counts = list(subjects_qs.values("subject_type").annotate(total=Count("id")))

        return {
            "student_profile": profile,
            "current_enrollment": current_enrollment,
            "student_parents": profile.parents.select_related("user").all() if profile else [],
            "today_timetable": today_timetable,
            "upcoming_exams": upcoming_exams,
            "attendance_alerts": att_alerts[:4],
            "kpi_cards": [
                {"label": "Attendance Percentage", "value": att_pct, "sub": att_sub, "icon": "calendar-check", "tone": att_tone, "url": reverse("attendance:student_dashboard")},
                {"label": "Current CGPA", "value": cgpa_val, "sub": cgpa_sub, "icon": "award", "tone": "indigo", "url": reverse("examinations:student_results")},
                {"label": "Pending Assignments", "value": pending_assignments_count, "sub": f"{subjects_qs.count()} enrolled subjects", "icon": "clipboard-list", "tone": "amber" if pending_assignments_count else "emerald", "url": reverse("assignments:list")},
                {"label": "Outstanding Fees", "value": f"INR {outstanding_fees:.2f}", "sub": "View ledger & receipts", "icon": "wallet", "tone": "danger" if outstanding_fees > 0 else "emerald", "url": reverse("fees:accounts")},
            ],
            "primary_chart": {
                "title": "Current Semester Subjects by Category",
                "type": "doughnut",
                "labels": [Subject.SubjectType(row["subject_type"]).label for row in type_counts],
                "datasets": [{"label": "Subjects", "data": [row["total"] for row in type_counts]}],
            },
            "secondary_chart": {
                "title": "Subject Credits Distribution",
                "type": "bar",
                "labels": [subj.code for subj in subjects_qs],
                "datasets": [{"label": "Credits", "data": [float(subj.credits) for subj in subjects_qs]}],
            },
            "quick_actions": [
                {"label": "Today's Timetable", "url": reverse("academics:timetable"), "icon": "calendar-clock", "tone": "indigo"},
                {"label": "Attendance Calculator", "url": reverse("attendance:calculator"), "icon": "calculator", "tone": "emerald"},
                {"label": "Assignments", "url": reverse("assignments:list"), "icon": "clipboard-list", "tone": "amber"},
                {"label": "Placements", "url": reverse("placements:student_portal"), "icon": "briefcase", "tone": "violet"},
            ],
            "assignments_summary": assignments,
        }

    def _build_parent_context(self, user: User) -> dict:
        from apps.attendance.calculator import compute_student_attendance_summary
        from apps.attendance.leave_models import LeaveApplication
        from apps.examinations.grading import compute_student_academic_performance
        from apps.fees.models import StudentFeeAccount
        from apps.fees.services import compute_account_financials
        from apps.notifications.models import Notification

        parent_profile = ParentProfile.objects.filter(user=user).first()
        wards = list(
            scope_students_queryset(user)
            .select_related("user", "department", "course")
            .order_by("register_number")
        )
        requested_ward_id = self.request.GET.get("ward", "").strip()
        selected_ward = next((w for w in wards if str(w.pk) == requested_ward_id), None)
        if selected_ward is None and wards:
            selected_ward = wards[0]

        enrollments = scope_enrollments_queryset(user).filter(status="ENROLLED")
        assignments = scope_assignments_queryset(user)
        dept_counts = list(
            scope_students_queryset(user).values("department__code").annotate(total=Count("id"))
        )

        ward_attendance = None
        ward_performance = None
        ward_fee_accounts: list[dict] = []
        ward_fee_outstanding = 0.0
        ward_leaves: list = []

        if selected_ward is not None:
            ward_attendance = compute_student_attendance_summary(selected_ward)
            ward_performance = compute_student_academic_performance(selected_ward, include_unpublished=False)
            accounts = list(
                StudentFeeAccount.objects.filter(student=selected_ward)
                .select_related("fee_structure", "fee_structure__semester")
                .prefetch_related("transactions")
                .order_by("due_date")
            )
            for acc in accounts:
                fin = compute_account_financials(acc)
                ward_fee_outstanding += float(fin["outstanding"])
                ward_fee_accounts.append({"account": acc, "financials": fin})
            ward_leaves = list(
                LeaveApplication.objects.filter(student=selected_ward)
                .select_related("section", "department")
                .order_by("-created_at")[:6]
            )

        parent_notifications = list(
            Notification.objects.filter(recipient=user).order_by("is_read", "-created_at")[:6]
        )

        att_pct_val = f"{ward_attendance['overall']['percentage']}%" if ward_attendance and ward_attendance["overall"]["total"] > 0 else "N/A"
        cgpa_val = str(ward_performance["cgpa"]) if ward_performance else "0.00"

        return {
            "parent_profile": parent_profile,
            "wards_summary": wards,
            "selected_ward": selected_ward,
            "ward_attendance": ward_attendance,
            "ward_performance": ward_performance,
            "ward_fee_accounts": ward_fee_accounts,
            "ward_fee_outstanding": round(ward_fee_outstanding, 2),
            "ward_leaves": ward_leaves,
            "parent_notifications": parent_notifications,
            "enrollments_summary": enrollments,
            "assignments_summary": assignments[:8],
            "kpi_cards": [
                {"label": "Linked Wards", "value": len(wards), "sub": parent_profile.get_relationship_display() if parent_profile else "Guardian", "icon": "users", "tone": "indigo"},
                {"label": "Ward Attendance", "value": att_pct_val, "sub": ward_attendance["overall"]["status_label"] if ward_attendance else "No records", "icon": "calendar-check", "tone": "emerald"},
                {"label": "Published CGPA", "value": cgpa_val, "sub": f"{ward_performance['arrears_count']} active arrear(s)" if ward_performance else "Pending exams", "icon": "award", "tone": "violet"},
                {"label": "Fee Balance", "value": f"INR {ward_fee_outstanding:.2f}", "sub": f"{len(ward_fee_accounts)} semester account(s)", "icon": "credit-card", "tone": "amber"},
            ],
            "primary_chart": {
                "title": "Linked Wards by Department",
                "type": "doughnut",
                "labels": [row["department__code"] for row in dept_counts],
                "datasets": [{"label": "Wards", "data": [row["total"] for row in dept_counts]}],
            },
            "secondary_chart": {
                "title": "Ward Semester Progression",
                "type": "bar",
                "labels": [ward.user.full_name for ward in wards],
                "datasets": [{"label": "Current Semester", "data": [ward.current_semester_number for ward in wards]}],
            },
            "quick_actions": [
                {"label": "Ward Attendance", "url": reverse("attendance:student_dashboard"), "icon": "calendar-check", "tone": "indigo"},
                {"label": "Ward Exams & GPA", "url": reverse("examinations:student_results"), "icon": "file-spreadsheet", "tone": "emerald"},
                {"label": "Ward Fees", "url": reverse("fees:accounts"), "icon": "credit-card", "tone": "amber"},
                {"label": "Ward Leaves", "url": reverse("attendance:leave_list"), "icon": "file-clock", "tone": "violet"},
            ],
        }

    @staticmethod
    def _phase6_admin_sub_summary(user: User) -> str:
        from apps.academics.timetable_models import TimetableEntry
        from apps.attendance.leave_models import LeaveApplication
        from apps.complaints.models import Complaint

        tt_cnt = TimetableEntry.objects.count()
        pending_leaves = LeaveApplication.objects.filter(
            status__in=[LeaveApplication.Status.PENDING_ADVISOR, LeaveApplication.Status.PENDING_HOD]
        ).count()
        open_cmp = Complaint.objects.exclude(status__in=[Complaint.Status.RESOLVED, Complaint.Status.CLOSED]).count()
        return f"{tt_cnt} timetable slots • {pending_leaves} pending leaves • {open_cmp} open tickets"

    def _build_placement_context(self, user: User) -> dict:
        from apps.placements.analytics import build_placement_analytics
        from apps.placements.models import PlacementApplication

        active_students = scope_students_queryset(user)
        eligible_students = active_students.filter(is_placement_eligible=True).select_related("user", "department")
        plc = build_placement_analytics()
        total_applications = PlacementApplication.objects.count()

        return {
            "kpi_cards": [
                {"label": "Active Companies", "value": plc["total_companies"], "sub": f"{plc['registered_candidates']} registered candidates", "icon": "building-2", "tone": "indigo", "url": reverse("placements:companies")},
                {"label": "Eligible Students", "value": plc["eligible_candidates"], "sub": "Screened by Eligibility Engine", "icon": "award", "tone": "violet", "url": reverse("students:list")},
                {"label": "Applications", "value": total_applications, "sub": "Across published drives", "icon": "briefcase", "tone": "amber", "url": reverse("placements:officer_dashboard")},
                {"label": "Selected Students", "value": plc["students_placed"], "sub": f"{plc['placement_percentage']}% rate • {plc['average_salary_lpa']} LPA avg", "icon": "check-circle-2", "tone": "emerald", "url": reverse("placements:officer_dashboard")},
            ],
            "primary_chart": {
                "title": "Department-Wise Registrations & Placements",
                "type": "bar",
                "labels": [d["department"].code for d in plc["department_stats"]],
                "datasets": [
                    {"label": "Registered", "data": [d["registered"] for d in plc["department_stats"]]},
                    {"label": "Placed", "data": [d["placed"] for d in plc["department_stats"]]},
                ],
            },
            "secondary_chart": {
                "title": "Average Salary Package by Department (LPA)",
                "type": "bar",
                "labels": [d["department"].code for d in plc["department_stats"]],
                "datasets": [{"label": "Avg Package (LPA)", "data": [float(d["avg_package_lpa"]) for d in plc["department_stats"]]}],
            },
            "quick_actions": [
                {"label": "Placement Statistics", "url": reverse("placements:officer_dashboard"), "icon": "bar-chart-3", "tone": "indigo"},
                {"label": "Publish Job Drive", "url": reverse("placements:drive_create"), "icon": "briefcase", "tone": "emerald"},
                {"label": "Active Companies", "url": reverse("placements:companies"), "icon": "building-2", "tone": "violet"},
                {"label": "PDF Placement Report", "url": reverse("placements:export_report", kwargs={"fmt": "pdf"}), "icon": "file-down", "tone": "amber"},
            ],
            "eligible_students_summary": eligible_students[:10],
        }


class UserManagementListView(InstitutionalAdminRequiredMixin, ListView):
    """Admin-only view listing institutional accounts with search and role filter."""

    model = User
    template_name = "accounts/user_list.html"
    context_object_name = "users"
    paginate_by = 15

    def get_queryset(self):
        qs = User.objects.all()
        query = self.request.GET.get("q", "").strip()
        role = self.request.GET.get("role", "").strip()
        status = self.request.GET.get("status", "").strip()
        sort = self.request.GET.get("sort", "created_at")
        direction = self.request.GET.get("dir", "desc")
        if query:
            qs = qs.filter(Q(full_name__icontains=query) | Q(email__icontains=query))
        if role:
            qs = qs.filter(role=role)
        if status == "active":
            qs = qs.filter(is_active=True)
        elif status == "inactive":
            qs = qs.filter(is_active=False)

        sort_map = {
            "full_name": "full_name",
            "email": "email",
            "role": "role",
            "is_active": "is_active",
            "last_login": "last_login",
            "created_at": "created_at",
        }
        order_field = sort_map.get(sort, "created_at")
        return qs.order_by(order_field if direction == "asc" else f"-{order_field}")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["role_choices"] = User.Role.choices
        ctx["search_query"] = self.request.GET.get("q", "")
        ctx["selected_role"] = self.request.GET.get("role", "")
        ctx["selected_status"] = self.request.GET.get("status", "")
        ctx["current_sort"] = self.request.GET.get("sort", "created_at")
        ctx["current_dir"] = self.request.GET.get("dir", "desc")
        ctx["total_active"] = User.objects.filter(is_active=True).count()
        ctx["total_inactive"] = User.objects.filter(is_active=False).count()
        return ctx


class UserCreateView(InstitutionalAdminRequiredMixin, View):
    """Admin-only institutional user creation view."""

    template_name = "accounts/user_create.html"

    def get(self, request):
        form = InstitutionalUserCreateForm(actor=request.user)
        return render(request, self.template_name, {"form": form})

    def post(self, request):
        form = InstitutionalUserCreateForm(request.POST, actor=request.user)
        if not form.is_valid():
            messages.error(request, "Please correct the highlighted fields below.")
            return render(request, self.template_name, {"form": form}, status=400)
        new_user = form.save()
        messages.success(request, f"Institutional account created for {new_user.full_name} ({new_user.get_role_display()}).")
        return redirect("accounts:user_list")


class UserToggleActiveView(InstitutionalAdminRequiredMixin, View):
    """Admin-only endpoint to activate or deactivate an institutional user account."""

    http_method_names = ["post"]

    def post(self, request, user_id):
        target = get_object_or_404(User, pk=user_id)
        if not can_manage_user(request.user, target):
            raise PermissionDenied("You cannot modify your own status or a higher-privilege account.")
        target.is_active = not target.is_active
        target.save(update_fields=["is_active", "updated_at"])
        state_label = "activated" if target.is_active else "deactivated"
        messages.success(request, f"Account for {target.email} has been {state_label}.")
        return redirect("accounts:user_list")


class LoginActivityListView(ListView):
    """Role-scoped audit log view."""

    model = LoginActivity
    template_name = "accounts/login_activity.html"
    context_object_name = "activities"
    paginate_by = 20

    def get_queryset(self):
        qs = scope_login_activity_queryset(self.request.user)
        status = self.request.GET.get("status", "").strip()
        email_q = self.request.GET.get("q", "").strip()
        sort = self.request.GET.get("sort", "timestamp")
        direction = self.request.GET.get("dir", "desc")
        if status:
            qs = qs.filter(status=status)
        if email_q:
            qs = qs.filter(attempted_email__icontains=email_q)
        sort_map = {
            "status": "status",
            "attempted_email": "attempted_email",
            "timestamp": "timestamp",
        }
        order_field = sort_map.get(sort, "timestamp")
        return qs.order_by(order_field if direction == "asc" else f"-{order_field}")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["status_choices"] = LoginActivity.Status.choices
        ctx["selected_status"] = self.request.GET.get("status", "")
        ctx["search_query"] = self.request.GET.get("q", "")
        ctx["current_sort"] = self.request.GET.get("sort", "timestamp")
        ctx["current_dir"] = self.request.GET.get("dir", "desc")
        return ctx


class ProfileManagementView(View):
    """Self-service institutional profile viewer and editor across all roles."""

    template_name = "accounts/profile.html"

    def _get_role_profile(self, user: User):
        if user.role == User.Role.STUDENT:
            return getattr(user, "student_profile", None), StudentProfileEditForm
        if user.role in {User.Role.FACULTY, User.Role.HOD}:
            return get_faculty_profile(user), FacultyProfileEditForm
        if user.role == User.Role.PARENT:
            return ParentProfile.objects.filter(user=user).first(), ParentProfileEditForm
        return None, None

    def get(self, request):
        account_form = AccountProfileForm(instance=request.user)
        role_profile, form_cls = self._get_role_profile(request.user)
        role_form = form_cls(instance=role_profile) if (role_profile and form_cls) else None
        return render(
            request,
            self.template_name,
            {
                "account_form": account_form,
                "role_profile": role_profile,
                "role_form": role_form,
                "headed_department": get_hod_department(request.user),
                "linked_wards": scope_students_queryset(request.user) if request.user.role == User.Role.PARENT else None,
            },
        )

    def post(self, request):
        account_form = AccountProfileForm(request.POST, instance=request.user)
        role_profile, form_cls = self._get_role_profile(request.user)
        role_form = form_cls(request.POST, instance=role_profile) if (role_profile and form_cls) else None

        account_valid = account_form.is_valid()
        role_valid = role_form.is_valid() if role_form is not None else True

        if not (account_valid and role_valid):
            messages.error(request, "Please correct the highlighted profile fields.")
            return render(
                request,
                self.template_name,
                {
                    "account_form": account_form,
                    "role_profile": role_profile,
                    "role_form": role_form,
                    "headed_department": get_hod_department(request.user),
                    "linked_wards": scope_students_queryset(request.user) if request.user.role == User.Role.PARENT else None,
                },
                status=400,
            )

        account_form.save()
        if role_form is not None:
            role_form.save()
        messages.success(request, "Your Campus360 profile has been updated.")
        return redirect("accounts:profile")


class GlobalSearchView(View):
    """Full-page permission-filtered global search view."""

    template_name = "accounts/search_results.html"

    def get(self, request):
        query = request.GET.get("q", "").strip()
        results = execute_scoped_search(request.user, query, limit_per_group=15)
        return render(request, self.template_name, results)


class AdminAuditLogListView(InstitutionalAdminRequiredMixin, ListView):
    """Admin-only view displaying institutional CRUD, import, and export audit records."""

    model = AdminAuditLog
    template_name = "accounts/audit_logs.html"
    context_object_name = "audit_logs"
    paginate_by = 20

    def get_queryset(self):
        qs = AdminAuditLog.objects.select_related("actor")
        action = self.request.GET.get("action", "").strip()
        model_name = self.request.GET.get("target_model", "").strip()
        q = self.request.GET.get("q", "").strip()
        if action:
            qs = qs.filter(action=action)
        if model_name:
            qs = qs.filter(target_model=model_name)
        if q:
            qs = qs.filter(Q(summary__icontains=q) | Q(actor__email__icontains=q))
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["action_choices"] = AdminAuditLog.Action.choices
        ctx["selected_action"] = self.request.GET.get("action", "")
        ctx["selected_model"] = self.request.GET.get("target_model", "")
        ctx["search_query"] = self.request.GET.get("q", "")
        return ctx


class SessionManagementView(TemplateView):
    """Current session inspection and active controls."""

    template_name = "accounts/sessions.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        session = self.request.session
        ctx["remember_me_enabled"] = bool(session.get("remember_me", False))
        ctx["expire_at_browser_close"] = session.get_expire_at_browser_close()
        ctx["expiry_date"] = session.get_expiry_date()
        ctx["login_timestamp"] = session.get("login_timestamp", "")
        ctx["recent_activities"] = scope_login_activity_queryset(self.request.user).filter(user=self.request.user)[:8]
        return ctx


class CampusPasswordChangeView(PasswordChangeView):
    """In-app password change view clearing must_change_password flag."""

    form_class = CampusPasswordChangeForm
    template_name = "accounts/password_change.html"
    success_url = reverse_lazy("accounts:dashboard_redirect")

    def form_valid(self, form):
        user = form.save()
        if user.must_change_password:
            user.must_change_password = False
            user.save(update_fields=["must_change_password", "updated_at"])
        update_session_auth_hash(self.request, user)
        messages.success(self.request, "Your password has been updated successfully.")
        return redirect(self.get_success_url())


class CampusPasswordResetView(PasswordResetView):
    form_class = CampusPasswordResetForm
    template_name = "accounts/password_reset_form.html"
    email_template_name = "accounts/password_reset_email.txt"
    subject_template_name = "accounts/password_reset_subject.txt"
    success_url = reverse_lazy("accounts:password_reset_done")


class CampusPasswordResetDoneView(PasswordResetDoneView):
    template_name = "accounts/password_reset_done.html"


class CampusPasswordResetConfirmView(PasswordResetConfirmView):
    form_class = CampusSetPasswordForm
    template_name = "accounts/password_reset_confirm.html"
    success_url = reverse_lazy("accounts:password_reset_complete")


class CampusPasswordResetCompleteView(PasswordResetCompleteView):
    template_name = "accounts/password_reset_complete.html"


class PermissionsMatrixView(TemplateView):
    """Live RBAC permission matrix and institutional isolation boundary overview."""

    template_name = "accounts/permissions.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["role_matrix"] = [
            {
                "role": "Super Admin",
                "scope": "Institution-wide Governance",
                "capabilities": "Full system settings, Super Admin provisioning, user activation, audit logs, and all operational modules.",
            },
            {
                "role": "College Admin",
                "scope": "Institutional Operations",
                "capabilities": "Manage students, faculty, academics, fees, placements, and standard accounts (cannot create/modify Super Admins).",
            },
            {
                "role": "HOD",
                "scope": "Own Department Only",
                "capabilities": "Department curriculum, timetable, faculty allocations, HOD leave approvals, exam verification, and shortage reports.",
            },
            {
                "role": "Faculty",
                "scope": "Assigned Sections & Subjects",
                "capabilities": "Mark/QR attendance, draft exam marks, assignments & study materials, and advisor-level leave approvals.",
            },
            {
                "role": "Student",
                "scope": "Strictly Own Records",
                "capabilities": "Personal attendance calculator, GPA/CGPA marksheet, assignments, timetable, fee receipts, placements, and AI Assistant.",
            },
            {
                "role": "Placement Officer",
                "scope": "Companies & Eligible Cohorts",
                "capabilities": "Company management, placement drives, eligibility evaluation, shortlisting, and cohort placement analytics.",
            },
        ]
        return ctx


class SystemSettingsView(InstitutionalAdminRequiredMixin, TemplateView):
    """Live system configuration, feature flag status, and active academic term controls."""

    template_name = "accounts/system_settings.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        from apps.attendance.models import AttendanceSettings
        from campus360.firebase_client import get_firebase_status

        att_cfg = AttendanceSettings.objects.order_by("-updated_at").first()
        ctx.update(
            {
                "feature_flags": getattr(settings, "CAMPUS360_FEATURES", {}),
                "active_year": AcademicYear.objects.filter(is_current=True).first(),
                "active_semester": Semester.objects.select_related("academic_year").filter(is_current=True).first(),
                "attendance_config": att_cfg,
                "gemini_configured": bool(getattr(settings, "GEMINI_API_KEY", "")),
                "redis_enabled": bool(getattr(settings, "USE_REDIS", False)),
                "language_code": getattr(settings, "LANGUAGE_CODE", "en-us"),
                "firebase_status": get_firebase_status(),
            }
        )
        return ctx


def custom_403_view(request, exception=None):
    """Render an accessible Campus360 403 Forbidden page."""
    return render(request, "errors/403.html", {"exception": exception}, status=403)


def custom_404_view(request, exception=None):
    """Render an accessible Campus360 404 Not Found page."""
    return render(request, "errors/404.html", {"exception": exception}, status=404)


def csrf_failure_view(request, reason=""):
    """Handle CSRF verification failures gracefully without exposing raw debug details."""
    accept = (request.META.get("HTTP_ACCEPT") or "").lower()
    content_type = (request.content_type or "").lower()
    if "application/json" in accept or "application/json" in content_type or request.path == "/auth/google-login/":
        return JsonResponse(
            {"error": "Security verification failed or your session expired. Please refresh the page and try again."},
            status=403,
        )
    return render(
        request,
        "errors/403.html",
        {"exception": "Security verification failed or your session expired. Please reload the page and sign in again."},
        status=403,
    )
