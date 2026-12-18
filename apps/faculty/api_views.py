"""DRF API views for Faculty CRUD, archival, and assignments."""
import secrets

from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import AdminAuditLog, User
from apps.accounts.permissions import IsInstitutionalAdmin, ReadOnlyOrInstitutionalAdmin
from apps.accounts.scoping import scope_assignments_queryset, scope_faculty_queryset
from apps.accounts.services import record_admin_audit
from apps.faculty.models import FacultyProfile
from apps.faculty.serializers import (
    FacultyCreateAPISerializer,
    FacultyProfileSerializer,
    FacultySubjectAssignmentSerializer,
)


class APIFacultyListView(generics.ListCreateAPIView):
    permission_classes = [ReadOnlyOrInstitutionalAdmin]

    def get_queryset(self):
        include_archived = self.request.query_params.get("archived") == "1" and self.request.user.is_institutional_admin
        return scope_faculty_queryset(self.request.user, include_archived=include_archived).order_by("employee_id")

    def get_serializer_class(self):
        if self.request.method == "POST":
            return FacultyCreateAPISerializer
        return FacultyProfileSerializer

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        raw_pw = data.get("initial_password") or f"C360!{secrets.token_urlsafe(10)}"
        user = User.objects.create_user(
            email=data["email"],
            password=raw_pw,
            full_name=data["full_name"].strip(),
            phone_number=data.get("phone_number", ""),
            role=data["role"],
            must_change_password=not bool(data.get("initial_password")),
        )
        faculty = FacultyProfile.objects.create(
            user=user,
            employee_id=data["employee_id"],
            department=data["department"],
            designation=data["designation"],
            qualification=data.get("qualification", ""),
            experience_years=data["experience_years"],
            specialization=data.get("specialization", ""),
            office_room=data.get("office_room", ""),
            availability_status=data["availability_status"],
        )
        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.CREATE,
            target_model="FacultyProfile",
            target_id=str(faculty.pk),
            summary=f"API created faculty {faculty.employee_id}",
        )
        return Response(FacultyProfileSerializer(faculty).data, status=status.HTTP_201_CREATED)


class APIFacultyDetailView(generics.RetrieveUpdateAPIView):
    permission_classes = [ReadOnlyOrInstitutionalAdmin]
    serializer_class = FacultyProfileSerializer

    def get_object(self):
        faculty = get_object_or_404(FacultyProfile, pk=self.kwargs["pk"])
        include_archived = self.request.user.is_institutional_admin
        if not scope_faculty_queryset(self.request.user, include_archived=include_archived).filter(pk=faculty.pk).exists():
            raise PermissionDenied("You are not authorized to access this faculty profile.")
        return faculty

    def perform_update(self, serializer):
        updated = serializer.save()
        record_admin_audit(
            self.request,
            actor=self.request.user,
            action=AdminAuditLog.Action.UPDATE,
            target_model="FacultyProfile",
            target_id=str(updated.pk),
            summary=f"API updated faculty {updated.employee_id}",
        )


class APIFacultyArchiveToggleView(APIView):
    permission_classes = [IsInstitutionalAdmin]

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
            summary=f"API {'archived' if archive_target else 'restored'} faculty {faculty.employee_id}",
        )
        return Response(FacultyProfileSerializer(faculty).data, status=status.HTTP_200_OK)


class APIFacultyAssignmentListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = FacultySubjectAssignmentSerializer

    def get_queryset(self):
        return scope_assignments_queryset(self.request.user)
