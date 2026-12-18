"""Configurable grading rules, mark-to-grade resolution, and credit-based GPA/CGPA engine."""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Q

from apps.academics.models import Department
from apps.examinations.models import (
    Examination,
    GradeScaleBand,
    GradingScheme,
    StudentMark,
)
from apps.students.models import StudentProfile

DEFAULT_BAND_SPECS = [
    ("O", Decimal("10.00"), Decimal("90.00"), Decimal("100.00"), True, 1),
    ("A+", Decimal("9.00"), Decimal("80.00"), Decimal("89.99"), True, 2),
    ("A", Decimal("8.00"), Decimal("70.00"), Decimal("79.99"), True, 3),
    ("B+", Decimal("7.00"), Decimal("60.00"), Decimal("69.99"), True, 4),
    ("B", Decimal("6.00"), Decimal("50.00"), Decimal("59.99"), True, 5),
    ("C", Decimal("5.00"), Decimal("40.00"), Decimal("49.99"), True, 6),
    ("F", Decimal("0.00"), Decimal("0.00"), Decimal("39.99"), False, 7),
]


def ensure_default_grading_scheme() -> GradingScheme:
    """Return or create the institution-wide default grading scheme and scale bands."""
    scheme, _ = GradingScheme.objects.get_or_create(
        department=None,
        defaults={
            "name": "Campus360 10-Point University Scale",
            "max_grade_point": Decimal("10.00"),
            "description": "Default credit-weighted 10-point grading system (O through F).",
            "is_active": True,
        },
    )
    if not scheme.bands.exists():
        GradeScaleBand.objects.bulk_create(
            [
                GradeScaleBand(
                    scheme=scheme,
                    letter_grade=letter,
                    grade_point=gp,
                    min_percentage=min_p,
                    max_percentage=max_p,
                    is_pass=is_pass,
                    display_order=order,
                )
                for letter, gp, min_p, max_p, is_pass, order in DEFAULT_BAND_SPECS
            ]
        )
    return scheme


def get_effective_grading_scheme(department: Department | None = None) -> GradingScheme:
    """Return active department-specific GradingScheme if configured, else institutional default."""
    if department is not None:
        dept_scheme = (
            GradingScheme.objects.prefetch_related("bands")
            .filter(department=department, is_active=True)
            .first()
        )
        if dept_scheme is not None and dept_scheme.bands.exists():
            return dept_scheme

    global_scheme = (
        GradingScheme.objects.prefetch_related("bands")
        .filter(department__isnull=True, is_active=True)
        .first()
    )
    if global_scheme is not None and global_scheme.bands.exists():
        return global_scheme
    return ensure_default_grading_scheme()


