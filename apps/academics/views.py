"""Web views for Academic Management, Enrollments, Allocations, and Calendar/Holidays."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views import View
from django.views.generic import DetailView, TemplateView

from apps.academics.forms import (
    AcademicEventForm,
    AcademicYearForm,
    CourseForm,
    CurriculumCSVImportForm,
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
from apps.academics.services import (
    CATEGORY_ARTS_SCIENCE,
    CATEGORY_ENGINEERING,
    CATEGORY_POSTGRADUATE,
    COURSE_CATEGORY_LABELS,
    CURRICULUM_CSV_COLUMNS,
    build_course_semester_cards,
    build_subject_detail_context,
    classify_course_category,
    get_catalogue_courses_queryset,
    get_catalogue_subjects_queryset,
    get_enrolled_course_context,
    parse_and_import_curriculum_csv,
    pick_course_icon,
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
        initial = {}
        if instance is None:
            for key in ("course", "department", "semester_number", "academic_year", "semester"):
                val = request.GET.get(key)
                if val:
                    initial[key] = val
        form = self.form_cls(instance=instance, initial=initial or None)
        return render(
            request,
            self.template_name,
            {
                "form": form,
                "entity_label": self.entity_label,
                "is_edit": bool(instance),
                "cancel_url": request.GET.get("next") or reverse(self.redirect_url_name),
            },
        )

    @transaction.atomic
    def post(self, request, pk=None):
        instance = self.get_instance(pk)
        form = self.form_cls(request.POST, request.FILES, instance=instance)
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


class DepartmentListView(TemplateView):
    """Dedicated Departments directory with HOD info, counts, search, and admin management."""

    template_name = "academics/departments.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        show_archived = self.request.GET.get("archived") == "1" and user.is_institutional_admin
        q = self.request.GET.get("q", "").strip()
        qs = scope_departments_queryset(user, include_archived=show_archived).annotate(
            course_count=Count("courses", filter=Q(courses__is_archived=False), distinct=True),
            subject_count=Count("subjects", filter=Q(subjects__is_archived=False), distinct=True),
            student_count=Count("students", filter=Q(students__is_archived=False), distinct=True),
        )
        if q:
            qs = qs.filter(Q(code__icontains=q) | Q(name__icontains=q) | Q(short_name__icontains=q))
        ctx.update(
            {
                "departments": qs,
                "search_query": q,
                "show_archived": show_archived,
            }
        )
        return ctx


class CourseListView(TemplateView):
    """Interactive Course Catalogue grouped by Engineering & Technology, Arts & Science, and Postgraduate."""

    template_name = "academics/courses.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        q = self.request.GET.get("q", "").strip()
        dept_id = self.request.GET.get("department", "").strip()
        level = self.request.GET.get("level", "").strip().upper()
        category = self.request.GET.get("category", "").strip().upper()
        view_mode = self.request.GET.get("view", "grid").strip().lower()
        if view_mode not in {"grid", "list"}:
            view_mode = "grid"
        show_archived = self.request.GET.get("archived") == "1" and user.is_institutional_admin

        qs = get_catalogue_courses_queryset(user, include_archived=show_archived)
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(code__icontains=q) | Q(department__name__icontains=q))
        if dept_id:
            qs = qs.filter(department_id=dept_id)
        if level in {Course.DegreeLevel.UG, Course.DegreeLevel.PG, Course.DegreeLevel.PHD}:
            qs = qs.filter(degree_level=level)

        _, _, enrolled_course, current_sem_num = get_enrolled_course_context(user)
        cards = []
        grouped: dict[str, list[dict]] = {
            CATEGORY_ENGINEERING: [],
            CATEGORY_ARTS_SCIENCE: [],
            CATEGORY_POSTGRADUATE: [],
        }
        for course in qs:
            cat = classify_course_category(course)
            if category and category != cat:
                continue
            item = {
                "course": course,
                "category_key": cat,
                "category_label": COURSE_CATEGORY_LABELS.get(cat, "Programmes"),
                "icon_name": pick_course_icon(course),
                "is_my_course": bool(enrolled_course and enrolled_course.pk == course.pk),
                "current_semester_number": current_sem_num if (enrolled_course and enrolled_course.pk == course.pk) else None,
            }
            cards.append(item)
            grouped.setdefault(cat, []).append(item)

        category_sections = [
            {"key": key, "label": COURSE_CATEGORY_LABELS[key], "items": grouped[key]}
            for key in (CATEGORY_ENGINEERING, CATEGORY_ARTS_SCIENCE, CATEGORY_POSTGRADUATE)
            if grouped[key]
        ]

        ctx.update(
            {
                "course_cards": cards,
                "category_sections": category_sections,
                "departments": Department.objects.filter(is_archived=False, is_active=True).order_by("name"),
                "enrolled_course": enrolled_course,
                "search_query": q,
                "selected_department": dept_id,
                "selected_level": level,
                "selected_category": category,
                "view_mode": view_mode,
                "show_archived": show_archived,
                "can_manage": user.is_institutional_admin or user.role == User.Role.HOD,
            }
        )
        return ctx


class CourseDetailView(DetailView):
    """Interactive Semester Selection screen for a specific Course (1..course.total_semesters)."""

    model = Course
    template_name = "academics/course_detail.html"
    context_object_name = "course"

    def get_object(self, queryset=None):
        qs = Course.objects.select_related("department")
        if not self.request.user.is_institutional_admin:
            qs = qs.filter(is_archived=False, is_active=True)
        return get_object_or_404(qs, pk=self.kwargs["pk"])

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        course = self.object
        student_profile, _, enrolled_course, current_sem_num = get_enrolled_course_context(self.request.user)
        semesters, year_groups = build_course_semester_cards(
            course,
            student_profile=student_profile,
            current_semester_number=current_sem_num,
        )
        ctx.update(
            {
                "icon_name": pick_course_icon(course),
                "category_label": COURSE_CATEGORY_LABELS.get(classify_course_category(course), "Programme"),
                "semesters": semesters,
                "year_groups": year_groups,
                "is_my_course": bool(enrolled_course and enrolled_course.pk == course.pk),
                "current_semester_number": current_sem_num if (enrolled_course and enrolled_course.pk == course.pk) else None,
                "can_manage": self.request.user.is_institutional_admin or self.request.user.role == User.Role.HOD,
            }
        )
        return ctx


class CourseSemesterSubjectsView(TemplateView):
    """Subjects belonging strictly to a selected Course and Semester number."""

    template_name = "academics/course_semester_subjects.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        course_qs = Course.objects.select_related("department")
        if not self.request.user.is_institutional_admin:
            course_qs = course_qs.filter(is_archived=False, is_active=True)
        course = get_object_or_404(course_qs, pk=self.kwargs["pk"])

        total_sems = max(1, int(course.total_semesters or 8))
        sem_num = int(self.kwargs["semester_number"])
        if sem_num < 1 or sem_num > total_sems:
            raise Http404("Requested semester does not exist for this programme.")

        q = self.request.GET.get("q", "").strip()
        subj_type = self.request.GET.get("type", "").strip().upper()
        subjects_qs = get_catalogue_subjects_queryset(course=course, semester_number=sem_num)
        if q:
            subjects_qs = subjects_qs.filter(Q(code__icontains=q) | Q(name__icontains=q))
        if subj_type:
            subjects_qs = subjects_qs.filter(subject_type=subj_type)
        subjects = list(subjects_qs)

        # Attach real assigned faculty names (never fabricated) for active allocations
        _, active_enrollment, enrolled_course, current_sem_num = get_enrolled_course_context(self.request.user)
        alloc_qs = FacultySubjectAssignment.objects.filter(
            subject__in=subjects,
            is_active=True,
        ).select_related("faculty__user", "section")
        if self.request.user.role == User.Role.STUDENT and active_enrollment:
            sec_allocs = list(alloc_qs.filter(section=active_enrollment.section))
            fallback_allocs = list(alloc_qs.filter(section__course=course))
        else:
            sec_allocs = list(alloc_qs)
            fallback_allocs = sec_allocs

        faculty_map: dict[str, list[str]] = {}
        for alloc in sec_allocs or fallback_allocs:
            names = faculty_map.setdefault(str(alloc.subject_id), [])
            fn = alloc.faculty.user.full_name
            if fn not in names:
                names.append(fn)

        subject_rows = [
            {"subject": s, "faculty_names": faculty_map.get(str(s.pk), [])}
            for s in subjects
        ]
        total_credits = sum((s.credits for s in subjects), 0)

        ctx.update(
            {
                "course": course,
                "semester_number": sem_num,
                "semester_range": list(range(1, total_sems + 1)),
                "subject_rows": subject_rows,
                "total_credits": total_credits,
                "subject_types": Subject.SubjectType.choices,
                "search_query": q,
                "selected_type": subj_type,
                "is_current_enrolled_semester": bool(
                    enrolled_course and enrolled_course.pk == course.pk and current_sem_num == sem_num
                ),
                "can_manage": self.request.user.is_institutional_admin or self.request.user.role == User.Role.HOD,
            }
        )
        return ctx


class SubjectListView(TemplateView):
    """Searchable & filterable institutional Subjects catalog across courses, semesters, and categories."""

    template_name = "academics/subjects.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        q = self.request.GET.get("q", "").strip()
        course_id = self.request.GET.get("course", "").strip()
        sem_num_raw = self.request.GET.get("semester", "").strip()
        subj_type = self.request.GET.get("type", "").strip().upper()
        show_archived = self.request.GET.get("archived") == "1" and user.is_institutional_admin

        qs = get_catalogue_subjects_queryset(include_archived=show_archived)
        if not course_id:
            _, _, enrolled_course, _ = get_enrolled_course_context(user)
        else:
            enrolled_course = None

        if course_id:
            qs = qs.filter(course_id=course_id)
        if sem_num_raw.isdigit():
            qs = qs.filter(semester_number=int(sem_num_raw))
        if subj_type:
            qs = qs.filter(subject_type=subj_type)
        if q:
            qs = qs.filter(Q(code__icontains=q) | Q(name__icontains=q) | Q(course__name__icontains=q))

        paginator = Paginator(qs, 24)
        page_obj = paginator.get_page(self.request.GET.get("page"))

        ctx.update(
            {
                "page_obj": page_obj,
                "subjects": page_obj.object_list,
                "courses": get_catalogue_courses_queryset(user),
                "enrolled_course": enrolled_course,
                "subject_types": Subject.SubjectType.choices,
                "semester_choices": list(range(1, 9)),
                "search_query": q,
                "selected_course": course_id,
                "selected_semester": sem_num_raw,
                "selected_type": subj_type,
                "show_archived": show_archived,
                "can_manage": user.is_institutional_admin or user.role == User.Role.HOD,
            }
        )
        return ctx


class SubjectDetailView(DetailView):
    """Tabbed Subject Details integrating Syllabus (Unit 1-5), Materials, Assignments, Attendance, Marks, Faculty & Exams."""

    model = Subject
    template_name = "academics/subject_detail.html"
    context_object_name = "subject"

    def get_object(self, queryset=None):
        qs = Subject.objects.select_related("department", "course")
        if not self.request.user.is_institutional_admin:
            qs = qs.filter(is_archived=False, is_active=True)
        return get_object_or_404(qs, pk=self.kwargs["pk"])

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        active_tab = self.request.GET.get("tab", "overview").strip().lower()
        valid_tabs = {"overview", "syllabus", "materials", "assignments", "attendance", "marks", "faculty", "exams"}
        if active_tab not in valid_tabs:
            active_tab = "overview"
        ctx.update(build_subject_detail_context(self.object, self.request.user))
        ctx["active_tab"] = active_tab
        ctx["can_manage"] = self.request.user.is_institutional_admin or self.request.user.role == User.Role.HOD
        return ctx


class SubjectSyllabusDownloadView(View):
    """Serve uploaded subject syllabus PDF safely to authenticated Campus360 users."""

    def get(self, request, pk):
        qs = Subject.objects.all()
        if not request.user.is_institutional_admin:
            qs = qs.filter(is_archived=False, is_active=True)
        subject = get_object_or_404(qs, pk=pk)
        if not subject.syllabus_pdf:
            raise Http404("No syllabus PDF uploaded for this subject.")
        return FileResponse(
            subject.syllabus_pdf.open("rb"),
            as_attachment=True,
            filename=f"{subject.code}_syllabus.pdf",
        )


class SemesterListView(TemplateView):
    """Smart Semester page: auto-detects student's enrolled course with Completed / Currently Studying / Upcoming badges."""

    template_name = "academics/semesters.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        user = self.request.user
        student_profile, active_enrollment, enrolled_course, current_sem_num = get_enrolled_course_context(user)
        courses = list(get_catalogue_courses_queryset(user))
        course_id = self.request.GET.get("course", "").strip()

        selected_course = enrolled_course
        if course_id:
            selected_course = next((c for c in courses if str(c.pk) == course_id), selected_course)
        if selected_course is None and courses:
            selected_course = courses[0]

        semesters, year_groups = ([], [])
        if selected_course is not None:
            semesters, year_groups = build_course_semester_cards(
                selected_course,
                student_profile=student_profile,
                current_semester_number=current_sem_num,
            )

        ctx.update(
            {
                "selected_course": selected_course,
                "enrolled_course": enrolled_course,
                "active_enrollment": active_enrollment,
                "current_semester_number": current_sem_num,
                "courses": courses,
                "semesters": semesters,
                "year_groups": year_groups,
                "academic_years": AcademicYear.objects.filter(is_archived=False),
                "term_semesters": Semester.objects.select_related("academic_year").filter(is_archived=False),
                "can_manage": user.is_institutional_admin,
            }
        )
        return ctx


