"""Web views for Academic Management, Enrollments, Allocations, and Calendar/Holidays."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View
from django.views.generic import DetailView, TemplateView

from apps.academics.forms import (
    AcademicEventForm,
    AcademicYearForm,
    CourseForm,
    DepartmentForm,
    FacultyAllocationForm,
    SectionForm,
    SemesterForm,
    StudentEnrollmentForm,
    SubjectForm,
)
from apps.academics.models import (
    AcademicEvent,
    AcademicYear,
    Course,
    Department,
    Section,
    Semester,
    Subject,
)
from apps.accounts.models import AdminAuditLog, User
from apps.accounts.permissions import InstitutionalAdminRequiredMixin, RoleRequiredMixin
from apps.accounts.scoping import (
    get_hod_department,
    scope_assignments_queryset,
    scope_courses_queryset,
    scope_departments_queryset,
    scope_enrollments_queryset,
    scope_sections_queryset,
    scope_subjects_queryset,
)
from apps.accounts.services import record_admin_audit
from apps.faculty.models import FacultySubjectAssignment
from apps.students.models import StudentEnrollment


class AcademicsOverviewView(TemplateView):
    """Role-scoped Academic Management hub covering departments, courses, subjects, sections, and calendar."""

    template_name = "academics/overview.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        show_archived = self.request.GET.get("archived") == "1" and user.is_institutional_admin
        ctx["show_archived"] = show_archived
        ctx["departments"] = scope_departments_queryset(user, include_archived=show_archived).annotate(
            course_count=Count("courses", distinct=True),
            student_count=Count("students", filter=Q(students__is_archived=False), distinct=True),
        )
        ctx["courses"] = scope_courses_queryset(user, include_archived=show_archived)
        ctx["subjects"] = scope_subjects_queryset(user, include_archived=show_archived)
        ctx["sections"] = scope_sections_queryset(user, include_archived=show_archived).annotate(
            enrolled_count=Count("enrollments", filter=Q(enrollments__status="ENROLLED"), distinct=True)
        )
        years_qs = AcademicYear.objects.all()
        semesters_qs = Semester.objects.select_related("academic_year").all()
        if not show_archived:
            years_qs = years_qs.filter(is_archived=False)
            semesters_qs = semesters_qs.filter(is_archived=False)
        ctx["academic_years"] = years_qs
        ctx["semesters"] = semesters_qs
        ctx["upcoming_events"] = AcademicEvent.objects.filter(is_archived=False).select_related("academic_year", "department")[:5]
        return ctx


class DepartmentDetailView(DetailView):
    """Department detail view enforcing strict HOD/role scope (returns 403 outside scope)."""

    model = Department
    template_name = "academics/department_detail.html"
    context_object_name = "department"

    def get_object(self, queryset=None):
        include_archived = self.request.user.is_institutional_admin
        department = get_object_or_404(Department.objects.select_related("hod"), pk=self.kwargs["pk"])
        if not scope_departments_queryset(self.request.user, include_archived=include_archived).filter(pk=department.pk).exists():
            raise PermissionDenied("You do not have permission to view this department.")
        return department

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        dept = self.object
        ctx["courses"] = scope_courses_queryset(self.request.user).filter(department=dept)
        ctx["sections"] = scope_sections_queryset(self.request.user).filter(course__department=dept)
        ctx["subjects"] = scope_subjects_queryset(self.request.user).filter(department=dept)
        return ctx


class SectionDetailView(DetailView):
    """Section detail view enforcing strict Faculty/HOD/Student/Parent scope."""

    model = Section
    template_name = "academics/section_detail.html"
    context_object_name = "section"

    def get_object(self, queryset=None):
        include_archived = self.request.user.is_institutional_admin
        section = get_object_or_404(
            Section.objects.select_related("course", "course__department", "academic_year", "semester", "class_advisor__user"),
            pk=self.kwargs["pk"],
        )
        if not scope_sections_queryset(self.request.user, include_archived=include_archived).filter(pk=section.pk).exists():
            raise PermissionDenied("You do not have permission to access this section.")
        return section

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["enrollments"] = scope_enrollments_queryset(self.request.user).filter(section=self.object)
        ctx["assignments"] = scope_assignments_queryset(self.request.user).filter(section=self.object)
        return ctx


class BaseAcademicEntityFormView(InstitutionalAdminRequiredMixin, View):
    """Reusable Admin-only Create/Edit handler for Academic Structure models."""

    template_name = "academics/entity_form.html"
    model_cls = None
    form_cls = None
    entity_label = ""
    redirect_url_name = "academics:overview"

    def get_instance(self, pk=None):
        return get_object_or_404(self.model_cls, pk=pk) if pk else None

    def get(self, request, pk=None):
        instance = self.get_instance(pk)
        form = self.form_cls(instance=instance)
        return render(
            request,
            self.template_name,
            {
                "form": form,
                "entity_label": self.entity_label,
                "is_edit": bool(instance),
                "cancel_url": reverse(self.redirect_url_name),
            },
        )

    @transaction.atomic
    def post(self, request, pk=None):
        instance = self.get_instance(pk)
        form = self.form_cls(request.POST, instance=instance)
        if not form.is_valid():
            messages.error(request, f"Please correct the highlighted {self.entity_label.lower()} fields.")
            return render(
                request,
                self.template_name,
                {
                    "form": form,
                    "entity_label": self.entity_label,
                    "is_edit": bool(instance),
                    "cancel_url": reverse(self.redirect_url_name),
                },
                status=400,
            )
        obj = form.save()
        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.UPDATE if instance else AdminAuditLog.Action.CREATE,
            target_model=self.model_cls.__name__,
            target_id=str(obj.pk),
            summary=f"{'Updated' if instance else 'Created'} {self.entity_label}: {obj}",
        )
        messages.success(request, f"{self.entity_label} '{obj}' saved successfully.")
        return redirect(self.redirect_url_name)


class BaseAcademicArchiveToggleView(InstitutionalAdminRequiredMixin, View):
    """Reusable Admin-only soft archive/restore POST endpoint for Academic models."""

    http_method_names = ["post"]
    model_cls = None
    entity_label = ""
    redirect_url_name = "academics:overview"

    @transaction.atomic
    def post(self, request, pk):
        obj = get_object_or_404(self.model_cls, pk=pk)
        obj.is_archived = not obj.is_archived
        update_fields = ["is_archived", "updated_at"]
        if hasattr(obj, "is_active"):
            obj.is_active = not obj.is_archived
            update_fields.append("is_active")
        obj.save(update_fields=update_fields)

        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.ARCHIVE if obj.is_archived else AdminAuditLog.Action.RESTORE,
            target_model=self.model_cls.__name__,
            target_id=str(obj.pk),
            summary=f"{'Archived' if obj.is_archived else 'Restored'} {self.entity_label}: {obj}",
        )
        messages.success(request, f"{self.entity_label} '{obj}' {'archived' if obj.is_archived else 'restored'}.")
        return redirect(self.redirect_url_name)


class SemesterSetCurrentView(InstitutionalAdminRequiredMixin, View):
    """Set a semester (and its parent AcademicYear) as current."""

    http_method_names = ["post"]

    @transaction.atomic
    def post(self, request, pk):
        sem = get_object_or_404(Semester.objects.select_related("academic_year"), pk=pk)
        Semester.objects.filter(is_current=True).update(is_current=False)
        sem.is_current = True
        sem.save(update_fields=["is_current", "updated_at"])
        sem.academic_year.is_current = True
        sem.academic_year.save()
        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.UPDATE,
            target_model="Semester",
            target_id=str(sem.pk),
            summary=f"Set current semester to {sem}",
        )
        messages.success(request, f"{sem} is now the active semester.")
        return redirect("academics:overview")


class EnrollmentManageView(RoleRequiredMixin, View):
    """Manage student section enrollments (Admin or HOD within department)."""

    allowed_roles = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD)
    template_name = "academics/enrollments.html"

    def get(self, request):
        enrollments = scope_enrollments_queryset(request.user)
        q = request.GET.get("q", "").strip()
        if q:
            enrollments = enrollments.filter(
                Q(student__register_number__icontains=q)
                | Q(student__user__full_name__icontains=q)
                | Q(section__name__icontains=q)
            )
        form = StudentEnrollmentForm()
        if request.user.role == User.Role.HOD:
            dept = get_hod_department(request.user)
            if dept:
                form.fields["student"].queryset = form.fields["student"].queryset.filter(department=dept)
                form.fields["section"].queryset = form.fields["section"].queryset.filter(course__department=dept)
        return render(
            request,
            self.template_name,
            {"enrollments": enrollments[:50], "form": form, "search_query": q},
        )

    @transaction.atomic
    def post(self, request):
        form = StudentEnrollmentForm(request.POST)
        if not form.is_valid():
            messages.error(request, "Please correct the highlighted enrollment fields.")
            return render(
                request,
                self.template_name,
                {"enrollments": scope_enrollments_queryset(request.user)[:50], "form": form, "search_query": ""},
                status=400,
            )

        data = form.cleaned_data
        if request.user.role == User.Role.HOD:
            dept = get_hod_department(request.user)
            if not dept or data["student"].department_id != dept.id or data["section"].course.department_id != dept.id:
                raise PermissionDenied("HODs can only enroll students within their own department.")

        enrollment, created = StudentEnrollment.objects.update_or_create(
            student=data["student"],
            semester=data["semester"],
            defaults={
                "section": data["section"],
                "academic_year": data["academic_year"],
                "status": data["status"],
            },
        )
        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.ASSIGN,
            target_model="StudentEnrollment",
            target_id=str(enrollment.pk),
            summary=f"{'Enrolled' if created else 'Updated enrollment for'} {enrollment.student.register_number} in {enrollment.section.name}",
        )
        messages.success(request, f"Enrollment saved for {enrollment.student.register_number} → {enrollment.section.name}.")
        return redirect("academics:enrollments")


class AllocationManageView(RoleRequiredMixin, View):
    """Manage faculty subject & section allocations (Admin or HOD within department)."""

    allowed_roles = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD)
    template_name = "academics/allocations.html"

    def get(self, request):
        allocations = scope_assignments_queryset(request.user)
        q = request.GET.get("q", "").strip()
        if q:
            allocations = allocations.filter(
                Q(faculty__user__full_name__icontains=q)
                | Q(subject__code__icontains=q)
                | Q(section__name__icontains=q)
            )
        form = FacultyAllocationForm()
        if request.user.role == User.Role.HOD:
            dept = get_hod_department(request.user)
            if dept:
                form.fields["faculty"].queryset = form.fields["faculty"].queryset.filter(department=dept)
                form.fields["subject"].queryset = form.fields["subject"].queryset.filter(department=dept)
                form.fields["section"].queryset = form.fields["section"].queryset.filter(course__department=dept)
        return render(
            request,
            self.template_name,
            {"allocations": allocations[:50], "form": form, "search_query": q},
        )

    @transaction.atomic
    def post(self, request):
        form = FacultyAllocationForm(request.POST)
        if not form.is_valid():
            messages.error(request, "Please correct the highlighted allocation fields.")
            return render(
                request,
                self.template_name,
                {"allocations": scope_assignments_queryset(request.user)[:50], "form": form, "search_query": ""},
                status=400,
            )

        data = form.cleaned_data
        if request.user.role == User.Role.HOD:
            dept = get_hod_department(request.user)
            if not dept or data["section"].course.department_id != dept.id:
                raise PermissionDenied("HODs can only allocate subjects within their own department.")

        allocation, created = FacultySubjectAssignment.objects.update_or_create(
            faculty=data["faculty"],
            subject=data["subject"],
            section=data["section"],
            semester=data["semester"],
            defaults={
                "academic_year": data["academic_year"],
                "is_primary": data["is_primary"],
                "is_active": data["is_active"],
            },
        )
        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.ASSIGN,
            target_model="FacultySubjectAssignment",
            target_id=str(allocation.pk),
            summary=f"{'Assigned' if created else 'Updated'} {allocation.faculty.employee_id} to {allocation.subject.code} ({allocation.section.name})",
        )
        messages.success(request, f"Saved allocation: {allocation.faculty.user.full_name} → {allocation.subject.code}.")
        return redirect("academics:allocations")


class AcademicCalendarView(View):
    """Academic Calendar & Holiday Management (visible to all roles; Admin/HOD writable)."""

    template_name = "academics/calendar.html"

    def get(self, request):
        events = AcademicEvent.objects.select_related("academic_year", "semester", "department").filter(is_archived=False)
        q = request.GET.get("q", "").strip()
        event_type = request.GET.get("event_type", "").strip()
        year_id = request.GET.get("academic_year", "").strip()
        holidays_only = request.GET.get("holidays") == "1"

        if q:
            events = events.filter(Q(title__icontains=q) | Q(description__icontains=q))
        if event_type:
            events = events.filter(event_type=event_type)
        if year_id:
            events = events.filter(academic_year_id=year_id)
        if holidays_only:
            events = events.filter(is_holiday=True)

        can_manage = request.user.is_institutional_admin or request.user.role == User.Role.HOD
        form = AcademicEventForm() if can_manage else None
        if form and request.user.role == User.Role.HOD:
            dept = get_hod_department(request.user)
            if dept:
                form.fields["department"].queryset = Department.objects.filter(pk=dept.pk)
                form.fields["department"].initial = dept
                form.fields["department"].empty_label = None

        return render(
            request,
            self.template_name,
            {
                "events": events,
                "form": form,
                "can_manage": can_manage,
                "academic_years": AcademicYear.objects.filter(is_archived=False),
                "event_types": AcademicEvent.EventType.choices,
                "search_query": q,
                "selected_type": event_type,
                "selected_year": year_id,
                "holidays_only": holidays_only,
            },
        )

    @transaction.atomic
    def post(self, request):
        if not (request.user.is_institutional_admin or request.user.role == User.Role.HOD):
            raise PermissionDenied("You are not authorized to modify the academic calendar.")
        form = AcademicEventForm(request.POST)
        if not form.is_valid():
            messages.error(request, "Please correct the highlighted calendar event fields.")
            return render(
                request,
                self.template_name,
                {
                    "events": AcademicEvent.objects.filter(is_archived=False),
                    "form": form,
                    "can_manage": True,
                    "academic_years": AcademicYear.objects.filter(is_archived=False),
                    "event_types": AcademicEvent.EventType.choices,
                },
                status=400,
            )

        event = form.save(commit=False)
        if request.user.role == User.Role.HOD:
            dept = get_hod_department(request.user)
            if not dept or event.department_id != dept.id:
                raise PermissionDenied("HODs can only create calendar events for their own department.")
        event.save()
        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.CREATE,
            target_model="AcademicEvent",
            target_id=str(event.pk),
            summary=f"Added calendar {'holiday' if event.is_holiday else 'event'}: {event.title}",
        )
        messages.success(request, f"Calendar entry '{event.title}' added.")
        return redirect("academics:calendar")
