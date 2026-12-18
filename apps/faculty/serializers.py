"""DRF serializers for Campus360 faculty CRUD and assignment endpoints."""
from rest_framework import serializers

from apps.academics.models import Department
from apps.accounts.models import User
from apps.faculty.models import FacultyProfile, FacultySubjectAssignment


class FacultyProfileSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(source="user.full_name", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    phone_number = serializers.CharField(source="user.phone_number", read_only=True)
    department_code = serializers.CharField(source="department.code", read_only=True)
    availability_display = serializers.CharField(source="get_availability_status_display", read_only=True)

    class Meta:
        model = FacultyProfile
        fields = [
            "id",
            "user",
            "full_name",
            "email",
            "phone_number",
            "employee_id",
            "department",
            "department_code",
            "designation",
            "specialization",
            "qualification",
            "experience_years",
            "joining_date",
            "office_room",
            "availability_status",
            "availability_display",
            "availability_notes",
            "is_active",
            "is_archived",
        ]


class FacultyCreateAPISerializer(serializers.Serializer):
    email = serializers.EmailField()
    full_name = serializers.CharField(max_length=150)
    phone_number = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    role = serializers.ChoiceField(choices=[User.Role.FACULTY, User.Role.HOD], default=User.Role.FACULTY)
    initial_password = serializers.CharField(required=False, allow_blank=True, write_only=True, default="")
    employee_id = serializers.CharField(max_length=32)
    department = serializers.PrimaryKeyRelatedField(queryset=Department.objects.filter(is_archived=False))
    designation = serializers.CharField(max_length=80, default="Assistant Professor")
    qualification = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    experience_years = serializers.DecimalField(max_digits=4, decimal_places=1, min_value=0, default=0)
    specialization = serializers.CharField(max_length=150, required=False, allow_blank=True, default="")
    office_room = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    availability_status = serializers.ChoiceField(
        choices=FacultyProfile.AvailabilityStatus.choices,
        default=FacultyProfile.AvailabilityStatus.AVAILABLE,
    )

    def validate_email(self, value):
        normalized = value.strip().lower()
        if User.objects.filter(email__iexact=normalized).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return normalized

    def validate_employee_id(self, value):
        emp_id = value.strip().upper()
        if FacultyProfile.objects.filter(employee_id__iexact=emp_id).exists():
            raise serializers.ValidationError("Employee ID already exists.")
        return emp_id


class FacultySubjectAssignmentSerializer(serializers.ModelSerializer):
    faculty_name = serializers.CharField(source="faculty.user.full_name", read_only=True)
    subject_code = serializers.CharField(source="subject.code", read_only=True)
    subject_name = serializers.CharField(source="subject.name", read_only=True)
    section_name = serializers.CharField(source="section.name", read_only=True)

    class Meta:
        model = FacultySubjectAssignment
        fields = [
            "id",
            "faculty",
            "faculty_name",
            "subject",
            "subject_code",
            "subject_name",
            "section",
            "section_name",
            "academic_year",
            "semester",
            "is_primary",
            "is_active",
        ]