class CurriculumCSVImportView(RoleRequiredMixin, View):
    """Admin / HOD CSV curriculum importer with row validation & preview."""

    allowed_roles = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD)
    template_name = "academics/curriculum_import.html"

    def get(self, request):
        if request.GET.get("template") == "1":
            header = ",".join(CURRICULUM_CSV_COLUMNS)
            sample = (
                "IT,Information Technology,BTECH-IT,B.Tech Information Technology,UG,4,8,"
                "IT501,Artificial Intelligence,5,4.0,CORE,Search agents logic and ML fundamentals."
            )
            resp = HttpResponse(f"{header}\n{sample}\n", content_type="text/csv")
            resp["Content-Disposition"] = 'attachment; filename="campus360_curriculum_template.csv"'
            return resp
        return render(request, self.template_name, {"form": CurriculumCSVImportForm()})

    def post(self, request):
        form = CurriculumCSVImportForm(request.POST, request.FILES)
        if not form.is_valid():
            return render(request, self.template_name, {"form": form}, status=400)
        csv_text = form.cleaned_data["resolved_csv_text"]
        commit = request.POST.get("confirm_import") == "1"
        result = parse_and_import_curriculum_csv(csv_text, actor=request.user, commit=commit, request=request)
        if result["errors"]:
            for err in result["errors"][:10]:
                messages.error(request, err)
            return render(
                request,
                self.template_name,
                {"form": form, "preview_rows": result["preview_rows"], "import_errors": result["errors"]},
                status=400,
            )
        if commit:
            st = result["stats"]
            messages.success(
                request,
                f"Curriculum imported: {st['subjects_created']} created, {st['subjects_updated']} updated across {st['courses_touched']} courses.",
            )
            return redirect("academics:courses")
        return render(
            request,
            self.template_name,
            {
                "form": CurriculumCSVImportForm(initial={"csv_text": csv_text}),
                "preview_rows": result["preview_rows"],
                "stats": result["stats"],
                "ready_to_commit": True,
            },
        )
