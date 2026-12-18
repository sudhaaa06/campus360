"""DRF API endpoints for Campus360 Phase 6 Digital Leave Management."""
from rest_framework import generics, serializers
from rest_framework.permissions import AllowAny

from apps.attendance.leave_models import LeaveApplication
from apps.attendance.leave_services import scope_leave_applications_queryset


class LeaveApplicationSerializer(serializers.ModelSerializer):
    register_number = serializers.CharField(source="student.register_number", read_only=True)
    student_name = serializers.CharField(source="student.user.full_name", read_only=True)
    section_name = serializers.CharField(source="section.name", read_only=True)

    class Meta:
        model = LeaveApplication
        fields = [
            "id",
            "register_number",
            "student_name",
            "section_name",
            "leave_type",
            "start_date",
            "end_date",
            "total_days",
            "reason",
            "status",
            "advisor_remarks",
            "hod_remarks",
            "created_at",
        ]


class APILeaveListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = LeaveApplicationSerializer

    def get_queryset(self):
        return scope_leave_applications_queryset(self.request.user)
