"""Live ORM-driven Placement Analytics with explicit metric definitions."""
from decimal import Decimal, ROUND_HALF_UP

from apps.academics.models import Department
from apps.placements.eligibility import evaluate_student_eligibility
from apps.placements.models import (
    Company,
    PlacementApplication,
    PlacementDrive,
    StudentPlacementProfile,
)
from apps.students.models import StudentProfile

METRIC_DEFINITIONS = {
    "total_companies": "Active recruiting companies registered in Campus360.",
    "registered_candidates": "Active non-archived students registered via StudentPlacementProfile.",
    "eligible_candidates": "Registered students evaluated ELIGIBLE for >= 1 active job drive by Smart Eligibility Engine.",
    "students_placed": "Distinct students holding at least one SELECTED application outcome.",
    "placement_percentage": "(Students Placed / Registered Candidates) × 100.",
    "average_salary_lpa": "Mean offered salary package (LPA) across all SELECTED placement offers.",
}


def build_placement_analytics() -> dict:
    """Compute exact Placement Analytics directly from PostgreSQL/ORM queries."""
    total_companies = Company.objects.filter(is_active=True).count()
    registered_students = list(
        StudentProfile.objects.filter(
            is_archived=False,
            academic_status=StudentProfile.AcademicStatus.ACTIVE,
            placement_profile__is_registered=True,
        )
        .select_related("department", "user", "placement_profile")
        .distinct()
    )
    registered_count = len(registered_students)

    active_drives = list(
        PlacementDrive.objects.filter(is_active=True)
        .prefetch_related("eligible_departments")
    )
    perf_cache: dict = {}
    eligible_student_ids: set = set()
    if active_drives:
        for stu in registered_students:
            for drv in active_drives:
                res = evaluate_student_eligibility(stu, drv, perf_cache=perf_cache)
                if res["is_eligible"]:
                    eligible_student_ids.add(stu.pk)
                    break

    selected_apps = list(
        PlacementApplication.objects.filter(status=PlacementApplication.Status.SELECTED)
        .select_related("student", "student__department", "drive")
    )
    placed_student_ids = {app.student_id for app in selected_apps}
    placed_count = len(placed_student_ids)

    placement_pct = (
        ((Decimal(placed_count) * Decimal("100")) / Decimal(registered_count)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        if registered_count > 0
        else Decimal("0.00")
    )

    packages = [
        (app.offered_package_lpa if app.offered_package_lpa is not None else app.drive.salary_package_lpa)
        for app in selected_apps
    ]
    avg_salary = (
        (sum(packages) / Decimal(len(packages))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if packages
        else Decimal("0.00")
    )

    # Department-wise breakdown
    departments = Department.objects.filter(is_archived=False, is_active=True).order_by("code")
    dept_stats = []
    for dept in departments:
        d_reg = [s for s in registered_students if s.department_id == dept.pk]
        d_placed_apps = [a for a in selected_apps if a.student.department_id == dept.pk]
        d_placed_ids = {a.student_id for a in d_placed_apps}
        d_pkgs = [
            (a.offered_package_lpa if a.offered_package_lpa is not None else a.drive.salary_package_lpa)
            for a in d_placed_apps
        ]
        d_rate = (
            ((Decimal(len(d_placed_ids)) * Decimal("100")) / Decimal(len(d_reg))).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP
            )
            if d_reg
            else Decimal("0.00")
        )
        d_avg = (
            (sum(d_pkgs) / Decimal(len(d_pkgs))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if d_pkgs
            else Decimal("0.00")
        )
        dept_stats.append(
            {
                "department": dept,
                "registered": len(d_reg),
                "placed": len(d_placed_ids),
                "placement_rate": d_rate,
                "avg_package_lpa": d_avg,
            }
        )

    return {
        "total_companies": total_companies,
        "registered_candidates": registered_count,
        "eligible_candidates": len(eligible_student_ids),
        "students_placed": placed_count,
        "placement_percentage": placement_pct,
        "average_salary_lpa": avg_salary,
        "department_stats": dept_stats,
        "definitions": METRIC_DEFINITIONS,
    }
