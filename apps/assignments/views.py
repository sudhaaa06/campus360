"""Role-scoped views for Assignments, Submissions, Evaluation, and Secure Study Materials."""
from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View
from django.views.generic import ListView

from apps.accounts.models import AdminAuditLog, User
from apps.accounts.permissions import RoleRequiredMixin
from apps.accounts.scoping import get_faculty_profile, get_hod_department, scope_subjects_queryset
from apps.accounts.services import record_admin_audit
from apps.assignments.forms import (
    AssignmentCreateForm,
    AssignmentSubmissionUploadForm,
    StudyMaterialUploadForm,
    SubmissionEvaluateForm,
)
from apps.assignments.models import Assignment, AssignmentSubmission, StudyMaterial
from apps.assignments.services import (
    build_private_file_response,
    can_access_submission,
    can_manage_assignment,
    evaluate_assignment_submission,
    scope_assignments_queryset_p5,
    scope_study_materials_queryset,
    submit_student_assignment,
)
from apps.students.models import StudentProfile

STAFF_ASSIGNMENT_ROLES = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD, User.Role.FACULTY)


class AssignmentIndexView(View):
    def get(self, request):
        return redirect("assignments:list")


class AssignmentListView(ListView):
    """Role-scoped coursework list with submission status for students and submission counts for faculty."""

    model = Assignment
    template_name = "assignments/assignment_list.html"
    context_object_name = "assignments"
    paginate_by = 15

    def get_queryset(self):
        qs = scope_assignments_queryset_p5(self.request.user)
        subj = self.request.GET.get("subject", "").strip()
        q = self.request.GET.get("q", "").strip()
        if subj:
            qs = qs.filter(subject_id=subj)
        if q:
            qs = qs.filter(Q(title__icontains=q) | Q(subject__code__icontains=q))
        return qs.order_by("-due_at", "-created_at")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["subjects"] = scope_subjects_queryset(self.request.user)
        ctx["selected_subject"] = self.request.GET.get("subject", "")
        ctx["search_query"] = self.request.GET.get("q", "")

        if self.request.user.role == User.Role.STUDENT:
            student = StudentProfile.objects.filter(user=self.request.user, is_archived=False).first()
            if student:
                sub_map = {
                    str(s.assignment_id): s
                    for s in AssignmentSubmission.objects.filter(student=student)
                }
                ctx["student_submissions"] = sub_map
        return ctx


class AssignmentCreateView(RoleRequiredMixin, View):
    """Faculty, HOD, and Admin assignment creation with deadline & optional private brief attachment."""

    allowed_roles = STAFF_ASSIGNMENT_ROLES
    template_name = "assignments/assignment_form.html"

    def get(self, request):
        return render(request, self.template_name, {"form": AssignmentCreateForm(user=request.user)})

    def post(self, request):
        form = AssignmentCreateForm(request.POST, request.FILES, user=request.user)
        if not form.is_valid():
            return render(request, self.template_name, {"form": form}, status=400)

        assign = form.save(commit=False)
        assign.created_by = request.user
        fac = get_faculty_profile(request.user)
        if fac is not None:
            assign.faculty = fac

        if request.user.role == User.Role.HOD:
            dept = get_hod_department(request.user)
            if dept and assign.department_id != dept.pk:
                raise PermissionDenied("HODs can only create assignments within their department.")
        elif request.user.role == User.Role.FACULTY and not can_manage_assignment(request.user, assign):
            raise PermissionDenied("You can only create assignments for your assigned sections and subjects.")

        orig, size, ctype = getattr(form, "_att_meta", ("", 0, ""))
        assign.attachment_name = orig
        assign.attachment_size = size
        assign.attachment_content_type = ctype
        assign.save()

        if assign.is_published:
            from apps.notifications.models import Notification
            from apps.notifications.services import create_user_notification
            from apps.students.models import StudentEnrollment

            assign_url = reverse("assignments:detail", kwargs={"pk": assign.pk})
            for enr in StudentEnrollment.objects.filter(
                section=assign.section, status=StudentEnrollment.Status.ENROLLED
            ).select_related("student__user"):
                create_user_notification(
                    recipient=enr.student.user,
                    title=f"New Assignment: {assign.subject.code} — {assign.title}",
                    message=f"Due {assign.due_at:%d %b %Y, %H:%M}. Submit through Assignments & Notes.",
                    notification_type=Notification.NotificationType.ACADEMIC,
                    event_type=Notification.EventType.NEW_ASSIGNMENT,
                    event_key=f"new_assign:{assign.pk}:{enr.student_id}",
                    link_url=assign_url,
                )

        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.CREATE,
            target_model="Assignment",
            target_id=str(assign.pk),
            summary=f"Created assignment '{assign.title}' ({assign.subject.code})",
        )
        messages.success(request, f"Assignment '{assign.title}' published to {assign.section.name}.")
        return redirect("assignments:detail", pk=assign.pk)


