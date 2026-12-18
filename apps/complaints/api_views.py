"""DRF serializers & API views for Campus360 Phase 6 Campus Complaint Management."""
from rest_framework import generics, serializers
from rest_framework.permissions import IsAuthenticated

from apps.complaints.models import Complaint
from apps.complaints.services import scope_complaints_queryset


class ComplaintSerializer(serializers.ModelSerializer):
    department_code = serializers.CharField(source="department.code", read_only=True, default="")
    assigned_to_name = serializers.CharField(source="assigned_to.full_name", read_only=True, default="")

    class Meta:
        model = Complaint
        fields = [
            "id",
            "ticket_id",
            "category",
            "priority",
            "title",
            "department_code",
            "assigned_to_name",
            "status",
            "escalation_level",
            "student_rating",
            "created_at",
        ]


class APIComplaintListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = ComplaintSerializer

    def get_queryset(self):
        return scope_complaints_queryset(self.request.user)
