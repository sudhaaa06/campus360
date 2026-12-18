"""DRF API views for Campus360 academic structure, enrollments, allocations, and calendar."""
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from rest_framework import generics

from apps.academics.models import (
    AcademicEvent,
    AcademicYear,
    Course,
    Department,
    Section,
    Semester,
    Subject,
)
from apps.academics.serializers import (
    AcademicEventSerializer,
    AcademicYearSerializer,
    CourseSerializer,
    DepartmentSerializer,
    SectionSerializer,
    SemesterSerializer,
    SubjectSerializer,
)
from apps.accounts.models import AdminAuditLog
from apps.accounts.permissions import ReadOnlyOrInstitutionalAdmin
from apps.accounts.scoping import (
    scope_assignments_queryset,
    scope_courses_queryset,
    scope_departments_queryset,
    scope_enrollments_queryset,
    scope_sections_queryset,
    scope_subjects_queryset,
)
from apps.accounts.services import record_admin_audit
from apps.faculty.serializers import FacultySubjectAssignmentSerializer
from apps.students.serializers import StudentEnrollmentSerializer


class APIDepartmentListCreateView(generics.ListCreateAPIView):
    permission_classes = [ReadOnlyOrInstitutionalAdmin]
    serializer_class = DepartmentSerializer

    def get_queryset(self):
        return scope_departments_queryset(self.request.user)

    def perform_create(self, serializer):
        obj = serializer.save()
        record_admin_audit(self.request, actor=self.request.user, action=AdminAuditLog.Action.CREATE, target_model="Department", target_id=str(obj.pk), summary=f"API created department {obj.code}")


class APIDepartmentDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = [ReadOnlyOrInstitutionalAdmin]
    serializer_class = DepartmentSerializer

    def get_object(self):
        dept = get_object_or_404(Department, pk=self.kwargs["pk"])
        if not scope_departments_queryset(self.request.user, include_archived=self.request.user.is_institutional_admin).filter(pk=dept.pk).exists():
            raise PermissionDenied("You do not have permission to access this department.")
        return dept


class APIAcademicYearListCreateView(generics.ListCreateAPIView):
    permission_classes = [ReadOnlyOrInstitutionalAdmin]
    serializer_class = AcademicYearSerializer
    queryset = AcademicYear.objects.filter(is_archived=False)


class APISemesterListCreateView(generics.ListCreateAPIView):
    permission_classes = [ReadOnlyOrInstitutionalAdmin]
    serializer_class = SemesterSerializer
    queryset = Semester.objects.select_related("academic_year").filter(is_archived=False)


class APICourseListCreateView(generics.ListCreateAPIView):
    permission_classes = [ReadOnlyOrInstitutionalAdmin]
    serializer_class = CourseSerializer

    def get_queryset(self):
        return scope_courses_queryset(self.request.user)


class APISubjectListCreateView(generics.ListCreateAPIView):
    permission_classes = [ReadOnlyOrInstitutionalAdmin]
    serializer_class = SubjectSerializer

    def get_queryset(self):
        return scope_subjects_queryset(self.request.user)


class APISectionListCreateView(generics.ListCreateAPIView):
    permission_classes = [ReadOnlyOrInstitutionalAdmin]
    serializer_class = SectionSerializer

    def get_queryset(self):
        return scope_sections_queryset(self.request.user)


class APISectionDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = [ReadOnlyOrInstitutionalAdmin]
    serializer_class = SectionSerializer

    def get_object(self):
        section = get_object_or_404(Section, pk=self.kwargs["pk"])
        if not scope_sections_queryset(self.request.user, include_archived=self.request.user.is_institutional_admin).filter(pk=section.pk).exists():
            raise PermissionDenied("You do not have permission to access this section.")
        return section


class APIAcademicEventListCreateView(generics.ListCreateAPIView):
    permission_classes = [ReadOnlyOrInstitutionalAdmin]
    serializer_class = AcademicEventSerializer
    queryset = AcademicEvent.objects.select_related("academic_year", "department").filter(is_archived=False)


class APIAcademicEnrollmentListCreateView(generics.ListCreateAPIView):
    permission_classes = [ReadOnlyOrInstitutionalAdmin]
    serializer_class = StudentEnrollmentSerializer

    def get_queryset(self):
        return scope_enrollments_queryset(self.request.user)


class APIAcademicAllocationListCreateView(generics.ListCreateAPIView):
    permission_classes = [ReadOnlyOrInstitutionalAdmin]
    serializer_class = FacultySubjectAssignmentSerializer

    def get_queryset(self):
        return scope_assignments_queryset(self.request.user)
