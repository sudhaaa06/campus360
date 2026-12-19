"""Domain services for Campus360 Academics catalogue, curriculum CSV import, semester progress, and subject tabs."""
from __future__ import annotations

import csv
import io
from decimal import Decimal, InvalidOperation
from typing import Any

from django.db import transaction
from django.db.models import Count, Q

from apps.academics.models import Course, Department, Section, Semester, Subject
from apps.accounts.models import AdminAuditLog, User
from apps.accounts.scoping import get_hod_department, scope_assignments_queryset, scope_sections_queryset
from apps.accounts.services import record_admin_audit
from apps.faculty.models import FacultySubjectAssignment
from apps.students.models import StudentEnrollment, StudentProfile

YEAR_ORDINAL_LABELS = {
    1: "First Year",
    2: "Second Year",
    3: "Third Year",
    4: "Fourth Year",
    5: "Fifth Year",
    6: "Sixth Year",
}

CATEGORY_ENGINEERING = "ENGINEERING"
CATEGORY_ARTS_SCIENCE = "ARTS_SCIENCE"
CATEGORY_POSTGRADUATE = "POSTGRADUATE"

COURSE_CATEGORY_LABELS = {
    CATEGORY_ENGINEERING: "Engineering & Technology",
    CATEGORY_ARTS_SCIENCE: "Arts & Science",
    CATEGORY_POSTGRADUATE: "Postgraduate Programmes",
}


def classify_course_category(course: Course) -> str:
    """Categorize a Course cleanly into Engineering & Technology, Arts & Science, or Postgraduate."""
    if course.degree_level in {Course.DegreeLevel.PG, Course.DegreeLevel.PHD}:
        return CATEGORY_POSTGRADUATE
    text = f"{course.code} {course.name} {course.department.name if course.department_id else ''}".lower()
    eng_tokens = ("b.tech", "btech", "b.e", "engineering", "technology", "robotics", "cyber", "biotech")
    if any(tok in text for tok in eng_tokens):
        return CATEGORY_ENGINEERING
    return CATEGORY_ARTS_SCIENCE


def pick_course_icon(course: Course) -> str:
    """Select a meaningful Lucide icon name matching the programme discipline."""
    text = f"{course.code} {course.name}".lower()
    if "artificial intelligence" in text or "machine learning" in text or "data science" in text:
        return "brain"
    if "cyber" in text:
        return "shield-check"
    if "robotics" in text or "automation" in text:
        return "bot"
    if "information technology" in text or "computer" in text or "bca" in text:
        return "laptop"
    if "electronics" in text or "electrical" in text or "ece" in text or "eee" in text:
        return "circuit-board"
    if "mechanical" in text:
        return "cog"
    if "civil" in text:
        return "landmark"
    if "biotech" in text or "chemistry" in text:
        return "flask-conical"
    if "agriculture" in text or "agricultural" in text:
        return "sprout"
    if "physics" in text or "math" in text:
        return "atom"
    if "com" in text or "bba" in text or "mba" in text:
        return "briefcase"
    if "english" in text or "ba " in text:
        return "book-open"
    return "graduation-cap"


def get_catalogue_courses_queryset(user: User, *, include_archived: bool = False):
    """Return institutional Courses for curriculum browsing (separate from private student records)."""
    qs = Course.objects.select_related("department").annotate(
        subject_count=Count(
            "subjects",
            filter=Q(subjects__is_archived=False, subjects__is_active=True),
            distinct=True,
        ),
    )
    if not (include_archived and getattr(user, "is_institutional_admin", False)):
        qs = qs.filter(is_archived=False, is_active=True, department__is_archived=False)
    return qs.order_by("degree_level", "name", "code")


def get_catalogue_subjects_queryset(
    *,
    course: Course | None = None,
    semester_number: int | None = None,
    include_archived: bool = False,
):
    """Return Subjects scoped strictly by Course and optional semester number."""
    qs = Subject.objects.select_related("department", "course")
    if not include_archived:
        qs = qs.filter(is_archived=False, is_active=True)
    if course is not None:
        qs = qs.filter(course=course)
    if semester_number is not None:
        qs = qs.filter(semester_number=semester_number)
    return qs.order_by("course__name", "semester_number", "code")