def evaluate_mark_against_scheme(
    *,
    marks_obtained: Decimal | None,
    is_absent: bool,
    max_marks: Decimal,
    passing_marks: Decimal,
    scheme: GradingScheme,
) -> dict:
    """Compute percentage, letter grade, grade point, and pass status from configurable bands."""
    bands = list(scheme.bands.all().order_by("display_order", "-min_percentage"))
    fail_band = next((b for b in reversed(bands) if not b.is_pass), None)
    fail_letter = fail_band.letter_grade if fail_band else "F"
    fail_gp = fail_band.grade_point if fail_band else Decimal("0.00")

    if is_absent or marks_obtained is None or max_marks <= 0:
        return {
            "percentage": Decimal("0.00"),
            "letter_grade": "AB" if is_absent else fail_letter,
            "grade_point": Decimal("0.00"),
            "is_pass": False,
        }

    pct = ((Decimal(marks_obtained) * Decimal("100")) / Decimal(max_marks)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    meets_exam_pass = Decimal(marks_obtained) >= Decimal(passing_marks)
    if not meets_exam_pass:
        return {
            "percentage": pct,
            "letter_grade": fail_letter,
            "grade_point": fail_gp,
            "is_pass": False,
        }

    matched = None
    for band in bands:
        if band.min_percentage <= pct <= band.max_percentage:
            matched = band
            break
    if matched is None:
        # Handle rounding boundary or passing_marks lower than lowest pass band
        pass_bands = [b for b in bands if b.is_pass]
        if pass_bands:
            matched = min(pass_bands, key=lambda b: b.min_percentage)
        elif bands:
            matched = bands[-1]

    if matched is None:
        return {
            "percentage": pct,
            "letter_grade": "P",
            "grade_point": Decimal("5.00"),
            "is_pass": True,
        }

    return {
        "percentage": pct,
        "letter_grade": matched.letter_grade,
        "grade_point": matched.grade_point if matched.is_pass else Decimal("0.00"),
        "is_pass": bool(matched.is_pass),
    }


def compute_credit_gpa(subject_items: list[dict]) -> dict:
    """Compute exact credit-weighted GPA from a list of {'credits', 'grade_point', 'is_pass'} dicts."""
    total_credits = Decimal("0.00")
    earned_credits = Decimal("0.00")
    weighted_points = Decimal("0.00")

    for row in subject_items:
        credits = Decimal(str(row.get("credits", 0) or 0))
        gp = Decimal(str(row.get("grade_point", 0) or 0))
        if credits <= 0:
            continue
        total_credits += credits
        weighted_points += credits * gp
        if row.get("is_pass", False):
            earned_credits += credits

    gpa = Decimal("0.00")
    if total_credits > 0:
        gpa = (weighted_points / total_credits).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return {
        "total_credits": total_credits,
        "earned_credits": earned_credits,
        "weighted_points": weighted_points.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        "gpa": gpa,
    }


def calculate_custom_cgpa(semester_entries: list[dict]) -> dict:
    """Compute cumulative CGPA from semester tuples of {'credits', 'sgpa'}."""
    total_credits = Decimal("0.00")
    total_points = Decimal("0.00")
    for entry in semester_entries:
        credits = Decimal(str(entry.get("credits", 0) or 0))
        sgpa = Decimal(str(entry.get("sgpa", 0) or 0))
        if credits <= 0:
            continue
        total_credits += credits
        total_points += credits * sgpa

    cgpa = Decimal("0.00")
    if total_credits > 0:
        cgpa = (total_points / total_credits).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    return {
        "total_credits": total_credits,
        "total_points": total_points.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        "cgpa": cgpa,
    }


def compute_student_academic_performance(student: StudentProfile, *, include_unpublished: bool = False) -> dict:
    """Aggregate student's exam marks, grade distribution, SGPA history, and CGPA.

    NEVER exposes Draft/Submitted/Approved exams when include_unpublished=False.
    """
    scheme = get_effective_grading_scheme(student.department)
    marks_qs = (
        StudentMark.objects.filter(student=student, examination__is_archived=False)
        .select_related(
            "examination",
            "examination__subject",
            "examination__semester",
            "examination__academic_year",
            "examination__section",
        )
        .order_by("examination__semester__number", "examination__exam_date", "examination__subject__code")
    )
    if not include_unpublished:
        marks_qs = marks_qs.filter(examination__result_status=Examination.ResultStatus.PUBLISHED)

    all_marks = list(marks_qs)
    internal_marks = [
        m for m in all_marks if m.examination.exam_type != Examination.ExamType.SEMESTER
    ]
    semester_marks = [
        m for m in all_marks if m.examination.exam_type == Examination.ExamType.SEMESTER
    ]

    # Group published semester exam results per semester for SGPA & cumulative CGPA
    sem_groups: dict[int, list[StudentMark]] = defaultdict(list)
    sem_meta: dict[int, object] = {}
    for m in semester_marks:
        sem_num = m.examination.semester.number
        sem_groups[sem_num].append(m)
        sem_meta[sem_num] = m.examination.semester

    semester_summaries: list[dict] = []
    cgpa_inputs: list[dict] = []
    for sem_num in sorted(sem_groups.keys()):
        rows = sem_groups[sem_num]
        gpa_data = compute_credit_gpa(
            [
                {
                    "credits": m.examination.subject.credits,
                    "grade_point": m.grade_point,
                    "is_pass": m.is_pass,
                }
                for m in rows
            ]
        )
        avg_pct = (
            (sum(m.percentage for m in rows) / Decimal(len(rows))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            if rows
            else Decimal("0.00")
        )
        passed_count = sum(1 for m in rows if m.is_pass)
        semester_summaries.append(
            {
                "semester_number": sem_num,
                "semester": sem_meta[sem_num],
                "marks": rows,
                "total_credits": gpa_data["total_credits"],
                "earned_credits": gpa_data["earned_credits"],
                "sgpa": gpa_data["gpa"],
                "average_percentage": avg_pct,
                "passed_count": passed_count,
                "subject_count": len(rows),
            }
        )
        cgpa_inputs.append({"credits": gpa_data["total_credits"], "sgpa": gpa_data["gpa"]})

    cgpa_data = calculate_custom_cgpa(cgpa_inputs)
    latest_sgpa = semester_summaries[-1]["sgpa"] if semester_summaries else Decimal("0.00")

    # Grade distribution across published results (prefer semester, fallback to all published)
    dist_source = semester_marks or all_marks
    grade_counts: dict[str, int] = defaultdict(int)
    for m in dist_source:
        key = m.letter_grade or ("AB" if m.is_absent else "F")
        grade_counts[key] += 1

    ordered_labels = [b.letter_grade for b in scheme.bands.all().order_by("display_order")]
    for lbl in grade_counts:
        if lbl not in ordered_labels:
            ordered_labels.append(lbl)
    grade_distribution = [
        {"grade": lbl, "count": grade_counts[lbl]}
        for lbl in ordered_labels
        if grade_counts.get(lbl, 0) > 0
    ]

    # Subject-wise aggregated marks (across published exams)
    subj_map: dict[str, dict] = {}
    for m in all_marks:
        subj = m.examination.subject
        entry = subj_map.setdefault(
            str(subj.pk),
            {
                "subject": subj,
                "exams": [],
                "total_pct": Decimal("0.00"),
            },
        )
        entry["exams"].append(m)
        entry["total_pct"] += m.percentage
    subject_summaries = []
    for item in subj_map.values():
        cnt = len(item["exams"])
        subject_summaries.append(
            {
                "subject": item["subject"],
                "exam_count": cnt,
                "latest_mark": item["exams"][-1],
                "average_percentage": (item["total_pct"] / Decimal(cnt)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
            }
        )
    subject_summaries.sort(key=lambda s: (s["subject"].semester_number, s["subject"].code))

    overall_avg_pct = (
        (sum(m.percentage for m in dist_source) / Decimal(len(dist_source))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if dist_source
        else Decimal("0.00")
    )
    overall_pass_count = sum(1 for m in dist_source if m.is_pass)
    arrears_count = sum(1 for m in semester_marks if not m.is_pass)

    return {
        "scheme": scheme,
        "all_marks": all_marks,
        "internal_marks": internal_marks,
        "semester_marks": semester_marks,
        "semester_summaries": semester_summaries,
        "subject_summaries": subject_summaries,
        "latest_sgpa": latest_sgpa,
        "cgpa": cgpa_data["cgpa"],
        "total_credits": cgpa_data["total_credits"],
        "grade_distribution": grade_distribution,
        "overall_average_percentage": overall_avg_pct,
        "overall_pass_count": overall_pass_count,
        "total_evaluated": len(dist_source),
        "arrears_count": arrears_count,
    }