class AssignmentDetailView(View):
    """View assignment details, submit coursework (Student), or review & grade submissions (Staff)."""

    template_name = "assignments/assignment_detail.html"

    def _get_scoped_assignment(self, request, pk):
        assignment = scope_assignments_queryset_p5(request.user).filter(pk=pk).first()
        if assignment is None:
            raise PermissionDenied("You are not authorized to access this assignment.")
        return assignment

    def get(self, request, pk):
        assignment = self._get_scoped_assignment(request, pk)
        ctx = {
            "assignment": assignment,
            "can_manage": can_manage_assignment(request.user, assignment),
        }

        if request.user.role == User.Role.STUDENT:
            student = StudentProfile.objects.filter(user=request.user, is_archived=False).first()
            my_sub = AssignmentSubmission.objects.filter(assignment=assignment, student=student).first() if student else None
            ctx["student"] = student
            ctx["my_submission"] = my_sub
            ctx["submission_form"] = AssignmentSubmissionUploadForm()
            ctx["submission_history"] = (
                AssignmentSubmission.objects.filter(student=student)
                .select_related("assignment", "assignment__subject")
                .order_by("-submitted_at")[:10]
                if student
                else []
            )
        elif request.user.role == User.Role.PARENT:
            ctx["ward_submissions"] = AssignmentSubmission.objects.filter(
                assignment=assignment,
                student__parents__user=request.user,
            ).select_related("student", "student__user")
        elif ctx["can_manage"]:
            ctx["submissions"] = (
                assignment.submissions.select_related("student", "student__user", "evaluated_by")
                .order_by("student__register_number")
            )
            ctx["eval_form"] = SubmissionEvaluateForm(max_marks=assignment.max_marks)
        return render(request, self.template_name, ctx)

    def post(self, request, pk):
        if request.user.role != User.Role.STUDENT:
            raise PermissionDenied("Only enrolled students can submit coursework files.")
        assignment = self._get_scoped_assignment(request, pk)
        student = StudentProfile.objects.filter(user=request.user, is_archived=False).first()
        if student is None:
            raise PermissionDenied("No active student profile associated with this account.")

        form = AssignmentSubmissionUploadForm(request.POST, request.FILES)
        if not form.is_valid():
            my_sub = AssignmentSubmission.objects.filter(assignment=assignment, student=student).first()
            return render(
                request,
                self.template_name,
                {
                    "assignment": assignment,
                    "can_manage": False,
                    "student": student,
                    "my_submission": my_sub,
                    "submission_form": form,
                },
                status=400,
            )

        try:
            sub = submit_student_assignment(
                assignment=assignment,
                student=student,
                uploaded_file=form.cleaned_data["file"],
                file_meta=form._file_meta,
                notes=form.cleaned_data.get("submission_notes", ""),
                actor=request.user,
            )
            messages.success(request, f"Submission '{sub.original_filename}' uploaded successfully.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        return redirect("assignments:detail", pk=assignment.pk)


class SubmissionEvaluateView(RoleRequiredMixin, View):
    """Evaluate a student submission with validated marks and feedback."""

    allowed_roles = STAFF_ASSIGNMENT_ROLES

    def post(self, request, pk):
        submission = get_object_or_404(
            AssignmentSubmission.objects.select_related("assignment", "student", "student__user"),
            pk=pk,
        )
        form = SubmissionEvaluateForm(request.POST, max_marks=submission.assignment.max_marks)
        if not form.is_valid():
            messages.error(request, "Invalid evaluation input: " + "; ".join(
                str(e) for errs in form.errors.values() for e in errs
            ))
            return redirect("assignments:detail", pk=submission.assignment_id)

        try:
            evaluate_assignment_submission(
                submission=submission,
                marks_obtained=form.cleaned_data["marks_obtained"],
                eval_status=form.cleaned_data["status"],
                feedback=form.cleaned_data.get("feedback", ""),
                evaluator=request.user,
                request=request,
            )
            messages.success(request, f"Evaluated submission for {submission.student.register_number}.")
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
        return redirect("assignments:detail", pk=submission.assignment_id)


class AssignmentAttachmentDownloadView(View):
    """Serve private assignment attachment only to authorized users."""

    def get(self, request, pk):
        assignment = scope_assignments_queryset_p5(request.user).filter(pk=pk).first()
        if assignment is None:
            raise PermissionDenied("You are not authorized to download this assignment brief.")
        return build_private_file_response(
            assignment.attachment,
            download_name=assignment.attachment_name,
            content_type=assignment.attachment_content_type,
        )


class SubmissionDownloadView(View):
    """Serve private student submission file strictly to the owner student, linked parent, or authorized faculty/HOD/admin."""

    def get(self, request, pk):
        submission = get_object_or_404(AssignmentSubmission.objects.select_related("assignment", "student"), pk=pk)
        if not can_access_submission(request.user, submission):
            raise PermissionDenied("You are not authorized to download this student submission.")
        return build_private_file_response(
            submission.file,
            download_name=submission.original_filename,
            content_type=submission.content_type,
        )


class StudyMaterialListView(ListView):
    """Role-scoped Study Materials repository."""

    model = StudyMaterial
    template_name = "assignments/material_list.html"
    context_object_name = "materials"
    paginate_by = 15

    def get_queryset(self):
        qs = scope_study_materials_queryset(self.request.user)
        subj = self.request.GET.get("subject", "").strip()
        mtype = self.request.GET.get("material_type", "").strip()
        q = self.request.GET.get("q", "").strip()
        if subj:
            qs = qs.filter(subject_id=subj)
        if mtype:
            qs = qs.filter(material_type=mtype)
        if q:
            qs = qs.filter(Q(title__icontains=q) | Q(subject__code__icontains=q))
        return qs.order_by("-created_at")

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        ctx["subjects"] = scope_subjects_queryset(self.request.user)
        ctx["material_types"] = StudyMaterial.MaterialType.choices
        ctx["selected_subject"] = self.request.GET.get("subject", "")
        ctx["selected_type"] = self.request.GET.get("material_type", "")
        ctx["search_query"] = self.request.GET.get("q", "")
        return ctx


class StudyMaterialUploadView(RoleRequiredMixin, View):
    """Secure study material upload for Faculty, HOD, and Institutional Admins."""

    allowed_roles = STAFF_ASSIGNMENT_ROLES
    template_name = "assignments/material_form.html"

    def get(self, request):
        return render(request, self.template_name, {"form": StudyMaterialUploadForm(user=request.user)})

    def post(self, request):
        form = StudyMaterialUploadForm(request.POST, request.FILES, user=request.user)
        if not form.is_valid():
            return render(request, self.template_name, {"form": form}, status=400)

        mat = form.save(commit=False)
        mat.uploaded_by = request.user
        if request.user.role == User.Role.HOD:
            dept = get_hod_department(request.user)
            if dept and mat.department_id != dept.pk:
                raise PermissionDenied("HODs can only upload study materials for their own department.")
        elif request.user.role == User.Role.FACULTY:
            if not scope_subjects_queryset(request.user).filter(pk=mat.subject_id).exists():
                raise PermissionDenied("Faculty can only upload materials for their assigned subjects.")

        orig, size, ctype = form._file_meta
        mat.original_filename = orig
        mat.file_size = size
        mat.content_type = ctype
        mat.save()

        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.CREATE,
            target_model="StudyMaterial",
            target_id=str(mat.pk),
            summary=f"Uploaded study material '{mat.title}' ({mat.subject.code})",
        )
        messages.success(request, f"Study material '{mat.title}' uploaded securely.")
        return redirect("assignments:materials")


class StudyMaterialDownloadView(View):
    """Serve private study material strictly after enrollment/department authorization check."""

    def get(self, request, pk):
        material = scope_study_materials_queryset(request.user).filter(pk=pk).first()
        if material is None:
            raise PermissionDenied("You are not authorized to download this study material.")
        return build_private_file_response(
            material.file,
            download_name=material.original_filename,
            content_type=material.content_type,
        )
