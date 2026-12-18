"""Role-scoped web views for Faculty CRUD, availability, status toggling, and archival."""
import secrets

from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View
from django.views.generic import DetailView, ListView

from apps.accounts.models import AdminAuditLog, User
from apps.accounts.permissions import InstitutionalAdminRequiredMixin
from apps.accounts.scoping import (
    scope_assignments_queryset,
    scope_departments_queryset,
    scope_faculty_queryset,
)
from apps.accounts.services import record_admin_audit
from apps.faculty.forms import FacultyCreateForm, FacultyUpdateForm
from apps.faculty.models import FacultyProfile


class FacultyListView(ListView):
    """List faculty members strictly scoped to the authenticated user's role."""

    model = FacultyProfile
    template_name = "faculty/faculty_list.html"
    context_object_name = "faculty_members"
    paginate_by = 15

    def get_queryset(self):
        show_archived = self.request.GET.get("archived") == "1" and self.request.user.is_institutional_admin
        qs = scope_faculty_queryset(self.request.user, include_archived=show_archived)
        if show_archived:
            qs = qs.filter(is_archived=True)

        query = self.request.GET.get("q", "").strip()
        dept_id = self.request.GET.get("department", "").strip()
        availability = self.request.GET.get("availability", "").strip()
        sort = self.request.GET.get("sort", "employee_id")
        direction = self.request.GET.get("dir", "asc")

        if query:
            qs = qs.filter(
                Q(employee_id__icontains=query)
                | Q(user__full_name__icontains=query)
                | Q(designation__icontains=query)
                | Q(specialization__icontains=query)
            )
        if dept_id:
            qs = qs.filter(department_id=dept_id)
        if availability:
            qs = qs.filter(availability_status=availability)

        sort_map = {
            "employee_id": "employee_id",
            "full_name": "user__full_name",
            "department": "department__code",
            "designation": "designation",
            "experience": "experience_years",
            "availability": "availability_status",
        }
        order_field = sort_map.get(sort, "employee_id")
        return qs.order_by(order_field if direction == "asc" else f"-{order_field}")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["search_query"] = self.request.GET.get("q", "")
        ctx["selected_department"] = self.request.GET.get("department", "")
        ctx["selected_availability"] = self.request.GET.get("availability", "")
        ctx["show_archived"] = self.request.GET.get("archived") == "1" and self.request.user.is_institutional_admin
        ctx["current_sort"] = self.request.GET.get("sort", "employee_id")
        ctx["current_dir"] = self.request.GET.get("dir", "asc")
        ctx["departments"] = scope_departments_queryset(self.request.user)
        ctx["availability_choices"] = FacultyProfile.AvailabilityStatus.choices
        ctx["assignments"] = scope_assignments_queryset(self.request.user)[:20]
        return ctx


class FacultyCreateView(InstitutionalAdminRequiredMixin, View):
    """Admin-only view to create a Faculty user account and FacultyProfile."""

    template_name = "faculty/faculty_form.html"

    def get(self, request):
        return render(request, self.template_name, {"form": FacultyCreateForm(), "is_edit": False})

    @transaction.atomic
    def post(self, request):
        form = FacultyCreateForm(request.POST)
        if not form.is_valid():
            messages.error(request, "Please review the highlighted faculty fields.")
            return render(request, self.template_name, {"form": form, "is_edit": False}, status=400)

        data = form.cleaned_data
        raw_pw = data.get("initial_password") or f"C360!{secrets.token_urlsafe(10)}"
        user = User.objects.create_user(
            email=data["email"],
            password=raw_pw,
            full_name=data["full_name"].strip(),
            phone_number=data.get("phone_number", "").strip(),
            role=data["role"],
            is_active=bool(data.get("is_active", True)),
            must_change_password=not bool(data.get("initial_password")),
        )
        faculty = FacultyProfile.objects.create(
            user=user,
            employee_id=data["employee_id"],
            department=data["department"],
            designation=data["designation"].strip(),
            qualification=data.get("qualification", "").strip(),
            experience_years=data["experience_years"],
            specialization=data.get("specialization", "").strip(),
            joining_date=data.get("joining_date"),
            office_room=data.get("office_room", "").strip(),
            availability_status=data["availability_status"],
            availability_notes=data.get("availability_notes", "").strip(),
            is_active=bool(data.get("is_active", True)),
        )
        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.CREATE,
            target_model="FacultyProfile",
            target_id=str(faculty.pk),
            summary=f"Created faculty {faculty.employee_id} ({user.full_name})",
            details={"department": faculty.department.code},
        )
        messages.success(request, f"Faculty {faculty.employee_id} ({user.full_name}) added successfully.")
        return redirect("faculty:detail", pk=faculty.pk)


