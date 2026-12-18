"""Live ORM-driven Smart Academic Analytics for Phase 5 across Student, Faculty, HOD, and Admin roles."""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Avg, Count

from apps.accounts.models import User
from apps.accounts.scoping import scope_students_queryset
from apps.assignments.models import AssignmentSubmission
from apps.assignments.services import scope_assignments_queryset_p5
from apps.attendance.calculator import (
    compute_student_attendance_summary,
    get_attendance_settings,
)
from apps.attendance.models import AttendanceRecord
from apps.examinations.grading import compute_student_academic_performance
from apps.examinations.models import Examination, StudentMark
from apps.examinations.services import scope_examinations_queryset


def build_smart_academic_analytics(user: User, *, student_id: str | None = None) -> dict:
    """Compute live Phase 5 Smart Analytics strictly from published exams, assignments, and attendance."""
    students_qs = scope_students_queryset(user)
    target_student = None
    if user.role in {User.Role.STUDENT, User.Role.PARENT}:
        if student_id:
            target_student = students_qs.filter(pk=student_id).first()
        if target_student is None:
            target_student = students_qs.first()

    # 1. Assignment completion percentage (single aggregated enrollment query)
    from django.db.models import Count
    from apps.attendance.models import AttendanceSettings
    from apps.attendance.services import _buckets_from_status_counts
    from apps.students.models import StudentEnrollment

    scoped_assignments = list(scope_assignments_queryset_p5(user).filter(is_published=True))
    if target_student is not None:
        sec_ids = set(
            StudentEnrollment.objects.filter(student=target_student, status="ENROLLED").values_list("section_id", flat=True)
        )
        total_expected = sum(1 for a in scoped_assignments if a.section_id in sec_ids)
        submitted_count = AssignmentSubmission.objects.filter(
            student=target_student,
            assignment__in=scoped_assignments,
        ).count()
    else:
        sec_ids = {a.section_id for a in scoped_assignments}
        enr_counts = (
            dict(
                StudentEnrollment.objects.filter(
                    section_id__in=sec_ids, status="ENROLLED", student__is_archived=False
                )
                .values_list("section_id")
                .annotate(cnt=Count("id"))
            )
            if sec_ids
            else {}
        )
        total_expected = sum(enr_counts.get(a.section_id, 0) for a in scoped_assignments)
        submitted_count = (
            AssignmentSubmission.objects.filter(assignment__in=scoped_assignments).count()
            if scoped_assignments
            else 0
        )

    assignment_completion_pct = (
        ((Decimal(submitted_count) * Decimal("100")) / Decimal(total_expected)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if total_expected > 0
        else Decimal("0.00")
    )

    # 2. Student-focused view (Student / Parent) vs Cohort-focused view (Faculty / HOD / Admin)
    if target_student is not None:
        perf = compute_student_academic_performance(target_student, include_unpublished=False)
        att_summary = compute_student_attendance_summary(target_student)

        # Previous semester comparison & improvement delta
        sem_comp = [
            {
                "label": f"Sem {s['semester_number']}",
                "sgpa": float(s["sgpa"]),
                "avg_pct": float(s["average_percentage"]),
                "credits": float(s["total_credits"]),
            }
            for s in perf["semester_summaries"]
        ]
        if len(sem_comp) >= 2:
            improvement_delta = round(sem_comp[-1]["avg_pct"] - sem_comp[-2]["avg_pct"], 2)
        elif len(perf["all_marks"]) >= 2:
            improvement_delta = float(
                (perf["all_marks"][-1].percentage - perf["all_marks"][0].percentage).quantize(Decimal("0.01"))
            )
        else:
            improvement_delta = 0.0

        # Class average comparison per subject (single query across latest examinations)
        latest_exam_ids = [s_item["latest_mark"].examination_id for s_item in perf["subject_summaries"]]
        exam_means = (
            {
                row["examination_id"]: row["avg_pct"]
                for row in StudentMark.objects.filter(
                    examination_id__in=latest_exam_ids,
                    examination__result_status=Examination.ResultStatus.PUBLISHED,
                )
                .values("examination_id")
                .annotate(avg_pct=Avg("percentage"))
            }
            if latest_exam_ids
            else {}
        )
        class_avg_rows = []
        for s_item in perf["subject_summaries"]:
            latest = s_item["latest_mark"]
            raw_mean = exam_means.get(latest.examination_id)
            class_mean = (
                Decimal(str(raw_mean)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                if raw_mean is not None
                else Decimal("0.00")
            )
            class_avg_rows.append(
                {
                    "subject_code": s_item["subject"].code,
                    "subject_name": s_item["subject"].name,
                    "student_pct": float(s_item["average_percentage"]),
                    "class_avg_pct": float(class_mean),
                }
            )

        # Attendance vs Marks paired by subject
        att_by_subj = {str(x["subject"].pk): float(x["percentage"]) for x in att_summary["subjects"]}
        att_vs_marks = []
        for s_item in perf["subject_summaries"]:
            sid = str(s_item["subject"].pk)
            att_vs_marks.append(
                {
                    "label": s_item["subject"].code,
                    "attendance_pct": att_by_subj.get(sid, float(att_summary["overall"]["percentage"])),
                    "marks_pct": float(s_item["average_percentage"]),
                }
            )

        return {
            "mode": "student",
            "student": target_student,
            "cgpa": float(perf["cgpa"]),
            "latest_sgpa": float(perf["latest_sgpa"]),
            "assignment_completion_pct": float(assignment_completion_pct),
            "submitted_assignments": submitted_count,
            "expected_assignments": total_expected,
            "improvement_delta": improvement_delta,
            "improvement_status": "Improving" if improvement_delta > 0 else ("Declining" if improvement_delta < 0 else "Steady"),
            "semester_comparison": sem_comp,
            "subject_trends": class_avg_rows,
            "attendance_vs_marks": att_vs_marks,
            "class_average_comparison": class_avg_rows,
        }

    # Cohort-level Smart Analytics (Faculty / HOD / Admin)
    published_exams = list(scope_examinations_queryset(user, published_only=True))
    pub_marks = list(
        StudentMark.objects.filter(examination__in=published_exams)
        .select_related("examination", "examination__subject", "examination__semester", "student", "student__user")
    )

    sem_buckets: dict[int, list[Decimal]] = defaultdict(list)
    subj_buckets: dict[str, dict] = {}
    stu_marks_map: dict[str, list[StudentMark]] = defaultdict(list)

    for m in pub_marks:
        sem_buckets[m.examination.semester.number].append(m.percentage)
        subj = m.examination.subject
        b = subj_buckets.setdefault(str(subj.pk), {"subject": subj, "pcts": [], "passes": 0})
        b["pcts"].append(m.percentage)
        if m.is_pass:
            b["passes"] += 1
        stu_marks_map[str(m.student_id)].append(m)

    sem_comp = []
    for sem_no in sorted(sem_buckets.keys()):
        vals = sem_buckets[sem_no]
        avg_v = (sum(vals) / Decimal(len(vals))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        sem_comp.append({"label": f"Sem {sem_no}", "avg_pct": float(avg_v), "sgpa": float((avg_v / Decimal("10")).quantize(Decimal("0.01")))})

    improvement_delta = round(sem_comp[-1]["avg_pct"] - sem_comp[-2]["avg_pct"], 2) if len(sem_comp) >= 2 else 0.0

    subject_trends = []
    for entry in sorted(subj_buckets.values(), key=lambda x: x["subject"].code):
        cnt = len(entry["pcts"])
        avg_v = (sum(entry["pcts"]) / Decimal(cnt)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        subject_trends.append(
            {
                "subject_code": entry["subject"].code,
                "subject_name": entry["subject"].name,
                "class_avg_pct": float(avg_v),
                "student_pct": float(avg_v),
                "pass_rate": float(((Decimal(entry["passes"]) * Decimal("100")) / Decimal(cnt)).quantize(Decimal("0.01"))),
            }
        )

    # Attendance vs Marks across up to 12 active scoped students (bulk aggregated)
    sample_students = list(students_qs.select_related("user", "department")[:12])
    sample_ids = [stu.pk for stu in sample_students if stu.pk in {int(k) if isinstance(k, int) else stu.pk for k in []} or str(stu.pk) in stu_marks_map]
    settings_map = {cfg.department_id: cfg for cfg in AttendanceSettings.objects.all()} if sample_ids else {}
    global_cfg = settings_map.get(None)
    sample_att_counts: dict = {}
    if sample_ids:
        for row in (
            AttendanceRecord.objects.filter(student_id__in=sample_ids)
            .values("student_id", "status")
            .annotate(cnt=Count("id"))
        ):
            sample_att_counts.setdefault(row["student_id"], {})[row["status"]] = row["cnt"]

    att_vs_marks = []
    for stu in sample_students:
        s_marks = stu_marks_map.get(str(stu.pk), [])
        if not s_marks:
            continue
        avg_m = (sum(m.percentage for m in s_marks) / Decimal(len(s_marks))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        cfg = settings_map.get(stu.department_id) or global_cfg or get_attendance_settings(stu.department)
        buckets = _buckets_from_status_counts(sample_att_counts.get(stu.pk, {}), cfg.on_duty_treatment)
        att_pct = (
            ((Decimal(buckets["attended"]) * Decimal("100")) / Decimal(buckets["total_counted"])).quantize(Decimal("0.01"))
            if buckets["total_counted"] > 0
            else Decimal("0.00")
        )
        att_vs_marks.append(
            {
                "label": stu.register_number,
                "attendance_pct": float(att_pct),
                "marks_pct": float(avg_m),
            }
        )

    return {
        "mode": "cohort",
        "student": None,
        "assignment_completion_pct": float(assignment_completion_pct),
        "submitted_assignments": submitted_count,
        "expected_assignments": total_expected,
        "improvement_delta": improvement_delta,
        "improvement_status": "Improving" if improvement_delta > 0 else ("Declining" if improvement_delta < 0 else "Steady"),
        "semester_comparison": sem_comp,
        "subject_trends": subject_trends,
        "attendance_vs_marks": att_vs_marks,
        "class_average_comparison": subject_trends,
    }
