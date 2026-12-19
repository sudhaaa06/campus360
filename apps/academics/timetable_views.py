"""Web views for Smart Timetable Generation, Weekly Class & Faculty Views, Manual Editing & PDF Export."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View

from apps.accounts.models import AdminAuditLog, User
from apps.accounts.permissions import RoleRequiredMixin
from apps.accounts.scoping import (
    get_faculty_profile,
    get_hod_department,
    scope_courses_queryset,
    scope_departments_queryset,
    scope_faculty_queryset,
    scope_sections_queryset,
)
from apps.accounts.services import record_admin_audit
from apps.academics.models import AcademicYear, Section, Semester
from apps.academics.services import get_enrolled_course_context
from apps.academics.timetable_forms import (
    CampusRoomForm,
    FacultyUnavailabilityForm,
    ManualTimetableSlotForm,
    SubjectWeeklyRequirementForm,
    TimetableConfigurationForm,
)
from apps.academics.timetable_models import (
    CampusRoom,
    FacultyUnavailability,
    SubjectWeeklyRequirement,
    TimetableConfiguration,
    TimetableEntry,
)
from apps.academics.timetable_services import (
    build_timetable_grid,
    build_timetable_pdf_bytes,
    build_today_timetable_status,
    get_active_timetable_config,
    scope_timetable_entries_queryset,
    validate_and_save_manual_entry,
)
from apps.academics.timetable_solver import generate_timetable_with_ortools
from apps.faculty.models import FacultyProfile
from apps.students.models import StudentEnrollment

TIMETABLE_ADMIN_ROLES = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD)


def _resolve_timetable_scope(request):
    """Resolve role-scoped timetable filters, exact student enrolled section, live today status & grid."""
    user = request.user
    can_manage = user.is_institutional_admin or user.role == User.Role.HOD

    departments = list(scope_departments_queryset(user).order_by("name"))
    courses_qs = scope_courses_queryset(user).order_by("name")
    academic_years = list(AcademicYear.objects.filter(is_archived=False).order_by("-is_current", "-start_date"))
    semesters_qs = Semester.objects.select_related("academic_year").filter(is_archived=False)

    dept_id = request.GET.get("department", "").strip()
    course_id = request.GET.get("course", "").strip()
    year_id = request.GET.get("year", "").strip()
    sem_id = request.GET.get("semester", "").strip()

    # For Students: lock cleanly onto their real active StudentEnrollment (never pick unrelated section!)
    student_enrollments = []
    active_student_enrollment = None
    if user.role == User.Role.STUDENT:
        student_profile, active_student_enrollment, _, _ = get_enrolled_course_context(user)
        if student_profile is not None:
            student_enrollments = list(
                StudentEnrollment.objects.select_related(
                    "section",
                    "section__course",
                    "section__course__department",
                    "semester",
                    "academic_year",
                )
                .filter(student=student_profile, status=StudentEnrollment.Status.ENROLLED)
                .order_by("-semester__is_current", "-academic_year__is_current", "-enrolled_at")
            )
            if sem_id:
                matched = next((e for e in student_enrollments if str(e.semester_id) == sem_id), None)
                if matched:
                    active_student_enrollment = matched

    # Resolve academic year & semester
    selected_year = next((y for y in academic_years if str(y.pk) == year_id), None)
    if selected_year is None and active_student_enrollment:
        selected_year = active_student_enrollment.academic_year
    elif selected_year is None:
        selected_year = next((y for y in academic_years if y.is_current), academic_years[0] if academic_years else None)

    if selected_year is not None:
        semesters = list(semesters_qs.filter(academic_year=selected_year).order_by("-is_current", "number"))
    else:
        semesters = list(semesters_qs.order_by("-is_current", "-number"))

    semester = next((s for s in semesters if str(s.pk) == sem_id), None)
    if semester is None and sem_id:
        semester = semesters_qs.filter(pk=sem_id).first()
        if semester and selected_year is None:
            selected_year = semester.academic_year
    if semester is None and active_student_enrollment:
        semester = active_student_enrollment.semester
    if semester is None:
        semester = (
            Semester.objects.filter(is_current=True, is_archived=False).first()
            or (semesters[0] if semesters else Semester.objects.filter(is_archived=False).first())
        )

    if dept_id:
        courses_qs = courses_qs.filter(department_id=dept_id)
    courses = list(courses_qs)

    sections_qs = scope_sections_queryset(user)
    if semester is not None:
        sections_qs = sections_qs.filter(semester=semester)
    if dept_id:
        sections_qs = sections_qs.filter(course__department_id=dept_id)
    if course_id:
        sections_qs = sections_qs.filter(course_id=course_id)
    sections = list(sections_qs.order_by("course__code", "name"))
    if not sections and user.role != User.Role.STUDENT:
        # Broaden only within authorized department/course if semester has no sections yet
        sections = list(scope_sections_queryset(user).order_by("course__code", "name"))

    faculty_qs = scope_faculty_queryset(user).select_related("user")
    if dept_id:
        faculty_qs = faculty_qs.filter(department_id=dept_id)
    faculty_list = list(faculty_qs.order_by("employee_id"))

    mode = request.GET.get("mode", "").strip().lower()
    if not mode:
        mode = "faculty" if user.role == User.Role.FACULTY else "section"
    if user.role in {User.Role.STUDENT, User.Role.PARENT}:
        mode = "section"

    selected_section = None
    selected_faculty = None
    scoped_entries = scope_timetable_entries_queryset(user)
    if semester is not None:
        scoped_entries = scoped_entries.filter(semester=semester)

    if mode == "faculty":
        fac_id = request.GET.get("faculty", "").strip()
        if fac_id and any(str(f.pk) == fac_id for f in faculty_list):
            selected_faculty = next(f for f in faculty_list if str(f.pk) == fac_id)
        elif user.role == User.Role.FACULTY:
            selected_faculty = get_faculty_profile(user)
        elif faculty_list:
            selected_faculty = faculty_list[0]
        if selected_faculty is not None:
            entries = list(scoped_entries.filter(faculty=selected_faculty))
            dept = selected_faculty.department
        else:
            entries = []
            dept = None
    else:
        sec_id = request.GET.get("section", "").strip()
        if user.role == User.Role.STUDENT and active_student_enrollment is not None:
            selected_section = active_student_enrollment.section
            if not semester:
                semester = active_student_enrollment.semester
        elif sec_id and any(str(s.pk) == sec_id for s in sections):
            selected_section = next(s for s in sections if str(s.pk) == sec_id)
        elif sections:
            selected_section = sections[0]
        if selected_section is not None:
            entries = list(scoped_entries.filter(section=selected_section))
            dept = selected_section.course.department
        else:
            entries = []
            dept = next((d for d in departments if str(d.pk) == dept_id), None)

    config = get_active_timetable_config(
        semester=semester,
        department=dept,
        published_only=not can_manage,
    )
    is_published = bool(config and (config.is_published or can_manage))
    grid = build_timetable_grid(config, entries) if (config and is_published) else {"period_slots": [], "rows": []}
    today_status = build_today_timetable_status(config, entries) if (config and is_published and entries) else None
    has_timetable = bool(config and is_published and entries)

    return {
        "semester": semester,
        "semesters": semesters or list(Semester.objects.filter(is_archived=False).order_by("-is_current", "-number")),
        "academic_years": academic_years,
        "selected_year": selected_year,
        "departments": departments,
        "courses": courses,
        "selected_department": dept_id,
        "selected_course": course_id,
        "config": config if is_published else None,
        "mode": mode,
        "sections": sections,
        "faculty_list": faculty_list,
        "selected_section": selected_section,
        "selected_faculty": selected_faculty,
        "active_student_enrollment": active_student_enrollment,
        "entries": entries,
        "grid": grid,
        "today_status": today_status,
        "has_timetable": has_timetable,
    }


class TimetableWeeklyView(View):
    """Display Today's live timetable + weekly class or faculty timetable grid with generation/edit shortcuts."""

    template_name = "academics/timetable_weekly.html"

    def get(self, request):
        ctx = _resolve_timetable_scope(request)
        ctx["can_manage"] = (
            request.user.is_institutional_admin or request.user.role == User.Role.HOD
        )
        ctx["manual_form"] = ManualTimetableSlotForm(
            initial={"section": ctx["selected_section"]} if ctx["selected_section"] else None
        )
        return render(request, self.template_name, ctx)


