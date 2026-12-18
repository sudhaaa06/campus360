"""DRF API endpoints for Placement Drives, Smart Eligibility Check, Analytics & Applications."""
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404
from rest_framework import generics, serializers
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import User
from apps.placements.analytics import build_placement_analytics
from apps.placements.eligibility import evaluate_student_eligibility
from apps.placements.models import PlacementApplication, PlacementDrive
from apps.students.models import StudentProfile


class PlacementDriveSerializer(serializers.ModelSerializer):
    company_name = serializers.CharField(source="company.name", read_only=True)

    class Meta:
        model = PlacementDrive
        fields = [
            "id",
            "company_name",
            "job_title",
            "salary_package_lpa",
            "job_location",
            "minimum_cgpa",
            "max_active_arrears",
            "application_deadline",
            "is_active",
        ]


class APIPlacementDriveListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = PlacementDriveSerializer
    queryset = PlacementDrive.objects.filter(is_active=True).select_related("company")


class APIDriveEligibilityCheckView(APIView):
    """Evaluate authenticated student's eligibility against a specific drive."""

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        drive = get_object_or_404(PlacementDrive, pk=pk)
        if request.user.role == User.Role.STUDENT:
            student = get_object_or_404(StudentProfile, user=request.user, is_archived=False)
        else:
            stu_id = request.query_params.get("student_id")
            if not stu_id or not (request.user.is_institutional_admin or request.user.role == User.Role.PLACEMENT_OFFICER):
                raise PermissionDenied("Specify a student_id as Placement Officer/Admin.")
            student = get_object_or_404(StudentProfile, pk=stu_id)

        result = evaluate_student_eligibility(student, drive)
        result["cgpa"] = str(result["cgpa"]) if result["cgpa"] is not None else None
        return Response(result)


class APIPlacementAnalyticsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        if request.user.role in {User.Role.STUDENT, User.Role.PARENT}:
            raise PermissionDenied("Placement cohort analytics are restricted to institutional staff.")
        data = build_placement_analytics()
        return Response(
            {
                "total_companies": data["total_companies"],
                "registered_candidates": data["registered_candidates"],
                "eligible_candidates": data["eligible_candidates"],
                "students_placed": data["students_placed"],
                "placement_percentage": str(data["placement_percentage"]),
                "average_salary_lpa": str(data["average_salary_lpa"]),
            }
        )
