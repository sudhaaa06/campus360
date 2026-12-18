"""Exact Decimal Smart Attendance Calculator and student summary aggregations."""
from collections import defaultdict
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP

from apps.attendance.models import AttendanceRecord, AttendanceSettings


def get_attendance_settings(department=None) -> AttendanceSettings:
    """Return department-specific AttendanceSettings, global default, or unsaved 75% fallback."""
    if department is not None:
        dept_cfg = AttendanceSettings.objects.filter(department=department).first()
        if dept_cfg is not None:
            return dept_cfg
    global_cfg = AttendanceSettings.objects.filter(department__isnull=True).first()
    if global_cfg is not None:
        return global_cfg
    return AttendanceSettings(
        minimum_percentage=Decimal("75.00"),
        warning_buffer_percentage=Decimal("5.00"),
        consecutive_absence_threshold=3,
        on_duty_treatment=AttendanceSettings.OnDutyTreatment.COUNT_AS_ATTENDED,
    )


def calculate_attendance_metrics(
    *,
    attended: int,
    total: int,
    threshold: Decimal | float | int = Decimal("75.00"),
    warning_buffer: Decimal | float | int = Decimal("5.00"),
) -> dict:
    """Compute exact attendance percentage, eligibility, recovery classes, and missable buffer."""
    attended_i = max(0, int(attended))
    total_i = max(0, int(total))
    if attended_i > total_i:
        attended_i = total_i

    thresh = Decimal(str(threshold))
    buf = Decimal(str(warning_buffer))
    if thresh <= 0:
        thresh = Decimal("75.00")
    if thresh > 100:
        thresh = Decimal("100.00")

    if total_i == 0:
        return {
            "attended": 0,
            "total": 0,
            "has_classes": False,
            "percentage": Decimal("0.00"),
            "percentage_float": 0.0,
            "threshold": thresh,
            "is_eligible": True,
            "status": "NO_CLASSES",
            "status_label": "No Classes Held",
            "required_consecutive": 0,
            "max_missable": 0,
        }

    pct = ((Decimal(attended_i) * Decimal("100")) / Decimal(total_i)).quantize(
        Decimal("0.01"), rounding=ROUND_HALF_UP
    )
    lhs = Decimal(attended_i) * Decimal("100")
    rhs = thresh * Decimal(total_i)
    is_eligible = lhs >= rhs

    if is_eligible:
        required_consecutive = 0
        max_missable = int(((lhs - rhs) / thresh).to_integral_value(rounding=ROUND_FLOOR))
        if pct < (thresh + buf):
            status = "APPROACHING"
            status_label = "Approaching Shortage"
        else:
            status = "ELIGIBLE"
            status_label = "Eligible"
    else:
        max_missable = 0
        if thresh >= Decimal("100"):
            required_consecutive = None
        else:
            numerator = rhs - lhs
            denominator = Decimal("100") - thresh
            required_consecutive = int((numerator / denominator).to_integral_value(rounding=ROUND_CEILING))
        status = "SHORTAGE"
        status_label = "Below Minimum"

    return {
        "attended": attended_i,
        "total": total_i,
        "has_classes": True,
        "percentage": pct,
        "percentage_float": float(pct),
        "threshold": thresh,
        "is_eligible": is_eligible,
        "status": status,
        "status_label": status_label,
        "required_consecutive": required_consecutive,
        "max_missable": max_missable,
    }


def count_attendance_buckets(records, on_duty_treatment: str) -> dict:
    """Aggregate present, absent, on_duty, attended, and total_counted for a record iterable."""
    present = 0
    absent = 0
    on_duty = 0

    for rec in records:
        if rec.status == AttendanceRecord.Status.PRESENT:
            present += 1
        elif rec.status == AttendanceRecord.Status.ABSENT:
            absent += 1
        elif rec.status == AttendanceRecord.Status.ON_DUTY:
            on_duty += 1

    if on_duty_treatment == AttendanceSettings.OnDutyTreatment.COUNT_AS_ATTENDED:
        attended = present + on_duty
        total_counted = present + absent + on_duty
    elif on_duty_treatment == AttendanceSettings.OnDutyTreatment.EXCLUDE_FROM_TOTAL:
        attended = present
        total_counted = present + absent
    else:  # COUNT_AS_ABSENT
        attended = present
        total_counted = present + absent + on_duty

    return {
        "present": present,
        "absent": absent,
        "on_duty": on_duty,
        "attended": attended,
        "total_counted": total_counted,
    }


