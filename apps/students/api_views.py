"""DRF API views for Student CRUD, archival, CSV import, and protected exports."""
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import AdminAuditLog, User
from apps.accounts.permissions import IsInstitutionalAdmin, ReadOnlyOrInstitutionalAdmin
from apps.accounts.scoping import scope_enrollments_queryset, scope_students_queryset
from apps.accounts.services import record_admin_audit
from apps.students.models import StudentProfile
from apps.students.serializers import (
    StudentCreateAPISerializer,
    StudentEnrollmentSerializer,
    StudentProfileSerializer,
)
from apps.students.services import (
    build_students_csv_response,
    build_students_pdf_bytes,
    commit_student_csv_import,
    create_student_record,
    set_student_archive_state,
    validate_student_csv,
)
from apps.students.views import EXPORT_ALLOWED_ROLES


class APIStudentListView(generics.ListCreateAPIView):
    """List scoped students or create a new student (Institutional Admin only)."""

    permission_classes = [ReadOnlyOrInstitutionalAdmin]

    def get_queryset(self):
        include_archived = self.request.query_params.get("archived") == "1" and self.request.user.is_institutional_admin
        return scope_students_queryset(self.request.user, include_archived=include_archived).order_by("register_number")

    def get_serializer_class(self):
        if self.request.method == "POST":
            return StudentCreateAPISerializer
        return StudentProfileSerializer

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        student, _ = create_student_record(serializer.validated_data, actor=request.user, request=request)
        return Response(StudentProfileSerializer(student).data, status=status.HTTP_201_CREATED)


class APIStudentDetailView(generics.RetrieveUpdateAPIView):
    """Retrieve scoped student or update student metadata (Institutional Admin only)."""

    permission_classes = [ReadOnlyOrInstitutionalAdmin]
    serializer_class = StudentProfileSerializer

    def get_object(self):
        student = get_object_or_404(StudentProfile, pk=self.kwargs["pk"])
        include_archived = self.request.user.is_institutional_admin
        if not scope_students_queryset(self.request.user, include_archived=include_archived).filter(pk=student.pk).exists():
            raise PermissionDenied("You are not authorized to access this student record.")
        return student

    def perform_update(self, serializer):
        updated = serializer.save()
        record_admin_audit(
            self.request,
            actor=self.request.user,
            action=AdminAuditLog.Action.UPDATE,
            target_model="StudentProfile",
            target_id=str(updated.pk),
            summary=f"API updated student {updated.register_number}",
        )


class APIStudentArchiveToggleView(APIView):
    """Archive or restore a student record (Institutional Admin only)."""

    permission_classes = [IsInstitutionalAdmin]

    def post(self, request, pk):
        student = get_object_or_404(StudentProfile.objects.select_related("user"), pk=pk)
        set_student_archive_state(student, archive=not student.is_archived, actor=request.user, request=request)
        return Response(StudentProfileSerializer(student).data, status=status.HTTP_200_OK)


class APIStudentBulkImportView(APIView):
    """Bulk CSV preview and transactional commit endpoint (Institutional Admin only)."""

    permission_classes = [IsInstitutionalAdmin]
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    def post(self, request):
        csv_file = request.FILES.get("csv_file")
        if not csv_file:
            return Response({"detail": "csv_file is required."}, status=status.HTTP_400_BAD_REQUEST)

        preview = validate_student_csv(csv_file.read())
        commit = str(request.data.get("commit", "false")).lower() in {"1", "true", "yes"}
        if not commit:
            return Response(preview, status=status.HTTP_200_OK)

        if preview["error_count"] > 0 or preview["header_errors"]:
            return Response(preview, status=status.HTTP_400_BAD_REQUEST)

        try:
            created_count = commit_student_csv_import(preview["valid_payloads"], actor=request.user, request=request)
        except ValidationError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response({"imported": created_count}, status=status.HTTP_201_CREATED)


class APIStudentExportView(APIView):
    """Permission-protected CSV/PDF student export endpoint."""

    permission_classes = [IsAuthenticated]

    def get(self, request, fmt: str):
        if not (request.user.is_superuser or request.user.role in EXPORT_ALLOWED_ROLES):
            raise PermissionDenied("Your role is not permitted to export student rosters.")
        qs = scope_students_queryset(request.user).order_by("register_number")
        record_admin_audit(
            request,
            actor=request.user,
            action=AdminAuditLog.Action.EXPORT,
            target_model="StudentProfile",
            summary=f"API exported {qs.count()} student records ({fmt.upper()})",
        )
        if fmt == "csv":
            return build_students_csv_response(qs)
        if fmt == "pdf":
            pdf_bytes = build_students_pdf_bytes(qs, exported_by=request.user)
            response = HttpResponse(pdf_bytes, content_type="application/pdf")
            response["Content-Disposition"] = 'attachment; filename="campus360_students_roster.pdf"'
            return response
        return Response({"detail": "Unsupported export format."}, status=status.HTTP_400_BAD_REQUEST)


class APIEnrollmentListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = StudentEnrollmentSerializer

    def get_queryset(self):
        return scope_enrollments_queryset(self.request.user)
