"""DRF API endpoints for Campus360 Phase 6 Smart Timetable."""
from rest_framework import generics
from rest_framework.permissions import AllowAny
from rest_framework.serializers import CharField, ModelSerializer

from apps.academics.timetable_models import CampusRoom, TimetableEntry
from apps.academics.timetable_services import scope_timetable_entries_queryset


class CampusRoomSerializer(ModelSerializer):
    class Meta:
        model = CampusRoom
        fields = ["id", "code", "name", "room_type", "capacity", "building", "is_active"]


class TimetableEntrySerializer(ModelSerializer):
    section_name = CharField(source="section.name", read_only=True)
    subject_code = CharField(source="subject.code", read_only=True)
    subject_name = CharField(source="subject.name", read_only=True)
    faculty_name = CharField(source="faculty.user.full_name", read_only=True)
    room_code = CharField(source="room.code", read_only=True)
    day_name = CharField(read_only=True)

    class Meta:
        model = TimetableEntry
        fields = [
            "id",
            "semester",
            "section",
            "section_name",
            "subject",
            "subject_code",
            "subject_name",
            "faculty",
            "faculty_name",
            "room",
            "room_code",
            "day_of_week",
            "day_name",
            "period_number",
            "is_manual_override",
        ]


class APITimetableEntryListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = TimetableEntrySerializer

    def get_queryset(self):
        return scope_timetable_entries_queryset(self.request.user)


class APICampusRoomListView(generics.ListAPIView):
    permission_classes = [AllowAny]
    serializer_class = CampusRoomSerializer
    queryset = CampusRoom.objects.filter(is_archived=False, is_active=True)
