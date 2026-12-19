"""Timetable RBAC scoping, manual conflict-checked editing, grid rendering, and PDF export."""
from zoneinfo import ZoneInfo

from django.core.exceptions import ValidationError
from django.db.models import Q, QuerySet
from django.utils import timezone
from fpdf import FPDF

from apps.accounts.models import AdminAuditLog, User
from apps.accounts.services import record_admin_audit
from apps.academics.models import Section, Semester
from apps.academics.timetable_models import (
    WEEKDAY_LABELS,
    CampusRoom,
    FacultyUnavailability,
    SubjectWeeklyRequirement,
    TimetableConfiguration,
    TimetableEntry,
)
from apps.students.models import StudentEnrollment


def _safe_pdf(value) -> str:
    return ("" if value is None else str(value)).encode("latin-1", "replace").decode("latin-1")


def scope_timetable_entries_queryset(user: User) -> QuerySet[TimetableEntry]:
    """Scope TimetableEntry rows according to institutional role."""
    base = TimetableEntry.objects.select_related(
        "configuration",
        "semester",
        "section",
        "section__course",
        "section__course__department",
        "subject",
        "faculty",
        "faculty__user",
        "room",
    )
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.HOD:
        return base.filter(section__course__department__hod=user)
    if user.role == User.Role.FACULTY:
        return base.filter(
            Q(faculty__user=user)
            | Q(section__faculty_assignments__faculty__user=user, section__faculty_assignments__is_active=True)
            | Q(section__class_advisor__user=user)
        ).distinct()
    if user.role == User.Role.STUDENT:
        return base.filter(
            section__enrollments__student__user=user,
            section__enrollments__status=StudentEnrollment.Status.ENROLLED,
        ).distinct()
    if user.role == User.Role.PARENT:
        return base.filter(
            section__enrollments__student__parents__user=user,
            section__enrollments__status=StudentEnrollment.Status.ENROLLED,
        ).distinct()
    return base.none()


def get_active_timetable_config(
    semester: Semester | None = None,
    department=None,
    *,
    published_only: bool = False,
) -> TimetableConfiguration | None:
    qs = TimetableConfiguration.objects.filter(is_active=True).select_related("semester", "department")
    if published_only:
        qs = qs.filter(is_published=True)
    if semester is not None:
        qs = qs.filter(semester=semester)
    if department is not None:
        dept_cfg = qs.filter(department=department).first()
        if dept_cfg:
            return dept_cfg
    return qs.filter(department__isnull=True).first() or qs.first()


