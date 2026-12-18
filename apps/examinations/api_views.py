"""DRF API views for Examinations, Published Results, GPA/CGPA Calculator, and HOD Performance."""
from decimal import Decimal, InvalidOperation

from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from rest_framework import generics, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.scoping import scope_students_queryset
from apps.examinations.grading import (
    calculate_custom_cgpa,
    compute_credit_gpa,
    compute_student_academic_performance,
)
from apps.examinations.serializers import ExaminationSerializer, StudentMarkSerializer
from apps.examinations.services import (
    scope_examinations_queryset,
    scope_student_marks_queryset,
)
from apps.students.models import StudentProfile


class APIExaminationListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ExaminationSerializer

    def get_queryset(self):
        return scope_examinations_queryset(self.request.user)


class APIStudentMarkListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = StudentMarkSerializer

    def get_queryset(self):
        return scope_student_marks_queryset(self.request.user)


class APIStudentAcademicPerformanceView(APIView):
    """Return scoped published academic performance, SGPA history, and CGPA."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk=None):
        if pk:
            student = get_object_or_404(StudentProfile, pk=pk)
            if not scope_students_queryset(request.user).filter(pk=student.pk).exists():
                raise PermissionDenied("Not authorized for this student.")
        else:
            student = scope_students_queryset(request.user).first()
            if student is None:
                return Response({"detail": "No student profile in scope."}, status=status.HTTP_404_NOT_FOUND)

        perf = compute_student_academic_performance(student, include_unpublished=False)
        return Response(
            {
                "student_id": str(student.pk),
                "register_number": student.register_number,
                "grading_scheme": perf["scheme"].name,
                "cgpa": str(perf["cgpa"]),
                "latest_sgpa": str(perf["latest_sgpa"]),
                "total_credits": str(perf["total_credits"]),
                "overall_average_percentage": str(perf["overall_average_percentage"]),
                "semesters": [
                    {
                        "semester_number": s["semester_number"],
                        "sgpa": str(s["sgpa"]),
                        "credits": str(s["total_credits"]),
                        "average_percentage": str(s["average_percentage"]),
                    }
                    for s in perf["semester_summaries"]
                ],
                "grade_distribution": perf["grade_distribution"],
            }
        )


class APIGPACalculatorView(APIView):
    """Compute credit-weighted GPA and CGPA via JSON API."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        subjects = request.data.get("subjects", [])
        semesters = request.data.get("semesters", [])
        try:
            clean_subjects = [
                {
                    "credits": Decimal(str(row.get("credits", 0))),
                    "grade_point": Decimal(str(row.get("grade_point", 0))),
                    "is_pass": bool(row.get("is_pass", True)),
                }
                for row in subjects
            ]
            clean_sems = [
                {
                    "credits": Decimal(str(row.get("credits", 0))),
                    "sgpa": Decimal(str(row.get("sgpa", 0))),
                }
                for row in semesters
            ]
        except (InvalidOperation, TypeError, ValueError):
            return Response({"detail": "Invalid numeric credit or grade point values."}, status=status.HTTP_400_BAD_REQUEST)

        gpa_res = compute_credit_gpa(clean_subjects)
        cgpa_res = calculate_custom_cgpa(clean_sems)
        return Response(
            {
                "gpa": str(gpa_res["gpa"]),
                "gpa_credits": str(gpa_res["total_credits"]),
                "earned_credits": str(gpa_res["earned_credits"]),
                "cgpa": str(cgpa_res["cgpa"]),
                "cgpa_credits": str(cgpa_res["total_credits"]),
            },
            status=status.HTTP_200_OK,
        )
