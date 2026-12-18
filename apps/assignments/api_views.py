"""DRF API views for Campus360 Assignments, Submissions, and Study Materials."""
from rest_framework import generics
from rest_framework.permissions import IsAuthenticated

from apps.accounts.models import User
from apps.assignments.models import AssignmentSubmission
from apps.assignments.serializers import (
    AssignmentSerializer,
    AssignmentSubmissionSerializer,
    StudyMaterialSerializer,
)
from apps.assignments.services import (
    scope_assignments_queryset_p5,
    scope_study_materials_queryset,
)


class APIAssignmentListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = AssignmentSerializer

    def get_queryset(self):
        return scope_assignments_queryset_p5(self.request.user)


class APIStudyMaterialListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = StudyMaterialSerializer

    def get_queryset(self):
        return scope_study_materials_queryset(self.request.user)


class APIAssignmentSubmissionListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = AssignmentSubmissionSerializer

    def get_queryset(self):
        user = self.request.user
        base = AssignmentSubmission.objects.select_related("assignment", "student")
        if user.role == User.Role.STUDENT:
            return base.filter(student__user=user)
        if user.role == User.Role.PARENT:
            return base.filter(student__parents__user=user)
        scoped_assigns = scope_assignments_queryset_p5(user)
        return base.filter(assignment__in=scoped_assigns)
