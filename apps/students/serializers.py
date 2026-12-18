"""DRF serializers for Campus360 student, enrollment, and bulk import endpoints."""
from rest_framework import serializers

from apps.academics.models import Course, Department, Section
from apps.accounts.models import User
from apps.students.models import StudentEnrollment, StudentProfile


class StudentProfileSerializer(serializers.ModelSerializer):
    full_name = serializers.CharField(source="user.full_name", read_only=True)
    email = serializers.EmailField(source="user.email", read_only=True)
    phone_number = serializers.CharField(source="user.phone_number", read_only=True)
    department_code = serializers.CharField(source="department.code", read_only=True)
    course_code = serializers.CharField(source="course.code", read_only=True)

    class Meta:
        model = StudentProfile
        fields = [
            "id",
            "user",
            "full_name",
            "email",
            "phone_number",
            "register_number",
            "roll_number",
            "department",
            "department_code",
            "course",
            "course_code",
            "admission_year",
            "admission_date",
            "admission_type",
            "current_semester_number",
            "date_of_birth",
            "gender",
            "blood_group",
            "guardian_phone",
            "address",
            "is_placement_eligible",
            "academic_status",
            "is_archived",
            "archived_at",
        ]


class StudentCreateAPISerializer(serializers.Serializer):
    email = serializers.EmailField()
    full_name = serializers.CharField(max_length=150)
    phone_number = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    initial_password = serializers.CharField(required=False, allow_blank=True, write_only=True, default="")
    register_number = serializers.CharField(max_length=32)
    roll_number = serializers.CharField(max_length=32)
    department = serializers.PrimaryKeyRelatedField(queryset=Department.objects.filter(is_archived=False))
    course = serializers.PrimaryKeyRelatedField(queryset=Course.objects.filter(is_archived=False))
    admission_year = serializers.IntegerField(min_value=2000, max_value=2100)
    admission_date = serializers.DateField(required=False, allow_null=True)
    admission_type = serializers.ChoiceField(choices=StudentProfile.AdmissionType.choices, default=StudentProfile.AdmissionType.REGULAR)
    current_semester_number = serializers.IntegerField(min_value=1, max_value=12, default=1)
    date_of_birth = serializers.DateField(required=False, allow_null=True)
    gender = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    blood_group = serializers.CharField(max_length=10, required=False, allow_blank=True, default="")
    guardian_phone = serializers.CharField(max_length=20, required=False, allow_blank=True, default="")
    address = serializers.CharField(required=False, allow_blank=True, default="")
    academic_status = serializers.ChoiceField(choices=StudentProfile.AcademicStatus.choices, default=StudentProfile.AcademicStatus.ACTIVE)
    is_placement_eligible = serializers.BooleanField(default=False)
    section = serializers.PrimaryKeyRelatedField(queryset=Section.objects.filter(is_archived=False), required=False, allow_null=True)

    def validate_email(self, value):
        normalized = value.strip().lower()
        if User.objects.filter(email__iexact=normalized).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return normalized

    def validate_register_number(self, value):
        reg_no = value.strip().upper()
        if StudentProfile.objects.filter(register_number__iexact=reg_no).exists():
            raise serializers.ValidationError("Registration number already exists.")
        return reg_no

    def validate(self, attrs):
        if attrs["course"].department_id != attrs["department"].id:
            raise serializers.ValidationError({"course": "Course must belong to the selected department."})
        return attrs


class StudentEnrollmentSerializer(serializers.ModelSerializer):
    register_number = serializers.CharField(source="student.register_number", read_only=True)
    student_name = serializers.CharField(source="student.user.full_name", read_only=True)
    section_name = serializers.CharField(source="section.name", read_only=True)
    semester_name = serializers.CharField(source="semester.name", read_only=True)

    class Meta:
        model = StudentEnrollment
        fields = [
            "id",
            "student",
            "register_number",
            "student_name",
            "section",
            "section_name",
            "academic_year",
            "semester",
            "semester_name",
            "status",
            "enrolled_at",
        ]
