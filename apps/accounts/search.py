"""Permission-filtered global search across Campus360 institutional entities."""
from django.db.models import Q
from django.urls import reverse

from apps.accounts.models import User
from apps.accounts.scoping import (
    scope_departments_queryset,
    scope_faculty_queryset,
    scope_sections_queryset,
    scope_students_queryset,
    scope_subjects_queryset,
)
from apps.notifications.services import scope_announcements_queryset


def execute_scoped_search(user: User, query: str, *, limit_per_group: int = 8) -> dict:
    """Search institutional records strictly within the caller's RBAC scope."""
    term = (query or "").strip()
    if len(term) < 2 or not user.is_authenticated:
        return {"query": term, "total": 0, "groups": [], "flat_results": []}

    groups: list[dict] = []
    flat_results: list[dict] = []

    def add_group(name: str, icon: str, items: list[dict]) -> None:
        if items:
            groups.append({"name": name, "icon": icon, "items": items})
            flat_results.extend(items)

    # 1. Students (strictly role-scoped)
    student_qs = scope_students_queryset(user).filter(
        Q(user__full_name__icontains=term)
        | Q(user__email__icontains=term)
        | Q(register_number__icontains=term)
        | Q(roll_number__icontains=term)
    )[:limit_per_group]
    add_group(
        "Students",
        "graduation-cap",
        [
            {
                "title": stu.user.full_name,
                "subtitle": f"{stu.register_number} • {stu.department.code} Sem {stu.current_semester_number}",
                "badge": stu.get_academic_status_display(),
                "category": "Student",
                "url": reverse("students:detail", args=[stu.pk]),
            }
            for stu in student_qs
        ],
    )

    # 2. Faculty (strictly role-scoped)
    faculty_qs = scope_faculty_queryset(user).filter(
        Q(user__full_name__icontains=term)
        | Q(employee_id__icontains=term)
        | Q(designation__icontains=term)
        | Q(specialization__icontains=term)
    )[:limit_per_group]
    add_group(
        "Faculty",
        "briefcase",
        [
            {
                "title": fac.user.full_name,
                "subtitle": f"{fac.employee_id} • {fac.department.code} • {fac.designation}",
                "badge": fac.department.code,
                "category": "Faculty",
                "url": reverse("faculty:detail", args=[fac.pk]),
            }
            for fac in faculty_qs
        ],
    )

    # 3. Departments (strictly role-scoped)
    dept_qs = scope_departments_queryset(user).filter(
        Q(code__icontains=term) | Q(name__icontains=term)
    )[:limit_per_group]
    add_group(
        "Departments",
        "building-2",
        [
            {
                "title": f"{dept.code} — {dept.name}",
                "subtitle": f"HOD: {dept.hod.full_name if dept.hod else 'Unassigned'}",
                "badge": dept.code,
                "category": "Department",
                "url": reverse("academics:department_detail", args=[dept.pk]),
            }
            for dept in dept_qs
        ],
    )

    # 4. Sections & Subjects (strictly role-scoped)
    section_qs = scope_sections_queryset(user).filter(
        Q(name__icontains=term) | Q(course__code__icontains=term) | Q(batch_label__icontains=term)
    )[:limit_per_group]
    add_group(
        "Sections",
        "layers",
        [
            {
                "title": f"{sec.name} ({sec.course.code})",
                "subtitle": f"{sec.semester.name} • Batch {sec.batch_label or 'Active'}",
                "badge": "Section",
                "category": "Section",
                "url": reverse("academics:section_detail", args=[sec.pk]),
            }
            for sec in section_qs
        ],
    )

    subject_qs = scope_subjects_queryset(user).filter(
        Q(code__icontains=term) | Q(name__icontains=term)
    )[:limit_per_group]
    add_group(
        "Subjects",
        "book-open",
        [
            {
                "title": f"{subj.code} — {subj.name}",
                "subtitle": f"{subj.course.code} • Sem {subj.semester_number} • {subj.credits} credits",
                "badge": subj.get_subject_type_display(),
                "category": "Subject",
                "url": reverse("academics:overview"),
            }
            for subj in subject_qs
        ],
    )

    # 5. Announcements (strictly role & department scoped)
    ann_qs = scope_announcements_queryset(user).filter(
        Q(title__icontains=term) | Q(content__icontains=term)
    )[:limit_per_group]
    add_group(
        "Announcements",
        "megaphone",
        [
            {
                "title": ann.title,
                "subtitle": f"{ann.get_category_display()} • {ann.department.code if ann.department else 'Institution-wide'}",
                "badge": ann.get_priority_display(),
                "category": "Announcement",
                "url": f"{reverse('notifications:index')}?q={term}",
            }
            for ann in ann_qs
        ],
    )

    # 6. Institutional Users (Admin-only)
    if user.is_institutional_admin:
        user_qs = User.objects.filter(
            Q(full_name__icontains=term) | Q(email__icontains=term)
        )[:limit_per_group]
        add_group(
            "Institutional Users",
            "users",
            [
                {
                    "title": usr.full_name,
                    "subtitle": usr.email,
                    "badge": usr.get_role_display(),
                    "category": "User",
                    "url": f"{reverse('accounts:user_list')}?q={usr.email}",
                }
                for usr in user_qs
            ],
        )

    return {
        "query": term,
        "total": len(flat_results),
        "groups": groups,
        "flat_results": flat_results[:12],
    }
