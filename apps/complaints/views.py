"""Role-scoped views for Campus Complaint Registration, Routing, Status Transitions & Feedback."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View
from django.views.generic import ListView

from apps.accounts.models import User
from apps.assignments.services import build_private_file_response
from apps.complaints.forms import ComplaintAssignForm, ComplaintCreateForm, ComplaintFeedbackForm
from apps.complaints.models import Complaint, ComplaintActivity
from apps.complaints.services import (
    assign_complaint,
    can_manage_complaint_staff,
    can_view_complaint,
    create_complaint_ticket,
    escalate_complaint,
    scope_complaints_queryset,
    transition_complaint_status,
)


class ComplaintIndexView(View):
    def get(self, request):
        return redirect("complaints:list")


class ComplaintListView(ListView):
    """Filterable role-scoped list of campus complaints (unauthorized tickets are excluded)."""

    model = Complaint
    template_name = "complaints/complaint_list.html"
    context_object_name = "complaints"
    paginate_by = 15

    def get_queryset(self):
        qs = scope_complaints_queryset(self.request.user)
        cat = self.request.GET.get("category", "").strip()
        st = self.request.GET.get("status", "").strip()
        prio = self.request.GET.get("priority", "").strip()
        q = self.request.GET.get("q", "").strip()
        if cat:
            qs = qs.filter(category=cat)
        if st:
            qs = qs.filter(status=st)
        if prio:
            qs = qs.filter(priority=prio)
        if q:
            qs = qs.filter(Q(ticket_id__icontains=q) | Q(title__icontains=q))
        return qs.order_by("-escalation_level", "-created_at")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["category_choices"] = Complaint.Category.choices
        ctx["status_choices"] = Complaint.Status.choices
        ctx["priority_choices"] = Complaint.Priority.choices
        ctx["selected_category"] = self.request.GET.get("category", "")
        ctx["selected_status"] = self.request.GET.get("status", "")
        ctx["selected_priority"] = self.request.GET.get("priority", "")
        ctx["search_query"] = self.request.GET.get("q", "")
        return ctx


class ComplaintCreateView(View):
    """Register a campus complaint with automatic ticket ID and validated private image attachment."""

    template_name = "complaints/complaint_form.html"

    def get(self, request):
        return render(request, self.template_name, {"form": ComplaintCreateForm()})

    def post(self, request):
        form = ComplaintCreateForm(request.POST, request.FILES)
        if not form.is_valid():
            return render(request, self.template_name, {"form": form}, status=400)

        complaint = create_complaint_ticket(
            submitted_by=request.user,
            category=form.cleaned_data["category"],
            priority=form.cleaned_data["priority"],
            title=form.cleaned_data["title"],
            description=form.cleaned_data["description"],
            location_detail=form.cleaned_data.get("location_detail", ""),
            department=form.cleaned_data.get("department"),
            attachment=form.cleaned_data.get("attachment"),
            attachment_meta=getattr(form, "_att_meta", None),
            request=request,
        )
        messages.success(request, f"Complaint ticket {complaint.ticket_id} registered successfully.")
        return redirect("complaints:detail", pk=complaint.pk)


class ComplaintDetailView(View):
    """Protected ticket detail view with strict privacy, assignment, status transitions, escalation & feedback."""

    template_name = "complaints/complaint_detail.html"

    def _get_authorized_complaint(self, user, pk) -> Complaint:
        complaint = get_object_or_404(
            Complaint.objects.select_related("submitted_by", "department", "assigned_to"),
            pk=pk,
        )
        if not can_view_complaint(user, complaint):
            raise PermissionDenied("You are not authorized to view this complaint ticket.")
        return complaint

    def _build_context(self, user: User, complaint: Complaint) -> dict:
        can_assign = user.is_institutional_admin or (
            user.role == User.Role.HOD and (not complaint.department_id or complaint.department.hod_id == user.pk)
        )
        can_staff = can_manage_complaint_staff(user, complaint)
        is_submitter = complaint.submitted_by_id == user.pk
        allowed_next = Complaint.VALID_TRANSITIONS.get(complaint.status, set())

        assign_form = ComplaintAssignForm(
            initial={"department": complaint.department, "assigned_to": complaint.assigned_to}
        )
        return {
            "complaint": complaint,
            "activities": complaint.activities.select_related("actor").all(),
            "can_assign": can_assign,
            "can_staff": can_staff,
            "is_submitter": is_submitter,
            "allowed_next": allowed_next,
            "can_feedback": is_submitter and complaint.status in {Complaint.Status.RESOLVED, Complaint.Status.CLOSED},
            "assign_form": assign_form,
            "feedback_form": ComplaintFeedbackForm(
                initial={"student_rating": complaint.student_rating or 5, "student_feedback": complaint.student_feedback}
            ),
        }

    def get(self, request, pk):
        complaint = self._get_authorized_complaint(request.user, pk)
        return render(request, self.template_name, self._build_context(request.user, complaint))

    def post(self, request, pk):
        complaint = self._get_authorized_complaint(request.user, pk)
        action_kind = (request.POST.get("action_kind") or "").strip().lower()

        try:
            if action_kind == "assign":
                form = ComplaintAssignForm(request.POST)
                if not form.is_valid():
                    raise ValidationError("Invalid assignment selection.")
                assign_complaint(
                    complaint=complaint,
                    department=form.cleaned_data.get("department"),
                    assigned_to=form.cleaned_data.get("assigned_to"),
                    actor=request.user,
                    comment=form.cleaned_data.get("comment", ""),
                    request=request,
                )
                messages.success(request, f"Updated assignment for {complaint.ticket_id}.")

            elif action_kind == "status":
                target = (request.POST.get("target_status") or "").strip()
                comment = (request.POST.get("comment") or "").strip()
                transition_complaint_status(
                    complaint=complaint,
                    target_status=target,
                    actor=request.user,
                    comment=comment,
                    request=request,
                )
                messages.success(request, f"Ticket {complaint.ticket_id} moved to {complaint.get_status_display()}.")

            elif action_kind == "escalate":
                escalate_complaint(
                    complaint=complaint,
                    actor=request.user,
                    reason=(request.POST.get("reason") or "").strip(),
                )
                messages.warning(request, f"Ticket {complaint.ticket_id} escalated to Level {complaint.escalation_level}.")

            elif action_kind == "comment":
                text = (request.POST.get("comment") or "").strip()
                if not text:
                    raise ValidationError("Comment cannot be empty.")
                ComplaintActivity.objects.create(
                    complaint=complaint,
                    actor=request.user,
                    action="COMMENTED",
                    from_status=complaint.status,
                    to_status=complaint.status,
                    comment=text,
                )
                messages.success(request, "Added comment to ticket timeline.")

            elif action_kind == "feedback":
                if complaint.submitted_by_id != request.user.pk:
                    raise PermissionDenied("Only the complaint submitter can submit feedback.")
                if complaint.status not in {Complaint.Status.RESOLVED, Complaint.Status.CLOSED}:
                    raise ValidationError("Feedback can only be submitted once a complaint is resolved.")
                fb_form = ComplaintFeedbackForm(request.POST)
                if not fb_form.is_valid():
                    raise ValidationError("Select a rating between 1 and 5.")
                complaint.student_rating = fb_form.cleaned_data["student_rating"]
                complaint.student_feedback = fb_form.cleaned_data.get("student_feedback", "").strip()
                complaint.save(update_fields=["student_rating", "student_feedback", "updated_at"])
                ComplaintActivity.objects.create(
                    complaint=complaint,
                    actor=request.user,
                    action="FEEDBACK_SUBMITTED",
                    from_status=complaint.status,
                    to_status=complaint.status,
                    comment=f"Rating: {complaint.student_rating}/5 — {complaint.student_feedback}",
                )
                messages.success(request, "Thank you for your resolution feedback.")
            else:
                raise ValidationError("Unsupported complaint action.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
            return render(request, self.template_name, self._build_context(request.user, complaint), status=400)

        return redirect("complaints:detail", pk=complaint.pk)


class ComplaintAttachmentDownloadView(View):
    """Serve private complaint attachment strictly to authorized users."""

    def get(self, request, pk):
        complaint = get_object_or_404(Complaint, pk=pk)
        if not can_view_complaint(request.user, complaint):
            raise PermissionDenied("You are not authorized to download this complaint attachment.")
        return build_private_file_response(
            complaint.attachment,
            download_name=complaint.attachment_name,
            content_type=complaint.attachment_content_type,
        )
