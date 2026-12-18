"""Centralized Role-Based Access Control (RBAC) queryset scoping for Campus360."""
from django.db.models import Q, QuerySet

from apps.academics.models import Course, Department, Section, Subject
from apps.accounts.models import LoginActivity, User
from apps.faculty.models import FacultyProfile, FacultySubjectAssignment
from apps.students.models import StudentEnrollment, StudentProfile


def get_hod_department(user: User) -> Department | None:
    """Return the department headed by an HOD user, if assigned."""
    if not user.is_authenticated or user.role != User.Role.HOD:
        return None
    return Department.objects.filter(hod=user, is_active=True).first()


def get_faculty_profile(user: User) -> FacultyProfile | None:
    """Return the FacultyProfile for a Faculty or HOD user, if present."""
    if not user.is_authenticated:
        return None
    return FacultyProfile.objects.select_related("department", "user").filter(user=user).first()


def get_faculty_assigned_section_ids(user: User) -> list:
    """Return Section IDs assigned to a faculty user via teaching or class advising."""
    if not user.is_authenticated:
        return []
    teaching_ids = FacultySubjectAssignment.objects.filter(
        faculty__user=user,
        is_active=True,
    ).values_list("section_id", flat=True)
    advised_ids = Section.objects.filter(
        class_advisor__user=user,
        is_active=True,
    ).values_list("id", flat=True)
    return list(set(teaching_ids) | set(advised_ids))


def scope_departments_queryset(user: User, *, include_archived: bool = False) -> QuerySet[Department]:
    """Scope Departments visible to the given user."""
    base = Department.objects.select_related("hod")
    if not include_archived:
        base = base.filter(is_archived=False)
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin or user.role == User.Role.PLACEMENT_OFFICER:
        return base
    if user.role == User.Role.HOD:
        return base.filter(hod=user)
    if user.role == User.Role.FACULTY:
        return base.filter(
            Q(faculty_members__user=user)
            | Q(courses__sections__faculty_assignments__faculty__user=user)
        ).distinct()
    if user.role == User.Role.STUDENT:
        return base.filter(students__user=user).distinct()
    if user.role == User.Role.PARENT:
        return base.filter(students__parents__user=user).distinct()
    return base.none()


def scope_courses_queryset(user: User, *, include_archived: bool = False) -> QuerySet[Course]:
    """Scope Courses visible to the given user."""
    base = Course.objects.select_related("department")
    if not include_archived:
        base = base.filter(is_archived=False)
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin or user.role == User.Role.PLACEMENT_OFFICER:
        return base
    if user.role == User.Role.HOD:
        return base.filter(department__hod=user)
    if user.role == User.Role.FACULTY:
        return base.filter(
            Q(department__faculty_members__user=user)
            | Q(sections__faculty_assignments__faculty__user=user)
        ).distinct()
    if user.role == User.Role.STUDENT:
        return base.filter(students__user=user).distinct()
    if user.role == User.Role.PARENT:
        return base.filter(students__parents__user=user).distinct()
    return base.none()


def scope_subjects_queryset(user: User, *, include_archived: bool = False) -> QuerySet[Subject]:
    """Scope Subjects visible to the given user."""
    base = Subject.objects.select_related("department", "course")
    if not include_archived:
        base = base.filter(is_archived=False)
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.HOD:
        return base.filter(department__hod=user)
    if user.role == User.Role.FACULTY:
        return base.filter(faculty_assignments__faculty__user=user, faculty_assignments__is_active=True).distinct()
    if user.role == User.Role.STUDENT:
        return base.filter(
            faculty_assignments__section__enrollments__student__user=user,
            faculty_assignments__section__enrollments__status=StudentEnrollment.Status.ENROLLED,
        ).distinct()
    if user.role == User.Role.PARENT:
        return base.filter(
            faculty_assignments__section__enrollments__student__parents__user=user,
            faculty_assignments__section__enrollments__status=StudentEnrollment.Status.ENROLLED,
        ).distinct()
    return base.none()


def scope_sections_queryset(user: User, *, include_archived: bool = False) -> QuerySet[Section]:
    """Scope Sections visible to the given user."""
    base = Section.objects.select_related("course", "course__department", "academic_year", "semester", "class_advisor__user")
    if not include_archived:
        base = base.filter(is_archived=False)
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.HOD:
        return base.filter(course__department__hod=user)
    if user.role == User.Role.FACULTY:
        section_ids = get_faculty_assigned_section_ids(user)
        return base.filter(id__in=section_ids)
    if user.role == User.Role.STUDENT:
        return base.filter(enrollments__student__user=user).distinct()
    if user.role == User.Role.PARENT:
        return base.filter(enrollments__student__parents__user=user).distinct()
    return base.none()