def compute_consecutive_absences(records_desc) -> tuple[int, str]:
    """Return (trailing_consecutive_absences, latest_absent_session_id)."""
    streak = 0
    latest_session_id = ""
    for rec in records_desc:
        if rec.status == AttendanceRecord.Status.ABSENT:
            if streak == 0:
                latest_session_id = str(rec.session_id)
            streak += 1
        else:
            break
    return streak, latest_session_id


def compute_student_attendance_summary(student, *, settings_obj: AttendanceSettings | None = None) -> dict:
    """Compute overall, subject-wise, monthly, and trend attendance analytics for a StudentProfile."""
    cfg = settings_obj or get_attendance_settings(student.department)
    records = list(
        AttendanceRecord.objects.filter(student=student)
        .select_related("session", "session__subject", "session__faculty__user")
        .order_by("session__date", "session__period_number")
    )

    overall_buckets = count_attendance_buckets(records, cfg.on_duty_treatment)
    overall = calculate_attendance_metrics(
        attended=overall_buckets["attended"],
        total=overall_buckets["total_counted"],
        threshold=cfg.minimum_percentage,
        warning_buffer=cfg.warning_buffer_percentage,
    )
    overall.update(overall_buckets)

    by_subject = defaultdict(list)
    by_month = defaultdict(list)
    trend_labels = []
    trend_values = []
    running_att = 0
    running_tot = 0

    for rec in records:
        by_subject[rec.session.subject].append(rec)
        month_key = rec.session.date.strftime("%Y-%m")
        by_month[month_key].append(rec)

        step_bucket = count_attendance_buckets([rec], cfg.on_duty_treatment)
        running_att += step_bucket["attended"]
        running_tot += step_bucket["total_counted"]
        if running_tot > 0:
            pct_step = float(
                ((Decimal(running_att) * Decimal("100")) / Decimal(running_tot)).quantize(
                    Decimal("0.01"), rounding=ROUND_HALF_UP
                )
            )
            trend_labels.append(f"{rec.session.date:%b %d} P{rec.session.period_number}")
            trend_values.append(pct_step)

    subjects_summary = []
    for subj, recs in sorted(by_subject.items(), key=lambda pair: pair[0].code):
        b = count_attendance_buckets(recs, cfg.on_duty_treatment)
        m = calculate_attendance_metrics(
            attended=b["attended"],
            total=b["total_counted"],
            threshold=cfg.minimum_percentage,
            warning_buffer=cfg.warning_buffer_percentage,
        )
        m.update(b)
        m["subject"] = subj
        subjects_summary.append(m)

    monthly_summary = []
    for month_key in sorted(by_month.keys()):
        recs = by_month[month_key]
        b = count_attendance_buckets(recs, cfg.on_duty_treatment)
        m = calculate_attendance_metrics(
            attended=b["attended"],
            total=b["total_counted"],
            threshold=cfg.minimum_percentage,
            warning_buffer=cfg.warning_buffer_percentage,
        )
        m.update(b)
        m["month_key"] = month_key
        m["month_label"] = recs[0].session.date.strftime("%b %Y")
        monthly_summary.append(m)

    consec_absences, _ = compute_consecutive_absences(reversed(records))

    return {
        "settings": cfg,
        "overall": overall,
        "subjects": subjects_summary,
        "monthly": monthly_summary,
        "trend": {"labels": trend_labels[-25:], "values": trend_values[-25:]},
        "consecutive_absences": consec_absences,
        "records": list(reversed(records)),
    }
