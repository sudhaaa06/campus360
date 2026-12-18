"""DRF serializers for Campus360 Phase 5 Assignments & Study Materials."""
from rest_framework import serializers

from apps.assignments.models import Assignment, AssignmentSubmission, StudyMaterial


class StudyMaterialSerializer(serializers.ModelSerializer):
    subject_code = serializers.CharField(source="subject.code", read_only=True)

    class Meta:
        model = StudyMaterial
        fields = [
            "id",
            "subject",
            "subject_code",
            "section",
            "title",
            "material_type",
            "original_filename",
            "file_size",
            "is_published",
            "created_at",
        ]


class AssignmentSerializer(serializers.ModelSerializer):
    subject_code = serializers.CharField(source="subject.code", read_only=True)
    section_name = serializers.CharField(source="section.name", read_only=True)

    class Meta:
        model = Assignment
        fields = [
            "id",
            "section",
            "section_name",
            "subject",
            "subject_code",
            "title",
            "max_marks",
            "due_at",
            "allow_late_submission",
            "is_published",
        ]


class AssignmentSubmissionSerializer(serializers.ModelSerializer):
    register_number = serializers.CharField(source="student.register_number", read_only=True)
    assignment_title = serializers.CharField(source="assignment.title", read_only=True)

    class Meta:
        model = AssignmentSubmission
        fields = [
            "id",
            "assignment",
            "assignment_title",
            "register_number",
            "original_filename",
            "status",
            "is_late",
            "marks_obtained",
            "feedback",
            "submitted_at",
            "evaluated_at",
        ]