def validate_and_save_manual_entry(
    *,
    configuration: TimetableConfiguration,
    section: Section,
    subject,
    faculty,
    room: CampusRoom,
    day_of_week: int,
    period_number: int,
    existing_entry: TimetableEntry | None = None,
    actor: User | None = None,
    request=None,
) -> TimetableEntry:
    """Validate all hard constraints before persisting a manual timetable edit."""
    if day_of_week not in configuration.normalized_working_days():
        raise ValidationError(f"{WEEKDAY_LABELS.get(day_of_week)} is not configured as a working day.")
    if period_number < 1 or period_number > configuration.periods_per_day:
        raise ValidationError(f"Period {period_number} is outside configured range (1–{configuration.periods_per_day}).")
    if period_number in configuration.normalized_break_periods():
        raise ValidationError(f"Period {period_number} is reserved as a break period and cannot hold classes.")

    # Check Lab requirement
    req = SubjectWeeklyRequirement.objects.filter(
        section=section, subject=subject, semester=configuration.semester
    ).first()
    requires_lab = subject.subject_type == subject.SubjectType.LAB or (req is not None and req.requires_lab)
    if requires_lab and room.room_type != CampusRoom.RoomType.LAB:
        raise ValidationError(f"{subject.code} is a Laboratory subject and cannot be scheduled in {room.get_room_type_display()} '{room.code}'.")
    if not requires_lab and room.room_type == CampusRoom.RoomType.LAB:
        raise ValidationError(f"{subject.code} is a theory subject and should be allocated to a Classroom/Seminar Hall.")

    # Check Faculty Unavailability
    if FacultyUnavailability.objects.filter(
        faculty=faculty, day_of_week=day_of_week, period_number=period_number
    ).exists():
        raise ValidationError(
            f"{faculty.user.full_name} is marked unavailable on {WEEKDAY_LABELS.get(day_of_week)} Period {period_number}."
        )

    exclude_pk = existing_entry.pk if existing_entry else None
    sem = configuration.semester

    if TimetableEntry.objects.filter(
        semester=sem, section=section, day_of_week=day_of_week, period_number=period_number
    ).exclude(pk=exclude_pk).exists():
        raise ValidationError(
            f"Overlapping class blocked: {section.name} already has a class on {WEEKDAY_LABELS.get(day_of_week)} Period {period_number}."
        )
    if TimetableEntry.objects.filter(
        semester=sem, faculty=faculty, day_of_week=day_of_week, period_number=period_number
    ).exclude(pk=exclude_pk).exists():
        raise ValidationError(
            f"Faculty double-booking blocked: {faculty.user.full_name} is already teaching during {WEEKDAY_LABELS.get(day_of_week)} Period {period_number}."
        )
    if TimetableEntry.objects.filter(
        semester=sem, room=room, day_of_week=day_of_week, period_number=period_number
    ).exclude(pk=exclude_pk).exists():
        raise ValidationError(
            f"Room double-booking blocked: {room.code} is already booked on {WEEKDAY_LABELS.get(day_of_week)} Period {period_number}."
        )

    if existing_entry is None:
        entry = TimetableEntry.objects.create(
            configuration=configuration,
            academic_year=sem.academic_year,
            semester=sem,
            section=section,
            subject=subject,
            faculty=faculty,
            room=room,
            day_of_week=day_of_week,
            period_number=period_number,
            is_manual_override=True,
            created_by=actor,
        )
    else:
        existing_entry.subject = subject
        existing_entry.faculty = faculty
        existing_entry.room = room
        existing_entry.day_of_week = day_of_week
        existing_entry.period_number = period_number
        existing_entry.is_manual_override = True
        existing_entry.save()
        entry = existing_entry

    if actor is not None:
        record_admin_audit(
            request,
            actor=actor,
            action=AdminAuditLog.Action.UPDATE if existing_entry else AdminAuditLog.Action.CREATE,
            target_model="TimetableEntry",
            target_id=str(entry.pk),
            summary=f"Manual timetable slot: {section.name} {entry.day_name} P{period_number} -> {subject.code} ({room.code})",
        )
        from apps.notifications.models import Notification
        from apps.notifications.services import create_user_notification

        tt_link = "/academics/timetable/"
        msg = f"{section.name} • {entry.day_name} Period {period_number}: {subject.code} with {faculty.user.full_name} in Room {room.code}."
        for enr in StudentEnrollment.objects.filter(section=section, status="ENROLLED").select_related("student__user"):
            create_user_notification(
                recipient=enr.student.user,
                title=f"Timetable Update: {section.name}",
                message=msg,
                notification_type=Notification.NotificationType.ACADEMIC,
                event_type=Notification.EventType.TIMETABLE_CHANGE,
                link_url=tt_link,
            )
        if faculty.user_id != actor.pk:
            create_user_notification(
                recipient=faculty.user,
                title=f"Timetable Assignment: {section.name}",
                message=msg,
                notification_type=Notification.NotificationType.ACADEMIC,
                event_type=Notification.EventType.TIMETABLE_CHANGE,
                link_url=tt_link,
            )
    return entry


def build_timetable_grid(configuration: TimetableConfiguration, entries) -> dict:
    """Build structured Days x PeriodSlots matrix for UI rendering and PDF export."""
    period_slots = configuration.get_period_slots()
    working_days = configuration.normalized_working_days()
    lookup: dict[tuple[int, int], list[TimetableEntry]] = {}
    for e in entries:
        lookup.setdefault((e.day_of_week, e.period_number), []).append(e)

    rows = []
    for day in working_days:
        cells = []
        for slot in period_slots:
            p = slot["period_number"]
            cells.append(
                {
                    "period_number": p,
                    "is_break": slot["is_break"],
                    "entries": lookup.get((day, p), []),
                }
            )
        rows.append(
            {
                "day_index": day,
                "day_name": WEEKDAY_LABELS.get(day, f"Day {day}"),
                "cells": cells,
            }
        )
    return {"period_slots": period_slots, "rows": rows}


