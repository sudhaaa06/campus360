"""DRF API views for Campus360 Smart Attendance, Calculator, and QR Check-in."""
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.accounts.scoping import scope_students_queryset
from apps.attendance.calculator import (
    calculate_attendance_metrics,
    compute_student_attendance_summary,
)
from apps.attendance.qr import verify_qr_session_token
from apps.attendance.serializers import (
    AttendanceCorrectionSerializer,
    AttendanceRecordSerializer,
    AttendanceSessionSerializer,
)
from apps.attendance.services import (
    process_qr_checkin,
    scope_attendance_records_queryset,
    scope_attendance_sessions_queryset,
    scope_correction_requests_queryset,
)
from apps.students.models import StudentProfile


class APIAttendanceSessionListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = AttendanceSessionSerializer

    def get_queryset(self):
        return scope_attendance_sessions_queryset(self.request.user)


class APIAttendanceRecordListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = AttendanceRecordSerializer

    def get_queryset(self):
        return scope_attendance_records_queryset(self.request.user)


class APIAttendanceCalculatorView(APIView):
    """Evaluate Smart Attendance Calculator metrics via API."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            attended = int(request.query_params.get("attended", 0))
            total = int(request.query_params.get("total", 0))
            threshold = float(request.query_params.get("threshold", 75.0))
        except (ValueError, TypeError):
            return Response({"detail": "Invalid numeric parameters."}, status=status.HTTP_400_BAD_REQUEST)

        result = calculate_attendance_metrics(attended=attended, total=total, threshold=threshold)
        result["percentage"] = str(result["percentage"])
        result["threshold"] = str(result["threshold"])
        return Response(result, status=status.HTTP_200_OK)


class APIStudentAttendanceSummaryView(APIView):
    """Return scoped live attendance summary for a student."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk=None):
        if pk:
            student = get_object_or_404(StudentProfile, pk=pk)
            if not scope_students_queryset(request.user).filter(pk=student.pk).exists():
                raise PermissionDenied("You are not authorized to access this student's attendance.")
        else:
            student = scope_students_queryset(request.user).first()
            if student is None:
                return Response({"detail": "No student profile in scope."}, status=status.HTTP_404_NOT_FOUND)

        summary = compute_student_attendance_summary(student)
        return Response(
            {
                "student_id": str(student.pk),
                "register_number": student.register_number,
                "overall": {
                    "attended": summary["overall"]["attended"],
                    "total": summary["overall"]["total"],
                    "percentage": str(summary["overall"]["percentage"]),
                    "is_eligible": summary["overall"]["is_eligible"],
                    "status": summary["overall"]["status"],
                    "required_consecutive": summary["overall"]["required_consecutive"],
                    "max_missable": summary["overall"]["max_missable"],
                },
                "subjects": [
                    {
                        "subject_code": s["subject"].code,
                        "subject_name": s["subject"].name,
                        "attended": s["attended"],
                        "total": s["total"],
                        "percentage": str(s["percentage"]),
                        "is_eligible": s["is_eligible"],
                        "required_consecutive": s["required_consecutive"],
                        "max_missable": s["max_missable"],
                    }
                    for s in summary["subjects"]
                ],
                "consecutive_absences": summary["consecutive_absences"],
            }
        )


class APIQRCheckinView(APIView):
    """Authenticated Student QR Check-in API endpoint."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        if request.user.role != User.Role.STUDENT:
            raise PermissionDenied("Only authenticated students can submit QR check-ins.")
        student = StudentProfile.objects.filter(user=request.user, is_archived=False).first()
        if student is None:
            raise PermissionDenied("No active student profile found.")

        token = (request.data.get("token") or "").strip()
        session, error = verify_qr_session_token(token)
        if error:
            return Response({"detail": error}, status=status.HTTP_400_BAD_REQUEST)

        record, checkin_error = process_qr_checkin(student, session, request.user)
        if checkin_error:
            code = status.HTTP_403_FORBIDDEN if "not actively enrolled" in checkin_error else status.HTTP_409_CONFLICT
            return Response({"detail": checkin_error}, status=code)

        return Response(AttendanceRecordSerializer(record).data, status=status.HTTP_201_CREATED)


class APIAttendanceCorrectionListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = AttendanceCorrectionSerializer

    def get_queryset(self):
        return scope_correction_requests_queryset(self.request.user)
