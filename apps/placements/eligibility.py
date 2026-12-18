"""Smart Placement Eligibility Engine — never treats missing academic data as passing."""
from decimal import Decimal

from django.utils import timezone

from apps.examinations.grading import compute_student_academic_performance
from apps.placements.models import PlacementDrive, StudentPlacementProfile
from apps.students.models import StudentProfile


def evaluate_student_eligibility(
    student: StudentProfile,
    drive: PlacementDrive,
    *,
    perf_cache: dict | None = None,
) -> dict:
    """Evaluate student against PlacementDrive rules returning ELIGIBLE / NOT_ELIGIBLE / INCOMPLETE_PROFILE.

    Missing placement profile fields or missing published academic records MUST yield INCOMPLETE_PROFILE.
    """
    profile = StudentPlacementProfile.objects.filter(student=student).first()
    if perf_cache is not None and str(student.pk) in perf_cache:
        perf = perf_cache[str(student.pk)]
    else:
        perf = compute_student_academic_performance(student, include_unpublished=False)
        if perf_cache is not None:
            perf_cache[str(student.pk)] = perf

    has_academic_data = len(perf["semester_summaries"]) > 0
    cgpa = perf["cgpa"] if has_academic_data else None
    arrears = perf["arrears_count"] if has_academic_data else None

    incomplete_reasons: list[str] = []
    if profile is None:
        incomplete_reasons.append("Placement profile has not been created.")
    else:
        if not profile.is_registered:
            incomplete_reasons.append("Student is not registered for campus placements.")
        if not profile.resume or not profile.resume.name:
            incomplete_reasons.append("Resume PDF has not been uploaded.")
        if not profile.skills_list:
            incomplete_reasons.append("Technical skills list is empty in placement profile.")

    if not has_academic_data:
        incomplete_reasons.append(
            "No published semester examination results found to verify CGPA and active arrears."
        )

    if incomplete_reasons:
        return {
            "status": "INCOMPLETE_PROFILE",
            "label": "Incomplete Profile",
            "is_eligible": False,
            "cgpa": cgpa,
            "arrears": arrears,
            "missing_skills": [],
            "reasons": incomplete_reasons,
        }

    # All required data present — check drive rules strictly
    fail_reasons: list[str] = []
    allowed_dept_ids = set(drive.eligible_departments.values_list("id", flat=True))
    if allowed_dept_ids and student.department_id not in allowed_dept_ids:
        dept_codes = ", ".join(drive.eligible_departments.values_list("code", flat=True))
        fail_reasons.append(f"Department {student.department.code} is outside allowed departments ({dept_codes}).")

    if cgpa < drive.minimum_cgpa:
        fail_reasons.append(f"Published CGPA ({cgpa}) is below minimum required {drive.minimum_cgpa}.")

    if arrears > drive.max_active_arrears:
        fail_reasons.append(f"Active arrears ({arrears}) exceed maximum allowed ({drive.max_active_arrears}).")

    req_skills = drive.required_skills_list
    stu_skills = profile.skills_lower_set
    missing_skills = [s for s in req_skills if s.lower() not in stu_skills]
    if missing_skills:
        fail_reasons.append(f"Missing required skills: {', '.join(missing_skills)}.")

    if not drive.is_active or timezone.now() > drive.application_deadline:
        fail_reasons.append("Application deadline for this drive has closed.")

    if fail_reasons:
        return {
            "status": "NOT_ELIGIBLE",
            "label": "Not Eligible",
            "is_eligible": False,
            "cgpa": cgpa,
            "arrears": arrears,
            "missing_skills": missing_skills,
            "reasons": fail_reasons,
        }

    return {
        "status": "ELIGIBLE",
        "label": "Eligible",
        "is_eligible": True,
        "cgpa": cgpa,
        "arrears": arrears,
        "missing_skills": [],
        "reasons": [
            f"Meets CGPA ({cgpa} >= {drive.minimum_cgpa}), arrears ({arrears} <= {drive.max_active_arrears}), department, and skill requirements."
        ],
    }
