"""Personalized Academic, Study Schedule, Assignment, and Placement Recommendations."""
from django.utils import timezone

from apps.academics.timetable_models import WEEKDAY_LABELS, TimetableConfiguration, TimetableEntry
from apps.assignments.models import Assignment, AssignmentSubmission
from apps.attendance.calculator import compute_student_attendance_summary
from apps.examinations.grading import compute_student_academic_performance
from apps.placements.eligibility import evaluate_student_eligibility
from apps.placements.models import PlacementDrive
from apps.students.models import StudentEnrollment, StudentProfile


def build_personalized_recommendations(student: StudentProfile) -> dict:
    """Compute grounded personalized recommendations for an authorized student."""
    att_summary = compute_student_attendance_summary(student)
    overall = att_summary["overall"]

    # 1. Attendance improvement suggestions
    attendance_tips: list[dict] = []
    if overall["total"] == 0:
        attendance_tips.append({
            "priority": "info",
            "title": "Attendance Tracking Ready",
            "detail": "No classes have been marked yet this term. Aim to maintain above the configured eligibility threshold from Day 1.",
        })
    elif not overall["is_eligible"]:
        attendance_tips.append({
            "priority": "high",
            "title": f"Recover Overall Attendance ({overall['percentage']}% -> {overall['threshold']}%)",
            "detail": f"Attend at least {overall['required_consecutive']} consecutive classes without absence to regain {overall['threshold']}% overall eligibility.",
        })
    else:
        attendance_tips.append({
            "priority": "good",
            "title": f"Overall Attendance Healthy ({overall['percentage']}%)",
            "detail": f"You meet the {overall['threshold']}% threshold with a buffer of {overall['max_missable']} class(es).",
        })

    low_att_subjects = [
        s for s in att_summary["subjects"] if s["total"] > 0 and not s["is_eligible"]
    ]
    for s in low_att_subjects[:3]:
        attendance_tips.append({
            "priority": "medium",
            "title": f"Prioritize {s['subject'].code} ({s['percentage']}%)",
            "detail": f"Attend {s['required_consecutive']} consecutive session(s) in {s['subject'].name} to reach {s['threshold']}% subject eligibility.",
        })

    # 2. Weak subject identification from published examination marks & low attendance
    perf = compute_student_academic_performance(student, include_unpublished=False)
    weak_subjects: list[dict] = []
    att_by_code = {s["subject"].code: float(s["percentage"]) for s in att_summary["subjects"] if s["total"] > 0}

    for subj_entry in perf["subject_summaries"]:
        subj = subj_entry["subject"]
        avg_pct = float(subj_entry["average_percentage"])
        subj_att = att_by_code.get(subj.code)
        reasons = []
        if avg_pct < 60.0:
            reasons.append(f"Published average is {avg_pct:.1f}%")
        if subj_entry["latest_mark"] and not subj_entry["latest_mark"].is_pass:
            reasons.append("Last published exam fell below passing marks")
        if subj_att is not None and subj_att < float(overall["threshold"]):
            reasons.append(f"Attendance is {subj_att:.1f}%")
        if reasons:
            weak_subjects.append({
                "subject_code": subj.code,
                "subject_name": subj.name,
                "average_pct": avg_pct,
                "reasons": "; ".join(reasons),
            })

    # Also catch enrolled subjects that only suffer low attendance if marks aren't published yet
    seen_weak_codes = {w["subject_code"] for w in weak_subjects}
    for s in low_att_subjects:
        if s["subject"].code not in seen_weak_codes:
            weak_subjects.append({
                "subject_code": s["subject"].code,
                "subject_name": s["subject"].name,
                "average_pct": None,
                "reasons": f"Subject attendance ({s['percentage']}%) is below {s['threshold']}%.",
            })

    # 3. Study schedule recommendations built from free timetable periods
    enrolled_sections = list(
        StudentEnrollment.objects.filter(
            student=student, status=StudentEnrollment.Status.ENROLLED
        ).select_related("section", "academic_year")
    )
    section_ids = [e.section_id for e in enrolled_sections]
    schedule_recommendations: list[dict] = []
    if section_ids:
        entries = list(
            TimetableEntry.objects.filter(section_id__in=section_ids)
            .select_related("configuration", "subject")
            .order_by("day_of_week", "period_number")
        )
        occupied = {(e.day_of_week, e.period_number) for e in entries}
        config = TimetableConfiguration.objects.filter(is_active=True).first()
        working_days = config.working_days if config else [0, 1, 2, 3, 4]
        periods_per_day = config.periods_per_day if config else 6
        breaks = set(config.break_periods) if config else {4}

        free_slots = []
        for d in working_days:
            for p in range(1, periods_per_day + 1):
                if p not in breaks and (d, p) not in occupied:
                    free_slots.append((WEEKDAY_LABELS.get(d, f"Day {d}"), p))

        focus_topics = [
            f"{w['subject_code']} ({w['subject_name']})" for w in weak_subjects
        ] or [f"{s['subject'].code} Revision" for s in att_summary["subjects"][:3]]

        if free_slots and focus_topics:
            for idx, slot in enumerate(free_slots[:4]):
                topic = focus_topics[idx % len(focus_topics)]
                schedule_recommendations.append({
                    "slot": f"{slot[0]} - Period {slot[1]} (Free Block)",
                    "activity": f"Focused practice & problem solving for {topic}",
                })
        elif focus_topics:
            for idx, topic in enumerate(focus_topics[:3]):
                day_label = WEEKDAY_LABELS.get(working_days[idx % len(working_days)], "Weekday")
                schedule_recommendations.append({
                    "slot": f"{day_label} Evening (1 hr self-study)",
                    "activity": f"Review lecture notes and solve practice questions for {topic}",
                })

    # 4. Assignment reminders
    now = timezone.now()
    assignments = list(
        Assignment.objects.filter(
            section_id__in=section_ids,
            is_published=True,
            is_archived=False,
        )
        .select_related("subject")
        .order_by("due_at")
    )
    subs_map = {
        s.assignment_id: s
        for s in AssignmentSubmission.objects.filter(student=student, assignment__in=assignments)
    }
    assignment_reminders: list[dict] = []
    for a in assignments:
        sub = subs_map.get(a.id)
        if sub is None or sub.status == AssignmentSubmission.Status.RESUBMIT_REQUESTED:
            is_overdue = a.due_at < now
            assignment_reminders.append({
                "title": a.title,
                "subject_code": a.subject.code,
                "due_at": a.due_at,
                "is_overdue": is_overdue,
                "status": "Resubmission Requested" if sub else ("Overdue" if is_overdue else "Pending"),
            })

    # 5. Placement preparation suggestions
    placement_tips: list[dict] = []
    active_drives = list(
        PlacementDrive.objects.filter(is_active=True, application_deadline__gte=now)
        .select_related("company")
        .prefetch_related("eligible_departments")
        .order_by("application_deadline")[:6]
    )
    perf_cache = {str(student.pk): perf}
    eligible_count = 0
    missing_skills_freq: dict[str, int] = {}
    profile_incomplete_reasons: list[str] = []

    for drive in active_drives:
        ev = evaluate_student_eligibility(student, drive, perf_cache=perf_cache)
        if ev["status"] == "ELIGIBLE":
            eligible_count += 1
        elif ev["status"] == "INCOMPLETE_PROFILE" and not profile_incomplete_reasons:
            profile_incomplete_reasons = ev["reasons"]
        for sk in ev.get("missing_skills", []):
            missing_skills_freq[sk] = missing_skills_freq.get(sk, 0) + 1

    if profile_incomplete_reasons:
        placement_tips.append({
            "priority": "high",
            "title": "Complete Placement Profile",
            "detail": "; ".join(profile_incomplete_reasons[:2]),
        })
    if missing_skills_freq:
        top_skills = sorted(missing_skills_freq.items(), key=lambda x: -x[1])[:4]
        placement_tips.append({
            "priority": "medium",
            "title": "High-Demand Skills Gap",
            "detail": "Prioritize learning/adding: " + ", ".join(f"{k} (required by {v} drive(s))" for k, v in top_skills),
        })
    if eligible_count > 0:
        placement_tips.append({
            "priority": "good",
            "title": f"{eligible_count} Active Drive(s) Matched",
            "detail": "Review technical & aptitude round prep and apply before drive deadlines.",
        })
    if not placement_tips:
        placement_tips.append({
            "priority": "info",
            "title": "Placement Readiness",
            "detail": "Keep your resume updated, maintain a strong CGPA, and practice DSA & system fundamentals.",
        })

    return {
        "attendance_tips": attendance_tips,
        "weak_subjects": weak_subjects,
        "schedule_recommendations": schedule_recommendations,
        "assignment_reminders": assignment_reminders,
        "placement_tips": placement_tips,
    }