class TimetablePDFExportView(View):
    """Export current scoped class or faculty weekly timetable as landscape PDF."""

    def get(self, request):
        ctx = _resolve_timetable_scope(request)
        if not ctx["config"]:
            messages.warning(request, "Timetable has not been published for this semester yet.")
            return redirect("academics:timetable")

        if ctx["mode"] == "faculty" and ctx["selected_faculty"]:
            title = f"FACULTY TIMETABLE - {ctx['selected_faculty'].user.full_name}"
            subtitle = f"Employee ID: {ctx['selected_faculty'].employee_id} | {ctx['semester']}"
            fname = f"timetable_{ctx['selected_faculty'].employee_id}.pdf"
        elif ctx["selected_section"]:
            title = f"CLASS TIMETABLE - {ctx['selected_section'].name}"
            subtitle = f"{ctx['selected_section'].course.name} | {ctx['semester']}"
            fname = f"timetable_{ctx['selected_section'].name}.pdf"
        else:
            title = "CAMPUS360 TIMETABLE"
            subtitle = str(ctx["semester"] or "")
            fname = "timetable.pdf"

        pdf_bytes = build_timetable_pdf_bytes(title=title, subtitle=subtitle, grid=ctx["grid"])
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="{fname}"'
        return response


class TimetableGenerateView(RoleRequiredMixin, View):
    """Run OR-Tools CP-SAT constraint solver for selected section(s) and report blockers on failure."""

    allowed_roles = TIMETABLE_ADMIN_ROLES

    def post(self, request):
        config_id = request.POST.get("config_id", "").strip()
        config = get_object_or_404(TimetableConfiguration, pk=config_id) if config_id else get_active_timetable_config()
        if config is None:
            messages.error(request, "Configure a Timetable Configuration (working days, periods & breaks) first.")
            return redirect("academics:timetable_setup")

        sec_ids = request.POST.getlist("section_ids")
        allowed_sections = scope_sections_queryset(request.user).filter(semester=config.semester)
        if sec_ids:
            target_sections = list(allowed_sections.filter(pk__in=sec_ids))
        else:
            target_sections = list(allowed_sections)

        result = generate_timetable_with_ortools(
            configuration=config,
            sections=target_sections,
            actor=request.user,
        )
        if result["success"]:
            record_admin_audit(
                request,
                actor=request.user,
                action=AdminAuditLog.Action.CREATE,
                target_model="TimetableEntry",
                target_id=str(config.pk),
                summary=f"OR-Tools ({result['solver_status']}) generated {result['created_count']} timetable slots",
            )
            messages.success(
                request,
                f"Generated conflict-free timetable ({result['created_count']} class slots via OR-Tools {result['solver_status']}).",
            )
            return redirect("academics:timetable")

        for blocker in result["blockers"]:
            messages.error(request, f"Constraint Blocker: {blocker}")
        return render(
            request,
            "academics/timetable_weekly.html",
            {
                **_resolve_timetable_scope(request),
                "can_manage": True,
                "generation_blockers": result["blockers"],
                "solver_status": result["solver_status"],
                "manual_form": ManualTimetableSlotForm(),
            },
            status=400,
        )


