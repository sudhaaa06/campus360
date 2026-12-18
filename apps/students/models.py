"""Student, Parent, and Enrollment models for Campus360."""
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class ParentProfile(models.Model):
    """Parent / guardian profile linked to one or more StudentProfiles."""

    class Relationship(models.TextChoices):
        FATHER = "FATHER", "Father"
        MOTHER = "MOTHER", "Mother"
        GUARDIAN = "GUARDIAN", "Guardian"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="parent_profile",
    )
    relationship = models.CharField(
        max_length=24,
        choices=Relationship.choices,
        default=Relationship.GUARDIAN,
    )
    occupation = models.CharField(max_length=120, blank=True)
    emergency_contact = models.CharField(max_length=20, blank=True)
    address = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["user__full_name"]

    def clean(self) -> None:
        if self.user_id and self.user.role != self.user.Role.PARENT:
            raise ValidationError({"user": "ParentProfile user must have the Parent role."})

    def __str__(self) -> str:
        return f"{self.user.full_name} ({self.get_relationship_display()})"


class StudentProfile(models.Model):
    """Academic profile for an enrolled student."""

    class AcademicStatus(models.TextChoices):
        ACTIVE = "ACTIVE", "Active"
        ON_LEAVE = "ON_LEAVE", "On Leave"
        GRADUATED = "GRADUATED", "Graduated"
        SUSPENDED = "SUSPENDED", "Suspended"

    class AdmissionType(models.TextChoices):
        REGULAR = "REGULAR", "Regular"
        LATERAL = "LATERAL", "Lateral Entry"
        TRANSFER = "TRANSFER", "Transfer"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="student_profile",
    )
    register_number = models.CharField(max_length=32, unique=True, db_index=True)
    roll_number = models.CharField(max_length=32, db_index=True)
    department = models.ForeignKey(
        "academics.Department",
        on_delete=models.PROTECT,
        related_name="students",
    )
    course = models.ForeignKey(
        "academics.Course",
        on_delete=models.PROTECT,
        related_name="students",
    )
    admission_year = models.PositiveIntegerField()
    admission_date = models.DateField(null=True, blank=True)
    admission_type = models.CharField(
        max_length=24,
        choices=AdmissionType.choices,
        default=AdmissionType.REGULAR,
    )
    current_semester_number = models.PositiveSmallIntegerField(default=1)
    parents = models.ManyToManyField(
        ParentProfile,
        blank=True,
        related_name="linked_students",
    )
    profile_photo = models.ImageField(
        upload_to="students/photos/",
        null=True,
        blank=True,
    )
    date_of_birth = models.DateField(null=True, blank=True)
    gender = models.CharField(max_length=20, blank=True)
    blood_group = models.CharField(max_length=10, blank=True)
    guardian_phone = models.CharField(max_length=20, blank=True)
    address = models.TextField(blank=True)
    is_placement_eligible = models.BooleanField(default=False, db_index=True)
    academic_status = models.CharField(
        max_length=20,
        choices=AcademicStatus.choices,
        default=AcademicStatus.ACTIVE,
        db_index=True,
    )
    is_archived = models.BooleanField(default=False, db_index=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="archived_students",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["register_number"]
        indexes = [
            models.Index(fields=["department", "academic_status"], name="idx_student_dept_status"),
            models.Index(fields=["course", "current_semester_number"], name="idx_student_course_sem"),
            models.Index(fields=["is_archived", "register_number"], name="idx_student_arch_reg"),
        ]

    def clean(self) -> None:
        if self.user_id and self.user.role != self.user.Role.STUDENT:
            raise ValidationError({"user": "StudentProfile user must have the Student role."})
        if self.course_id and self.department_id and self.course.department_id != self.department_id:
            raise ValidationError({"course": "Student course must belong to the selected Department."})

    def __str__(self) -> str:
        return f"{self.register_number} — {self.user.full_name}"


class StudentEnrollment(models.Model):
    """Links a student to a Section for a specific AcademicYear and Semester."""

    class Status(models.TextChoices):
        ENROLLED = "ENROLLED", "Enrolled"
        COMPLETED = "COMPLETED", "Completed"
        DROPPED = "DROPPED", "Dropped"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey(
        StudentProfile,
        on_delete=models.CASCADE,
        related_name="enrollments",
    )
    section = models.ForeignKey(
        "academics.Section",
        on_delete=models.PROTECT,
        related_name="enrollments",
    )
    academic_year = models.ForeignKey(
        "academics.AcademicYear",
        on_delete=models.PROTECT,
        related_name="enrollments",
    )
    semester = models.ForeignKey(
        "academics.Semester",
        on_delete=models.PROTECT,
        related_name="enrollments",
    )
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ENROLLED,
        db_index=True,
    )
    enrolled_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-enrolled_at"]
        constraints = [
            models.UniqueConstraint(
                fields=["student", "semester"],
                name="uniq_student_semester_enrollment",
            ),
        ]
        indexes = [
            models.Index(fields=["section", "status"], name="idx_enroll_sec_status"),
            models.Index(fields=["student", "status"], name="idx_enroll_stud_status"),
        ]

    def clean(self) -> None:
        if self.semester_id and self.academic_year_id and self.semester.academic_year_id != self.academic_year_id:
            raise ValidationError({"semester": "Semester must belong to the selected Academic Year."})
        if self.section_id and self.semester_id and self.section.semester_id != self.semester_id:
            raise ValidationError({"section": "Section semester must match the selected Semester."})

    def __str__(self) -> str:
        return f"{self.student.register_number} → {self.section.name} ({self.get_status_display()})"