def build_today_timetable_status(configuration: TimetableConfiguration, entries, *, now_dt=None) -> dict:
    """Compute Today's Timetable in Asia/Kolkata with live current/next class highlighting & countdown."""
    ist_tz = ZoneInfo("Asia/Kolkata")
    now_ist = (now_dt or timezone.now()).astimezone(ist_tz)
    today_idx = now_ist.weekday()
    now_time = now_ist.time()
    today_name = WEEKDAY_LABELS.get(today_idx, now_ist.strftime("%A"))
    working_days = configuration.normalized_working_days()

    from apps.academics.models import AcademicEvent

    today_date = now_ist.date()
    holiday = AcademicEvent.objects.filter(
        is_archived=False,
        is_holiday=True,
        start_date__lte=today_date,
        end_date__gte=today_date,
    ).first()

    period_slots = configuration.get_period_slots()
    entry_by_period = {e.period_number: e for e in entries if e.day_of_week == today_idx}

    today_slots = []
    current_class = None
    next_class = None
    remaining_count = 0

    is_working_day = (today_idx in working_days) and (holiday is None)
    if is_working_day:
        for slot in period_slots:
            p = slot["period_number"]
            s_time = slot["start_time"]
            e_time = slot["end_time"]
            entry = entry_by_period.get(p)

            if e_time <= now_time:
                state = "completed"
            elif s_time <= now_time < e_time:
                state = "current"
            else:
                state = "upcoming"

            if entry is not None and not slot["is_break"]:
                if state == "current" and current_class is None:
                    current_class = {"slot": slot, "entry": entry}
                elif state == "upcoming":
                    remaining_count += 1
                    if next_class is None:
                        state = "next"
                        start_dt = now_ist.replace(hour=s_time.hour, minute=s_time.minute, second=0, microsecond=0)
                        mins = max(1, int((start_dt - now_ist).total_seconds() // 60))
                        hrs, rem_m = divmod(mins, 60)
                        countdown = f"Starts in {hrs}h {rem_m}m" if hrs else f"Starts in {rem_m} min{'s' if rem_m != 1 else ''}"
                        next_class = {"slot": slot, "entry": entry, "countdown": countdown, "minutes": mins}

            today_slots.append(
                {
                    **slot,
                    "entry": entry,
                    "state": state,
                }
            )

    return {
        "today_date": today_date,
        "today_name": today_name,
        "now_time_str": now_ist.strftime("%I:%M %p IST").lstrip("0"),
        "is_working_day": is_working_day,
        "holiday": holiday,
        "today_slots": today_slots,
        "current_class": current_class,
        "next_class": next_class,
        "remaining_classes_count": remaining_count,
    }


def build_timetable_pdf_bytes(*, title: str, subtitle: str, grid: dict) -> bytes:
    """Generate a landscape Campus360 weekly timetable PDF."""
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=10)
    pdf.add_page()

    pdf.set_fill_color(15, 23, 42)
    pdf.rect(0, 0, 297, 22, style="F")
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 13)
    pdf.set_xy(10, 5)
    pdf.cell(0, 6, _safe_pdf(title), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 8.5)
    pdf.set_x(10)
    pdf.cell(0, 5, _safe_pdf(subtitle))

    slots = grid["period_slots"]
    day_col_w = 28
    avail_w = 277 - day_col_w
    col_w = max(24, avail_w / max(1, len(slots)))

    pdf.set_y(27)
    pdf.set_fill_color(79, 70, 229)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 7.5)
    pdf.cell(day_col_w, 10, "Day / Time", border=1, fill=True, align="C")
    for s in slots:
        hdr = f"{s['label']}\n{s['time_range']}"
        x0, y0 = pdf.get_x(), pdf.get_y()
        pdf.multi_cell(col_w, 5, _safe_pdf(hdr), border=1, fill=True, align="C")
        pdf.set_xy(x0 + col_w, y0)
    pdf.ln(10)

    pdf.set_font("Helvetica", "", 7)
    for row in grid["rows"]:
        row_h = 16
        pdf.set_fill_color(241, 245, 249)
        pdf.set_text_color(15, 23, 42)
        pdf.set_font("Helvetica", "B", 8)
        pdf.cell(day_col_w, row_h, _safe_pdf(row["day_name"]), border=1, fill=True, align="C")
        pdf.set_font("Helvetica", "", 6.8)

        for cell in row["cells"]:
            x0, y0 = pdf.get_x(), pdf.get_y()
            if cell["is_break"]:
                pdf.set_fill_color(254, 243, 199)
                pdf.cell(col_w, row_h, "BREAK", border=1, fill=True, align="C")
            elif cell["entries"]:
                lines = []
                for e in cell["entries"][:2]:
                    lines.append(f"{e.subject.code} ({e.room.code})")
                    lines.append(f"{e.section.name} | {e.faculty.user.full_name[:14]}")
                pdf.multi_cell(col_w, row_h / max(2, len(lines)), _safe_pdf("\n".join(lines)), border=1, align="C")
                pdf.set_xy(x0 + col_w, y0)
            else:
                pdf.cell(col_w, row_h, "-", border=1, align="C")
        pdf.ln(row_h)

    return bytes(pdf.output())