class TimetableManualSlotView(RoleRequiredMixin, View):
    """Add, update, or delete a single timetable slot manually with conflict validation."""

    allowed_roles = TIMETABLE_ADMIN_ROLES

    def post(self, request):
        if request.POST.get("delete_entry_id"):
            entry = get_object_or_404(TimetableEntry, pk=request.POST["delete_entry_id"])
            if request.user.role == User.Role.HOD:
                dept = get_hod_department(request.user)
                if not dept or entry.section.course.department_id != dept.pk:
                    raise PermissionDenied("HODs can only modify timetable slots within their department.")
            entry.delete()
            messages.success(request, "Timetable slot removed.")
            return redirect("academics:timetable")

        form = ManualTimetableSlotForm(request.POST)
        if not form.is_valid():
            messages.error(request, "Invalid manual slot parameters.")
            return redirect("academics:timetable")

        sec = form.cleaned_data["section"]
        if request.user.role == User.Role.HOD:
            dept = get_hod_department(request.user)
            if not dept or sec.course.department_id != dept.pk:
                raise PermissionDenied("HODs can only modify timetable slots within their department.")

        config = get_active_timetable_config(semester=sec.semester, department=sec.course.department)
        if config is None:
            messages.error(request, "No active TimetableConfiguration for this semester.")
            return redirect("academics:timetable_setup")

        existing = None
        if request.POST.get("entry_id"):
            existing = get_object_or_404(TimetableEntry, pk=request.POST["entry_id"])

        try:
            validate_and_save_manual_entry(
                configuration=config,
                section=sec,
                subject=form.cleaned_data["subject"],
                faculty=form.cleaned_data["faculty"],
                room=form.cleaned_data["room"],
                day_of_week=form.cleaned_data["day_of_week"],
                period_number=form.cleaned_data["period_number"],
                existing_entry=existing,
                actor=request.user,
                request=request,
            )
            messages.success(request, f"Saved manual timetable slot for {sec.name}.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
            return render(
                request,
                "academics/timetable_weekly.html",
                {
                    **_resolve_timetable_scope(request),
                    "can_manage": True,
                    "manual_form": form,
                    "generation_blockers": list(exc.messages),
                },
                status=400,
            )
        return redirect(f"{request.build_absolute_uri('/academics/timetable/')}?section={sec.pk}")


class TimetableSetupView(RoleRequiredMixin, View):
    """Manage Campus Rooms/Labs, Working Days & Breaks, Weekly Hours, and Faculty Unavailability."""

    allowed_roles = TIMETABLE_ADMIN_ROLES
    template_name = "academics/timetable_setup.html"

    def _context(self, user):
        return {
            "rooms": CampusRoom.objects.filter(is_archived=False).order_by("room_type", "code"),
            "configs": TimetableConfiguration.objects.select_related("semester", "department").all(),
            "unavailabilities": FacultyUnavailability.objects.select_related("faculty__user").all()[:30],
            "requirements": SubjectWeeklyRequirement.objects.select_related("section", "subject", "semester").all()[:40],
            "sections": scope_sections_queryset(user),
            "room_form": CampusRoomForm(),
            "config_form": TimetableConfigurationForm(),
            "unavail_form": FacultyUnavailabilityForm(),
            "req_form": SubjectWeeklyRequirementForm(),
        }

    def get(self, request):
        return render(request, self.template_name, self._context(request.user))

    def post(self, request):
        kind = request.POST.get("form_kind")
        if kind == "room":
            form = CampusRoomForm(request.POST)
            if form.is_valid():
                form.save()
                messages.success(request, "Saved classroom / laboratory room.")
            else:
                messages.error(request, f"Room error: {form.errors.as_text()}")
        elif kind == "config":
            form = TimetableConfigurationForm(request.POST)
            if form.is_valid():
                form.save()
                messages.success(request, "Saved timetable week & break configuration.")
            else:
                messages.error(request, f"Configuration error: {form.errors.as_text()}")
        elif kind == "unavailability":
            form = FacultyUnavailabilityForm(request.POST)
            if form.is_valid():
                form.save()
                messages.success(request, "Recorded faculty unavailability slot.")
            else:
                messages.error(request, f"Unavailability error: {form.errors.as_text()}")
        elif kind == "requirement":
            form = SubjectWeeklyRequirementForm(request.POST)
            if form.is_valid():
                SubjectWeeklyRequirement.objects.update_or_create(
                    section=form.cleaned_data["section"],
                    subject=form.cleaned_data["subject"],
                    semester=form.cleaned_data["semester"],
                    defaults={
                        "weekly_hours": form.cleaned_data["weekly_hours"],
                        "requires_lab": form.cleaned_data["requires_lab"],
                        "consecutive_periods": form.cleaned_data["consecutive_periods"],
                    },
                )
                messages.success(request, "Updated weekly subject-hour requirement.")
            else:
                messages.error(request, f"Requirement error: {form.errors.as_text()}")
        return redirect("academics:timetable_setup")
