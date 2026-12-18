"""DRF serializers for Campus360 academic structure and calendar models."""
from rest_framework import serializers

from apps.academics.models import (
    AcademicEvent,
    AcademicYear,
    Course,
    Department,
    Section,
    Semester,
    Subject,
)


class DepartmentSerializer(serializers.ModelSerializer):
    hod_name = serializers.CharField(source="hod.full_name", read_only=True, default="")

    class Meta:
        model = Department
        fields = ["id", "code", "name", "short_name", "description", "hod", "hod_name", "established_year", "is_active", "is_archived"]


class AcademicYearSerializer(serializers.ModelSerializer):
    class Meta:
        model = AcademicYear
        fields = ["id", "label", "start_date", "end_date", "is_current", "is_archived"]


class SemesterSerializer(serializers.ModelSerializer):
    academic_year_label = serializers.CharField(source="academic_year.label", read_only=True)

    class Meta:
        model = Semester
        fields = ["id", "academic_year", "academic_year_label", "number", "name", "term_type", "start_date", "end_date", "is_current", "is_archived"]


class CourseSerializer(serializers.ModelSerializer):
    department_code = serializers.CharField(source="department.code", read_only=True)

    class Meta:
        model = Course
        fields = ["id", "department", "department_code", "code", "name", "degree_level", "duration_years", "total_semesters", "is_active", "is_archived"]


class SubjectSerializer(serializers.ModelSerializer):
    course_code = serializers.CharField(source="course.code", read_only=True)
    department_code = serializers.CharField(source="department.code", read_only=True)

    class Meta:
        model = Subject
        fields = ["id", "department", "department_code", "course", "course_code", "code", "name", "semester_number", "credits", "subject_type", "is_active", "is_archived"]


class SectionSerializer(serializers.ModelSerializer):
    course_code = serializers.CharField(source="course.code", read_only=True)
    semester_name = serializers.CharField(source="semester.name", read_only=True)
    class_advisor_name = serializers.CharField(source="class_advisor.user.full_name", read_only=True, default="")

    class Meta:
        model = Section
        fields = [
            "id",
            "course",
            "course_code",
            "academic_year",
            "semester",
            "semester_name",
            "name",
            "batch_label",
            "capacity",
            "class_advisor",
            "class_advisor_name",
            "is_active",
            "is_archived",
        ]


class AcademicEventSerializer(serializers.ModelSerializer):
    academic_year_label = serializers.CharField(source="academic_year.label", read_only=True)
    department_code = serializers.CharField(source="department.code", read_only=True, default="ALL")
    event_type_display = serializers.CharField(source="get_event_type_display", read_only=True)

    class Meta:
        model = AcademicEvent
        fields = [
            "id",
            "academic_year",
            "academic_year_label",
            "semester",
            "department",
            "department_code",
            "title",
            "event_type",
            "event_type_display",
            "start_date",
            "end_date",
            "is_holiday",
            "description",
            "is_archived",
        ]