class FacultyDetailView(DetailView):
    """View a faculty member's profile if permitted by strict RBAC scoping."""

    model = FacultyProfile
    template_name = "faculty/faculty_detail.html"
    context_object_name = "faculty_member"

    def get_object(self, queryset=None):
        faculty = get_object_or_404(
            FacultyProfile.objects.select_related("user", "department"),
            pk=self.kwargs["pk"],
        )
        include_archived = self.request.user.is_institutional_admin
        if not scope_faculty_queryset(self.request.user, include_archived=include_archived).filter(pk=faculty.pk).exists():
            raise PermissionDenied("You are not authorized to access this faculty profile.")
        return faculty

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["assignments"] = scope_assignments_queryset(self.request.user).filter(faculty=self.object)
        ctx["advised_sections"] = self.object.advised_sections.filter(is_archived=False)
        return ctx


class FacultyUpdateView(InstitutionalAdminRequiredMixin, View):
    """Admin-only view to update a FacultyProfile and synchronize user status."""

    template_name = "faculty/faculty_form.html"

    def get_faculty(self, pk):
        return get_object_or_404(FacultyProfile.objects.select_related("user", "department"), pk=pk)

    def get(self, request, pk):
        faculty = self.get_faculty(pk)
        form = FacultyUpdateForm(
            faculty=faculty,
            initial={
                "full_name": faculty.user.full_name,
                "phone_number": faculty.user.phone_number,
                "employee_id": faculty.employee_id,
                "department": faculty.department,
                "designation": faculty.designation,
                "qualification": faculty.qualification,
                "experience_years": faculty.experience_years,
                "specialization": faculty.specialization,
                "joining_date": faculty.joining_date,
                "office_room": faculty.office_room,
                "availability_status": faculty.availability_status,
                "availability_notes": faculty.availability_notes,
                "is_active": faculty.is_active,
            },
        )
        return render(request, self.template_name, {"form": form, "faculty_member": faculty, "is_edit": True})

    @transaction.atomic
    def post(self, request, pk):
        faculty = self.get_faculty(pk)
        form = FacultyUpdateForm(request.POST, faculty=faculty)
        if not form.is_valid():
            messages.error(request, "Please correct the highlighted faculty fields.")
            return render(
                request,
                self.template_name,
                {"form": form, "faculty_member": faculty, "is_edit": True},
                status=400,
            )

        data = form.cleaned_data
        faculty.user.full_name = data["full_name"].strip()
        faculty.user.phone_number = data.get("phone_number", "").strip()
        faculty.user.is_active = bool(data.get("is_active", False)) and not faculty.is_archived
        faculty.user.save(update_fields=["full_name", "phone_number", "is_active", "updated_at"])

        faculty.employee_id = data["employee_id"]
        faculty.department = data["department"]
        faculty.designation = data["designation"].strip()
        faculty.qualification = data.get("qualification", "").strip()
        faculty.experience_years = data["experience_years"]
        faculty.specialization = data.get("specialization", "").strip()
        faculty.joining_date = data.get("joining_date")
        faculty.office_room = data.get("office_room", "").strip()
        faculty.availability_status = data["availability_status"]
        faculty.availability_notes = data.get("availability_notes", "").strip()
        faculty.is_active = bool(data.get("is_active", False))
        faculty.save()

        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.UPDATE,
            target_model="FacultyProfile",
            target_id=str(faculty.pk),
            summary=f"Updated faculty {faculty.employee_id} ({faculty.user.full_name})",
        )
        messages.success(request, f"Updated faculty profile for {faculty.employee_id}.")
        return redirect("faculty:detail", pk=faculty.pk)


class FacultyArchiveToggleView(InstitutionalAdminRequiredMixin, View):
    """POST-only soft archival / restoration for FacultyProfile."""

    http_method_names = ["post"]

    @transaction.atomic
    def post(self, request, pk):
        faculty = get_object_or_404(FacultyProfile.objects.select_related("user"), pk=pk)
        archive_target = not faculty.is_archived
        faculty.is_archived = archive_target
        faculty.archived_at = timezone.now() if archive_target else None
        faculty.is_active = not archive_target
        faculty.save(update_fields=["is_archived", "archived_at", "is_active", "updated_at"])

        faculty.user.is_active = not archive_target
        faculty.user.save(update_fields=["is_active", "updated_at"])

        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.ARCHIVE if archive_target else AdminAuditLog.Action.RESTORE,
            target_model="FacultyProfile",
            target_id=str(faculty.pk),
            summary=f"{'Archived' if archive_target else 'Restored'} faculty {faculty.employee_id}",
        )
        messages.success(request, f"Faculty {faculty.employee_id} has been {'archived' if archive_target else 'restored'}.")
        return redirect("faculty:list")
