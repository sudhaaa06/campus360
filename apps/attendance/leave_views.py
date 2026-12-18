"""Web views for Digital Leave Application, Approval Queue, History & Document Downloads."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect, render
from django.views import View
from django.views.generic import ListView

from apps.accounts.models import User
from apps.accounts.permissions import RoleRequiredMixin
from apps.assignments.services import build_private_file_response
from apps.attendance.leave_forms import LeaveApplicationForm
from apps.attendance.leave_models import LeaveApplication
from apps.attendance.leave_services import (
    can_access_leave_document,
    review_leave_application,
    scope_leave_applications_queryset,
    submit_leave_application,
)
from apps.students.models import StudentProfile


class LeaveListView(ListView):
    """Role-scoped Leave Applications & Approval Queue."""

    model = LeaveApplication
    template_name = "attendance/leave_list.html"
    context_object_name = "leaves"
    paginate_by = 15

    def get_queryset(self):
        qs = scope_leave_applications_queryset(self.request.user)
        status_f = self.request.GET.get("status", "").strip()
        type_f = self.request.GET.get("leave_type", "").strip()
        if status_f:
            qs = qs.filter(status=status_f)
        if type_f:
            qs = qs.filter(leave_type=type_f)
        return qs.order_by("-created_at")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["status_choices"] = LeaveApplication.Status.choices
        ctx["type_choices"] = LeaveApplication.LeaveType.choices
        ctx["selected_status"] = self.request.GET.get("status", "")
        ctx["selected_type"] = self.request.GET.get("leave_type", "")
        return ctx


class LeaveApplyView(RoleRequiredMixin, View):
    """Student leave application submission view with overlap & file guards."""

    allowed_roles = (User.Role.STUDENT,)
    template_name = "attendance/leave_form.html"

    def get(self, request):
        return render(request, self.template_name, {"form": LeaveApplicationForm()})

    def post(self, request):
        student = StudentProfile.objects.filter(user=request.user, is_archived=False).first()
        if student is None:
            raise PermissionDenied("Active student profile is required to apply for leave.")

        form = LeaveApplicationForm(request.POST, request.FILES)
        if not form.is_valid():
            return render(request, self.template_name, {"form": form}, status=400)

        try:
            leave = submit_leave_application(
                student=student,
                leave_type=form.cleaned_data["leave_type"],
                start_date=form.cleaned_data["start_date"],
                end_date=form.cleaned_data["end_date"],
                reason=form.cleaned_data["reason"],
                document=form.cleaned_data.get("document"),
                document_meta=getattr(form, "_doc_meta", None),
                actor=request.user,
                request=request,
            )
            messages.success(request, "Leave application submitted to your Class Advisor.")
            return redirect("attendance:leave_detail", pk=leave.pk)
        except ValidationError as exc:
            form.add_error(None, "; ".join(exc.messages))
            return render(request, self.template_name, {"form": form}, status=400)


class LeaveDetailView(View):
    """View leave details, approval timeline, and perform scoped Approve/Reject/Cancel actions."""

    template_name = "attendance/leave_detail.html"

    def _get_scoped_leave(self, user, pk) -> LeaveApplication:
        leave = scope_leave_applications_queryset(user).filter(pk=pk).first()
        if leave is None:
            raise PermissionDenied("You are not authorized to view this leave application.")
        return leave

    def _action_permissions(self, user: User, leave: LeaveApplication) -> dict:
        can_cancel = leave.is_pending and (
            leave.student.user_id == user.pk or user.is_institutional_admin
        )
        can_advisor_act = leave.status == LeaveApplication.Status.PENDING_ADVISOR and (
            user.is_institutional_admin
            or (leave.class_advisor and leave.class_advisor.user_id == user.pk)
            or (leave.section.class_advisor and leave.section.class_advisor.user_id == user.pk)
        )
        can_hod_act = leave.status == LeaveApplication.Status.PENDING_HOD and (
            user.is_institutional_admin
            or (user.role == User.Role.HOD and leave.department.hod_id == user.pk)
        )
        return {
            "can_cancel": can_cancel,
            "can_review": can_advisor_act or can_hod_act,
        }

    def get(self, request, pk):
        leave = self._get_scoped_leave(request.user, pk)
        perms = self._action_permissions(request.user, leave)
        return render(
            request,
            self.template_name,
            {
                "leave": leave,
                "history": leave.history.select_related("actor").all(),
                **perms,
            },
        )

    def post(self, request, pk):
        leave = self._get_scoped_leave(request.user, pk)
        action = (request.POST.get("action") or "").strip().lower()
        remarks = (request.POST.get("remarks") or "").strip()
        try:
            review_leave_application(
                leave=leave,
                action=action,
                reviewer=request.user,
                remarks=remarks,
                request=request,
            )
            messages.success(request, f"Leave request updated to {leave.get_status_display()}.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
            perms = self._action_permissions(request.user, leave)
            return render(
                request,
                self.template_name,
                {"leave": leave, "history": leave.history.select_related("actor").all(), **perms},
                status=400,
            )
        return redirect("attendance:leave_detail", pk=leave.pk)


class LeaveDocumentDownloadView(View):
    """Serve private leave supporting document strictly to authorized users."""

    def get(self, request, pk):
        leave = LeaveApplication.objects.select_related("student", "section", "department", "class_advisor").filter(pk=pk).first()
        if leave is None or not can_access_leave_document(request.user, leave):
            raise PermissionDenied("You are not authorized to download this supporting document.")
        return build_private_file_response(
            leave.document,
            download_name=leave.document_name,
            content_type=leave.document_content_type,
        )
