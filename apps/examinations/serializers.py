"""DRF serializers for Campus360 Phase 5 Examinations & Grading APIs."""
from rest_framework import serializers

from apps.examinations.models import Examination, GradingScheme, StudentMark


class GradingSchemeSerializer(serializers.ModelSerializer):
    class Meta:
        model = GradingScheme
        fields = ["id", "name", "department", "max_grade_point", "is_active"]


class ExaminationSerializer(serializers.ModelSerializer):
    subject_code = serializers.CharField(source="subject.code", read_only=True)
    subject_name = serializers.CharField(source="subject.name", read_only=True)
    section_name = serializers.CharField(source="section.name", read_only=True)

    class Meta:
        model = Examination
        fields = [
            "id",
            "department",
            "semester",
            "section",
            "section_name",
            "subject",
            "subject_code",
            "subject_name",
            "title",
            "exam_type",
            "exam_date",
            "max_marks",
            "passing_marks",
            "result_status",
        ]


class StudentMarkSerializer(serializers.ModelSerializer):
    register_number = serializers.CharField(source="student.register_number", read_only=True)
    subject_code = serializers.CharField(source="examination.subject.code", read_only=True)
    exam_title = serializers.CharField(source="examination.title", read_only=True)
    exam_type = serializers.CharField(source="examination.exam_type", read_only=True)
    max_marks = serializers.DecimalField(source="examination.max_marks", max_digits=6, decimal_places=2, read_only=True)

    class Meta:
        model = StudentMark
        fields = [
            "id",
            "examination",
            "exam_title",
            "exam_type",
            "subject_code",
            "register_number",
            "marks_obtained",
            "max_marks",
            "is_absent",
            "percentage",
            "letter_grade",
            "grade_point",
            "is_pass",
        ]