def get_enrolled_course_context(user: User) -> tuple[StudentProfile | None, StudentEnrollment | None, Course | None, int | None]:
    """Resolve an authenticated student's actual active enrollment, Course, and current semester number."""
    if not getattr(user, "is_authenticated", False) or user.role != User.Role.STUDENT:
        return None, None, None, None
    student_profile = (
        StudentProfile.objects.select_related("department", "course")
        .filter(user=user, is_archived=False)
        .first()
    )
    if student_profile is None:
        return None, None, None, None

    enrollment = (
        StudentEnrollment.objects.select_related("section", "section__course", "academic_year", "semester")
        .filter(student=student_profile, status=StudentEnrollment.Status.ENROLLED)
        .order_by("-semester__is_current", "-academic_year__is_current", "-enrolled_at")
        .first()
    )
    enrolled_course = enrollment.section.course if enrollment and enrollment.section_id else student_profile.course
    current_sem_num = (
        enrollment.semester.number
        if enrollment and enrollment.semester_id
        else student_profile.current_semester_number
    )
    return student_profile, enrollment, enrolled_course, current_sem_num


def build_course_semester_cards(
    course: Course,
    *,
    student_profile: StudentProfile | None = None,
    current_semester_number: int | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Build semester summary cards (1..course.total_semesters) grouped by year without altering enrollments."""
    total_sems = max(1, int(course.total_semesters or 8))
    subjects = list(get_catalogue_subjects_queryset(course=course))

    by_sem: dict[int, list[Subject]] = {n: [] for n in range(1, total_sems + 1)}
    for subj in subjects:
        if 1 <= subj.semester_number <= total_sems:
            by_sem[subj.semester_number].append(subj)

    is_enrolled_course = bool(student_profile and student_profile.course_id == course.pk)
    published_gpa_by_sem: dict[int, Decimal] = {}
    if is_enrolled_course and student_profile is not None:
        from apps.examinations.models import StudentMark

        marks = (
            StudentMark.objects.filter(
                student=student_profile,
                examination__result_status="PUBLISHED",
                examination__subject__course=course,
                grade_point__isnull=False,
            )
            .select_related("examination__subject")
        )
        weighted_pts: dict[int, Decimal] = {}
        credit_sums: dict[int, Decimal] = {}
        for mk in marks:
            sem_num = mk.examination.subject.semester_number
            cred = mk.examination.subject.credits or Decimal("1.0")
            weighted_pts[sem_num] = weighted_pts.get(sem_num, Decimal("0.0")) + (mk.grade_point * cred)
            credit_sums[sem_num] = credit_sums.get(sem_num, Decimal("0.0")) + cred
        for sem_num, tot_cred in credit_sums.items():
            if tot_cred > 0:
                published_gpa_by_sem[sem_num] = (weighted_pts[sem_num] / tot_cred).quantize(Decimal("0.01"))

    flat_cards: list[dict[str, Any]] = []
    for sem_num in range(1, total_sems + 1):
        sem_subjects = by_sem.get(sem_num, [])
        total_credits = sum((s.credits for s in sem_subjects), Decimal("0.0"))
        theory_count = sum(
            1
            for s in sem_subjects
            if s.subject_type in {Subject.SubjectType.CORE, Subject.SubjectType.THEORY, Subject.SubjectType.ELECTIVE}
        )
        lab_count = sum(1 for s in sem_subjects if s.subject_type == Subject.SubjectType.LAB)
        project_count = sum(
            1
            for s in sem_subjects
            if s.subject_type in {Subject.SubjectType.PROJECT, Subject.SubjectType.INTERNSHIP}
        )
        year_num = ((sem_num - 1) // 2) + 1
        year_label = YEAR_ORDINAL_LABELS.get(year_num, f"Year {year_num}")

        status_key = "available"
        status_label = "Curriculum"
        if is_enrolled_course and current_semester_number:
            if sem_num < current_semester_number:
                status_key = "completed"
                status_label = "Completed"
            elif sem_num == current_semester_number:
                status_key = "current"
                status_label = "Currently Studying"
            else:
                status_key = "upcoming"
                status_label = "Upcoming"

        flat_cards.append(
            {
                "semester_number": sem_num,
                "year_number": year_num,
                "year_label": year_label,
                "total_subjects": len(sem_subjects),
                "total_credits": total_credits,
                "theory_count": theory_count,
                "lab_count": lab_count,
                "project_count": project_count,
                "is_current": is_enrolled_course and current_semester_number == sem_num,
                "status_key": status_key,
                "status_label": status_label,
                "published_gpa": published_gpa_by_sem.get(sem_num),
            }
        )

    year_groups: list[dict[str, Any]] = []
    seen_years: dict[int, dict[str, Any]] = {}
    for card in flat_cards:
        yn = card["year_number"]
        if yn not in seen_years:
            grp = {"year_number": yn, "year_label": card["year_label"], "semesters": []}
            seen_years[yn] = grp
            year_groups.append(grp)
        seen_years[yn]["semesters"].append(card)

    return flat_cards, year_groups


def build_subject_detail_context(subject: Subject, user: User) -> dict[str, Any]:
    """Assemble role-safe tabbed details for a Subject without leaking private student data."""
    from apps.assignments.models import Assignment, AssignmentSubmission, StudyMaterial
    from apps.attendance.models import AttendanceRecord, AttendanceSession
    from apps.examinations.models import Examination, StudentMark

    units = subject.syllabus_units if isinstance(subject.syllabus_units, list) else []
    normalized_units = []
    for idx, item in enumerate(units[:5], start=1):
        if isinstance(item, dict):
            normalized_units.append(
                {
                    "unit": item.get("unit", idx),
                    "title": item.get("title", f"Unit {idx}"),
                    "topics": item.get("topics", ""),
                }
            )
        else:
            normalized_units.append({"unit": idx, "title": f"Unit {idx}", "topics": str(item)})

    student_profile, active_enrollment, _, _ = get_enrolled_course_context(user)
    is_student = user.role == User.Role.STUDENT

    # Faculty assignments for this subject (scoped for students to their section when enrolled)
    alloc_qs = FacultySubjectAssignment.objects.filter(subject=subject, is_active=True).select_related(
        "faculty", "faculty__user", "section", "semester"
    )
    if is_student:
        if active_enrollment:
            sec_allocs = alloc_qs.filter(section=active_enrollment.section)
            faculty_assignments = list(sec_allocs) if sec_allocs.exists() else list(alloc_qs.filter(section__course=subject.course)[:4])
        else:
            faculty_assignments = list(alloc_qs.filter(section__course=subject.course)[:4])
    elif user.role == User.Role.FACULTY:
        faculty_assignments = list(alloc_qs.filter(faculty__user=user))
    elif user.role == User.Role.HOD:
        hod_dept = get_hod_department(user)
        faculty_assignments = list(alloc_qs.filter(section__course__department=hod_dept)) if hod_dept else []
    else:
        faculty_assignments = list(alloc_qs)

    # Study materials
    mat_qs = StudyMaterial.objects.filter(subject=subject, is_archived=False).select_related("uploaded_by", "section", "semester")
    if is_student:
        mat_qs = mat_qs.filter(is_published=True)
        if active_enrollment:
            mat_qs = mat_qs.filter(Q(section__isnull=True) | Q(section=active_enrollment.section))
        else:
            mat_qs = mat_qs.none()
    elif user.role == User.Role.HOD:
        hod_dept = get_hod_department(user)
        mat_qs = mat_qs.filter(department=hod_dept) if hod_dept else mat_qs.none()
    elif user.role == User.Role.FACULTY:
        sec_ids = list(scope_sections_queryset(user).values_list("id", flat=True))
        mat_qs = mat_qs.filter(Q(uploaded_by=user) | Q(section_id__in=sec_ids))
    materials = list(mat_qs.order_by("-created_at")[:20])

    # Assignments
    assign_qs = Assignment.objects.filter(subject=subject, is_archived=False).select_related("section", "faculty__user", "semester")
    submissions_by_assign: dict[str, AssignmentSubmission] = {}
    if is_student:
        if active_enrollment and student_profile:
            assign_qs = assign_qs.filter(is_published=True, section=active_enrollment.section)
            for sub in AssignmentSubmission.objects.filter(student=student_profile, assignment__subject=subject):
                submissions_by_assign[str(sub.assignment_id)] = sub
        else:
            assign_qs = assign_qs.none()
    elif user.role == User.Role.FACULTY:
        assign_qs = assign_qs.filter(faculty__user=user)
    elif user.role == User.Role.HOD:
        hod_dept = get_hod_department(user)
        assign_qs = assign_qs.filter(department=hod_dept) if hod_dept else assign_qs.none()
    assignments = list(assign_qs.order_by("-due_at")[:20])
    assignment_rows = [
        {"assignment": a, "submission": submissions_by_assign.get(str(a.pk))}
        for a in assignments
    ]

    # Attendance (strictly student's own records; aggregate count for staff)
    attendance_summary: dict[str, Any] = {"can_view_personal": False, "total": 0, "present": 0, "percentage": None, "records": []}
    if is_student and student_profile:
        rec_qs = AttendanceRecord.objects.filter(student=student_profile, session__subject=subject).select_related("session").order_by("-session__date")
        records = list(rec_qs[:25])
        total_cnt = rec_qs.count()
        attended_cnt = rec_qs.filter(status__in=[AttendanceRecord.Status.PRESENT, AttendanceRecord.Status.ON_DUTY]).count()
        pct = round((attended_cnt / total_cnt) * 100, 2) if total_cnt else None
        attendance_summary = {
            "can_view_personal": True,
            "total": total_cnt,
            "present": attended_cnt,
            "percentage": pct,
            "records": records,
        }
    elif not is_student:
        sess_qs = AttendanceSession.objects.filter(subject=subject)
        if user.role == User.Role.FACULTY:
            sess_qs = sess_qs.filter(faculty__user=user)
        elif user.role == User.Role.HOD:
            hod_dept = get_hod_department(user)
            sess_qs = sess_qs.filter(department=hod_dept) if hod_dept else sess_qs.none()
        attendance_summary["session_count"] = sess_qs.count()

    # Examination Schedule & Internal Marks
    exam_qs = Examination.objects.filter(subject=subject, is_archived=False).select_related("section", "semester").order_by("exam_date", "start_time")
    if is_student:
        if active_enrollment:
            exam_qs = exam_qs.filter(Q(section=active_enrollment.section) | Q(section__isnull=True, course=subject.course))
        else:
            exam_qs = exam_qs.none()
    elif user.role == User.Role.HOD:
        hod_dept = get_hod_department(user)
        exam_qs = exam_qs.filter(department=hod_dept) if hod_dept else exam_qs.none()
    elif user.role == User.Role.FACULTY:
        exam_qs = exam_qs.filter(Q(faculty__user=user) | Q(section__in=scope_sections_queryset(user)))
    exams = list(exam_qs[:20])

    student_marks = []
    if is_student and student_profile:
        student_marks = list(
            StudentMark.objects.filter(
                student=student_profile,
                examination__subject=subject,
                examination__result_status="PUBLISHED",
            )
            .select_related("examination")
            .order_by("-examination__exam_date")
        )

    return {
        "syllabus_units": normalized_units,
        "faculty_assignments": faculty_assignments,
        "materials": materials,
        "assignment_rows": assignment_rows,
        "attendance_summary": attendance_summary,
        "exams": exams,
        "student_marks": student_marks,
        "is_student_enrolled_subject": bool(
            is_student and student_profile and (
                student_profile.course_id == subject.course_id
                or (active_enrollment and active_enrollment.section.course_id == subject.course_id)
            )
        ),
    }


CURRICULUM_CSV_COLUMNS = [
    "department_code",
    "department_name",
    "course_code",
    "course_name",
    "degree_level",
    "duration_years",
    "total_semesters",
    "subject_code",
    "subject_name",
    "semester_number",
    "credits",
    "subject_type",
    "syllabus_summary",
]


def parse_and_import_curriculum_csv(
    csv_text: str,
    *,
    actor: User,
    commit: bool = False,
    request=None,
) -> dict[str, Any]:
    """Validate and optionally import programme-wise & semester-wise curriculum CSV rows cleanly."""
    reader = csv.DictReader(io.StringIO(csv_text.strip()))
    if not reader.fieldnames:
        return {"errors": ["CSV file is empty or missing header row."], "preview_rows": [], "stats": {}}

    headers = {h.strip() for h in reader.fieldnames if h}
    required_cols = {"department_code", "course_code", "course_name", "subject_code", "subject_name", "semester_number"}
    missing_cols = sorted(required_cols - headers)
    if missing_cols:
        return {
            "errors": [f"Missing required CSV columns: {', '.join(missing_cols)}"],
            "preview_rows": [],
            "stats": {},
        }

    hod_dept = get_hod_department(actor) if actor.role == User.Role.HOD else None
    valid_subject_types = {val for val, _ in Subject.SubjectType.choices}
    valid_degree_levels = {val for val, _ in Course.DegreeLevel.choices}

    preview_rows: list[dict[str, Any]] = []
    errors: list[str] = []
    seen_subject_codes: set[str] = set()

    for line_no, raw in enumerate(reader, start=2):
        row = {k.strip(): (v or "").strip() for k, v in raw.items() if k}
        dept_code = row.get("department_code", "").upper()
        dept_name = row.get("department_name") or dept_code
        course_code = row.get("course_code", "").upper()
        course_name = row.get("course_name", "")
        degree_level = (row.get("degree_level") or Course.DegreeLevel.UG).upper()
        subject_code = row.get("subject_code", "").upper()
        subject_name = row.get("subject_name", "")
        subject_type = (row.get("subject_type") or Subject.SubjectType.CORE).upper()
        syllabus_summary = row.get("syllabus_summary", "")

        if not all([dept_code, course_code, course_name, subject_code, subject_name]):
            errors.append(f"Row {line_no}: department_code, course_code, course_name, subject_code, and subject_name are required.")
            continue
        if hod_dept and dept_code != hod_dept.code.upper():
            errors.append(f"Row {line_no}: HOD permission allows importing only for department {hod_dept.code}.")
            continue
        if degree_level not in valid_degree_levels:
            errors.append(f"Row {line_no}: invalid degree_level '{degree_level}'.")
            continue
        if subject_type not in valid_subject_types:
            errors.append(f"Row {line_no}: invalid subject_type '{subject_type}'.")
            continue

        try:
            duration_years = int(row.get("duration_years") or (2 if degree_level == "PG" else 4))
            total_semesters = int(row.get("total_semesters") or (duration_years * 2))
            semester_number = int(row.get("semester_number") or 1)
            credits = Decimal(row.get("credits") or "4.0")
        except (ValueError, InvalidOperation):
            errors.append(f"Row {line_no}: duration_years, total_semesters, semester_number, and credits must be numeric.")
            continue

        if semester_number < 1 or semester_number > total_semesters or total_semesters > 12:
            errors.append(f"Row {line_no}: semester_number ({semester_number}) must be between 1 and total_semesters ({total_semesters}).")
            continue
        if subject_code in seen_subject_codes:
            errors.append(f"Row {line_no}: duplicate subject_code '{subject_code}' inside CSV.")
            continue
        seen_subject_codes.add(subject_code)

        preview_rows.append(
            {
                "line_no": line_no,
                "department_code": dept_code,
                "department_name": dept_name,
                "course_code": course_code,
                "course_name": course_name,
                "degree_level": degree_level,
                "duration_years": duration_years,
                "total_semesters": total_semesters,
                "subject_code": subject_code,
                "subject_name": subject_name,
                "semester_number": semester_number,
                "credits": credits,
                "subject_type": subject_type,
                "syllabus_summary": syllabus_summary,
            }
        )

    stats = {"rows_parsed": len(preview_rows), "courses_touched": 0, "subjects_created": 0, "subjects_updated": 0}
    if commit and preview_rows and not errors:
        touched_courses: set[str] = set()
        with transaction.atomic():
            for item in preview_rows:
                dept, _ = Department.objects.get_or_create(
                    code=item["department_code"],
                    defaults={"name": item["department_name"], "short_name": item["department_code"]},
                )
                course, _ = Course.objects.get_or_create(
                    code=item["course_code"],
                    defaults={
                        "department": dept,
                        "name": item["course_name"],
                        "degree_level": item["degree_level"],
                        "duration_years": item["duration_years"],
                        "total_semesters": item["total_semesters"],
                    },
                )
                touched_courses.add(str(course.pk))
                subj, created = Subject.objects.get_or_create(
                    code=item["subject_code"],
                    defaults={
                        "department": course.department,
                        "course": course,
                        "name": item["subject_name"],
                        "semester_number": item["semester_number"],
                        "credits": item["credits"],
                        "subject_type": item["subject_type"],
                        "syllabus_summary": item["syllabus_summary"],
                    },
                )
                if created:
                    stats["subjects_created"] += 1
                else:
                    # Only update matching course subject metadata safely without cross-course overwrite
                    if subj.course_id == course.pk:
                        subj.name = item["subject_name"]
                        subj.semester_number = item["semester_number"]
                        subj.credits = item["credits"]
                        subj.subject_type = item["subject_type"]
                        if item["syllabus_summary"]:
                            subj.syllabus_summary = item["syllabus_summary"]
                        subj.save()
                        stats["subjects_updated"] += 1
            stats["courses_touched"] = len(touched_courses)
            record_admin_audit(
                request,
                actor=actor,
                action=AdminAuditLog.Action.CREATE,
                target_model="Subject",
                target_id="curriculum-csv-import",
                summary=f"Imported curriculum CSV: {stats['subjects_created']} created, {stats['subjects_updated']} updated across {stats['courses_touched']} courses",
            )

    return {"errors": errors, "preview_rows": preview_rows, "stats": stats}