def scope_students_queryset(user: User, *, include_archived: bool = False) -> QuerySet[StudentProfile]:
    """Strictly scope StudentProfile records based on user role."""
    base = StudentProfile.objects.select_related("user", "department", "course")
    if not include_archived:
        base = base.filter(is_archived=False)
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.PLACEMENT_OFFICER:
        return base.filter(academic_status=StudentProfile.AcademicStatus.ACTIVE)
    if user.role == User.Role.HOD:
        return base.filter(department__hod=user)
    if user.role == User.Role.FACULTY:
        section_ids = get_faculty_assigned_section_ids(user)
        return base.filter(
            enrollments__section_id__in=section_ids,
            enrollments__status=StudentEnrollment.Status.ENROLLED,
        ).distinct()
    if user.role == User.Role.STUDENT:
        return base.filter(user=user)
    if user.role == User.Role.PARENT:
        return base.filter(parents__user=user).distinct()
    return base.none()


def scope_enrollments_queryset(user: User) -> QuerySet[StudentEnrollment]:
    """Scope StudentEnrollment records strictly by role."""
    base = StudentEnrollment.objects.select_related(
        "student",
        "student__user",
        "student__department",
        "section",
        "section__course",
        "academic_year",
        "semester",
    )
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.HOD:
        return base.filter(student__department__hod=user)
    if user.role == User.Role.FACULTY:
        section_ids = get_faculty_assigned_section_ids(user)
        return base.filter(section_id__in=section_ids, status=StudentEnrollment.Status.ENROLLED)
    if user.role == User.Role.STUDENT:
        return base.filter(student__user=user)
    if user.role == User.Role.PARENT:
        return base.filter(student__parents__user=user).distinct()
    return base.none()


def scope_faculty_queryset(user: User, *, include_archived: bool = False) -> QuerySet[FacultyProfile]:
    """Scope FacultyProfile records strictly by role."""
    base = FacultyProfile.objects.select_related("user", "department")
    if not include_archived:
        base = base.filter(is_archived=False)
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.HOD:
        return base.filter(department__hod=user)
    if user.role == User.Role.FACULTY:
        return base.filter(user=user)
    if user.role == User.Role.STUDENT:
        return base.filter(
            subject_assignments__section__enrollments__student__user=user,
            subject_assignments__is_active=True,
        ).distinct()
    if user.role == User.Role.PARENT:
        return base.filter(
            subject_assignments__section__enrollments__student__parents__user=user,
            subject_assignments__is_active=True,
        ).distinct()
    return base.none()


def scope_assignments_queryset(user: User) -> QuerySet[FacultySubjectAssignment]:
    """Scope FacultySubjectAssignment records strictly by role."""
    base = FacultySubjectAssignment.objects.select_related(
        "faculty",
        "faculty__user",
        "subject",
        "section",
        "section__course",
        "academic_year",
        "semester",
    )
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.HOD:
        return base.filter(section__course__department__hod=user)
    if user.role == User.Role.FACULTY:
        return base.filter(faculty__user=user)
    if user.role == User.Role.STUDENT:
        return base.filter(
            section__enrollments__student__user=user,
            section__enrollments__status=StudentEnrollment.Status.ENROLLED,
            is_active=True,
        ).distinct()
    if user.role == User.Role.PARENT:
        return base.filter(
            section__enrollments__student__parents__user=user,
            section__enrollments__status=StudentEnrollment.Status.ENROLLED,
            is_active=True,
        ).distinct()
    return base.none()


def scope_login_activity_queryset(user: User) -> QuerySet[LoginActivity]:
    """Institutional admins inspect all login events; other roles inspect only their own."""
    base = LoginActivity.objects.select_related("user")
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    return base.filter(user=user)


def can_manage_user(actor: User, target: User) -> bool:
    """Return True if actor is permitted to modify/toggle target user's account."""
    if not actor.is_authenticated or not actor.is_institutional_admin:
        return False
    if actor.pk == target.pk:
        return False
    if target.is_superuser or target.role == User.Role.SUPER_ADMIN:
        return actor.is_superuser or actor.role == User.Role.SUPER_ADMIN
    return True
