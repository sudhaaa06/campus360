"""Google OR-Tools CP-SAT Timetable Constraint Solver with Blocking Constraint Diagnostics."""
from collections import defaultdict
from dataclasses import dataclass

from django.db import transaction

from apps.academics.models import Section
from apps.academics.timetable_models import (
    WEEKDAY_LABELS,
    CampusRoom,
    FacultyUnavailability,
    SubjectWeeklyRequirement,
    TimetableConfiguration,
    TimetableEntry,
)
from apps.faculty.models import FacultyProfile, FacultySubjectAssignment
from apps.students.models import StudentEnrollment


@dataclass
class ScheduleTask:
    req: SubjectWeeklyRequirement
    assignment: FacultySubjectAssignment
    section: Section
    faculty: FacultyProfile
    weekly_hours: int
    requires_lab: bool
    consecutive_periods: int
    min_capacity: int


def _effective_section_size(section: Section) -> int:
    enrolled = StudentEnrollment.objects.filter(
        section=section,
        status=StudentEnrollment.Status.ENROLLED,
        student__is_archived=False,
    ).count()
    return enrolled if enrolled > 0 else int(section.capacity or 0)


def generate_timetable_with_ortools(
    *,
    configuration: TimetableConfiguration,
    sections: list[Section],
    actor=None,
    clear_existing_for_sections: bool = True,
    enforce_room_capacity: bool = True,
) -> dict:
    """Solve conflict-free weekly timetables for target sections via OR-Tools CP-SAT.

    Returns {
        'success': bool,
        'created_count': int,
        'blockers': list[str],
        'solver_status': str,
        'entries': list[TimetableEntry],
    }
    """
    blockers: list[str] = []
    if not sections:
        return {
            "success": False,
            "created_count": 0,
            "blockers": ["No sections were selected for timetable generation."],
            "solver_status": "INVALID_INPUT",
            "entries": [],
        }

    working_days = configuration.normalized_working_days()
    teaching_periods = configuration.teaching_periods()
    if not working_days:
        blockers.append("No working days are configured in the timetable setup.")
    if not teaching_periods:
        blockers.append(
            f"All {configuration.periods_per_day} periods are marked as breaks; at least 1 teaching period per day is required."
        )
    if blockers:
        return {
            "success": False,
            "created_count": 0,
            "blockers": blockers,
            "solver_status": "INVALID_CONFIG",
            "entries": [],
        }

    all_slots: list[tuple[int, int]] = [
        (day, period) for day in working_days for period in teaching_periods
    ]
    total_week_slots = len(all_slots)

    # Load active classrooms & laboratories
    active_rooms = list(
        CampusRoom.objects.filter(is_active=True, is_archived=False).order_by("room_type", "code")
    )
    lab_rooms = [r for r in active_rooms if r.room_type == CampusRoom.RoomType.LAB]
    theory_rooms = [
        r for r in active_rooms if r.room_type in {CampusRoom.RoomType.CLASSROOM, CampusRoom.RoomType.SEMINAR_HALL}
    ]

    # Existing entries in other sections of the same semester remain locked so incremental generation never conflicts
    target_section_ids = {s.pk for s in sections}
    locked_entries = list(
        TimetableEntry.objects.filter(semester=configuration.semester)
        .exclude(section_id__in=target_section_ids)
        .select_related("faculty", "room", "section")
    )
    locked_faculty_slots: set[tuple[str, int, int]] = {
        (str(e.faculty_id), e.day_of_week, e.period_number) for e in locked_entries
    }
    locked_room_slots: set[tuple[str, int, int]] = {
        (str(e.room_id), e.day_of_week, e.period_number) for e in locked_entries
    }

    unavail_rows = FacultyUnavailability.objects.all()
    faculty_unavail: set[tuple[str, int, int]] = {
        (str(u.faculty_id), u.day_of_week, u.period_number) for u in unavail_rows
    }

    tasks: list[ScheduleTask] = []
    section_sizes = {sec.pk: _effective_section_size(sec) for sec in sections}

    for sec in sections:
        assignments = list(
            FacultySubjectAssignment.objects.filter(
                section=sec,
                semester=configuration.semester,
                is_active=True,
            )
            .select_related("subject", "faculty", "faculty__user")
            .order_by("subject__code")
        )
        if not assignments:
            blockers.append(
                f"Section {sec.name} has no active Faculty Subject Allocations for {configuration.semester.name}."
            )
            continue

        sec_hours = 0
        for assign in assignments:
            req, _ = SubjectWeeklyRequirement.objects.get_or_create(
                section=sec,
                subject=assign.subject,
                semester=configuration.semester,
                defaults={
                    "weekly_hours": max(1, min(6, int(round(float(assign.subject.credits))))),
                    "requires_lab": assign.subject.subject_type == assign.subject.SubjectType.LAB,
                    "consecutive_periods": 2 if assign.subject.subject_type == assign.subject.SubjectType.LAB else 1,
                },
            )
            is_lab = bool(req.requires_lab or assign.subject.subject_type == assign.subject.SubjectType.LAB)
            sec_hours += req.weekly_hours

            if assign.faculty.availability_status in {
                FacultyProfile.AvailabilityStatus.ON_LEAVE,
                FacultyProfile.AvailabilityStatus.SABBATICAL,
            }:
                blockers.append(
                    f"Faculty {assign.faculty.user.full_name} ({assign.faculty.employee_id}) is currently {assign.faculty.get_availability_status_display()} and cannot be scheduled for {assign.subject.code}."
                )

            tasks.append(
                ScheduleTask(
                    req=req,
                    assignment=assign,
                    section=sec,
                    faculty=assign.faculty,
                    weekly_hours=req.weekly_hours,
                    requires_lab=is_lab,
                    consecutive_periods=max(1, req.consecutive_periods),
                    min_capacity=section_sizes[sec.pk] if enforce_room_capacity else 0,
                )
            )

        if sec_hours > total_week_slots:
            blockers.append(
                f"Section {sec.name} requires {sec_hours} weekly periods, exceeding the {total_week_slots} non-break slots available."
            )

    # Structural check on rooms and faculty slot counts
    faculty_hours: dict[str, tuple[FacultyProfile, int]] = {}
    for task in tasks:
        fid = str(task.faculty.pk)
        _, prev_h = faculty_hours.get(fid, (task.faculty, 0))
        faculty_hours[fid] = (task.faculty, prev_h + task.weekly_hours)

        candidate_rooms = lab_rooms if task.requires_lab else theory_rooms
        if task.requires_lab and not lab_rooms:
            blockers.append(
                f"Subject {task.assignment.subject.code} ({task.section.name}) requires a Laboratory, but no active LAB rooms exist."
            )
        elif not task.requires_lab and not theory_rooms:
            blockers.append(
                f"Subject {task.assignment.subject.code} ({task.section.name}) requires a Classroom/Seminar Hall, but none are active."
            )
        elif enforce_room_capacity:
            sized = [r for r in candidate_rooms if r.capacity >= task.min_capacity]
            if not sized:
                blockers.append(
                    f"No active {'Laboratory' if task.requires_lab else 'Classroom'} has capacity >= {task.min_capacity} required for {task.section.name} ({task.assignment.subject.code})."
                )

    for fid, (fac_obj, req_hrs) in faculty_hours.items():
        avail_slots = [
            s for s in all_slots
            if (fid, s[0], s[1]) not in faculty_unavail and (fid, s[0], s[1]) not in locked_faculty_slots
        ]
        if req_hrs > len(avail_slots):
            blockers.append(
                f"Faculty {fac_obj.user.full_name} requires {req_hrs} weekly periods, but only {len(avail_slots)} unblocked slots remain after unavailability & existing bookings."
            )

    # Check total concurrent lab room capacity across all tasks
    total_lab_hours = sum(t.weekly_hours for t in tasks if t.requires_lab)
    free_lab_slot_capacity = sum(
        1
        for r in lab_rooms
        for s in all_slots
        if (str(r.pk), s[0], s[1]) not in locked_room_slots
    )
    if total_lab_hours > free_lab_slot_capacity:
        blockers.append(
            f"Total laboratory hours required ({total_lab_hours}) exceed total available lab-room slots ({free_lab_slot_capacity})."
        )

    if blockers:
        return {
            "success": False,
            "created_count": 0,
            "blockers": sorted(set(blockers)),
            "solver_status": "PRECHECK_BLOCKED",
            "entries": [],
        }

    # Try Google OR-Tools CP-SAT first; gracefully fall back to deterministic backtracking CSP if native extension mismatches Python runtime
    try:
        from ortools.sat.python import cp_model
    except Exception:
        return _solve_timetable_with_backtracking(
            configuration=configuration,
            tasks=tasks,
            sections=sections,
            active_rooms=active_rooms,
            lab_rooms=lab_rooms,
            theory_rooms=theory_rooms,
            all_slots=all_slots,
            working_days=working_days,
            faculty_unavail=faculty_unavail,
            locked_faculty_slots=locked_faculty_slots,
            locked_room_slots=locked_room_slots,
            target_section_ids=target_section_ids,
            clear_existing_for_sections=clear_existing_for_sections,
            enforce_room_capacity=enforce_room_capacity,
            actor=actor,
        )

    # Build Google OR-Tools CP-SAT model with assumption literals for exact conflict diagnosis if infeasible
    model = cp_model.CpModel()
    x: dict[tuple[int, int, int], object] = {}
    room_index = {r.pk: idx for idx, r in enumerate(active_rooms)}
    slot_index = {s: idx for idx, s in enumerate(all_slots)}

    task_allowed_rooms: dict[int, list[int]] = {}
    for t_idx, task in enumerate(tasks):
        pool = lab_rooms if task.requires_lab else theory_rooms
        if enforce_room_capacity:
            pool = [r for r in pool if r.capacity >= task.min_capacity]
        r_indices = [room_index[r.pk] for r in pool]
        task_allowed_rooms[t_idx] = r_indices

        fid = str(task.faculty.pk)
        for s_idx, (day, period) in enumerate(all_slots):
            if (fid, day, period) in faculty_unavail or (fid, day, period) in locked_faculty_slots:
                continue
            for r_idx in r_indices:
                rid = str(active_rooms[r_idx].pk)
                if (rid, day, period) in locked_room_slots:
                    continue
                x[(t_idx, s_idx, r_idx)] = model.NewBoolVar(f"x_t{t_idx}_s{s_idx}_r{r_idx}")

    assumption_labels: dict[int, str] = {}

    # Constraint 1: Exact weekly subject hours
    for t_idx, task in enumerate(tasks):
        vars_for_task = [var for (ti, _, _), var in x.items() if ti == t_idx]
        lit = model.NewBoolVar(f"asm_req_{t_idx}")
        assumption_labels[lit.Index()] = (
            f"Weekly hours requirement ({task.weekly_hours} hrs) for {task.assignment.subject.code} in {task.section.name} could not be satisfied with current faculty/room constraints."
        )
        model.AddAssumption(lit)
        model.Add(sum(vars_for_task) == task.weekly_hours).OnlyEnforceIf(lit)

    # Constraint 2: No overlapping classes in the same section
    for sec in sections:
        t_indices_sec = [ti for ti, t in enumerate(tasks) if t.section.pk == sec.pk]
        for s_idx, (day, period) in enumerate(all_slots):
            vars_slot = [var for (ti, si, _), var in x.items() if ti in t_indices_sec and si == s_idx]
            if len(vars_slot) > 1:
                model.Add(sum(vars_slot) <= 1)

    # Constraint 3: Prevent faculty double booking
    fac_task_map: dict[str, list[int]] = defaultdict(list)
    fac_obj_map: dict[str, FacultyProfile] = {}
    for ti, t in enumerate(tasks):
        fac_task_map[str(t.faculty.pk)].append(ti)
        fac_obj_map[str(t.faculty.pk)] = t.faculty

    for fid, ti_list in fac_task_map.items():
        for s_idx, (day, period) in enumerate(all_slots):
            vars_fac = [var for (ti, si, _), var in x.items() if ti in ti_list and si == s_idx]
            if len(vars_fac) > 1:
                lit = model.NewBoolVar(f"asm_fac_{fid}_{s_idx}")
                assumption_labels[lit.Index()] = (
                    f"Faculty conflict for {fac_obj_map[fid].user.full_name} on {WEEKDAY_LABELS.get(day)} Period {period}."
                )
                model.AddAssumption(lit)
                model.Add(sum(vars_fac) <= 1).OnlyEnforceIf(lit)

    # Constraint 4: Prevent classroom / laboratory double booking
    for r_idx, room in enumerate(active_rooms):
        for s_idx, (day, period) in enumerate(all_slots):
            vars_room = [var for (_, si, ri), var in x.items() if ri == r_idx and si == s_idx]
            if len(vars_room) > 1:
                lit = model.NewBoolVar(f"asm_room_{r_idx}_{s_idx}")
                assumption_labels[lit.Index()] = (
                    f"Room allocation conflict for {room.code} ({room.get_room_type_display()}) on {WEEKDAY_LABELS.get(day)} Period {period}."
                )
                model.AddAssumption(lit)
                model.Add(sum(vars_room) <= 1).OnlyEnforceIf(lit)

    # Soft Constraint / Objective: spread non-lab subjects evenly across days (discourage > 1 hr/day)
    penalties = []
    for t_idx, task in enumerate(tasks):
        if task.requires_lab:
            continue
        for day in working_days:
            day_s_indices = {slot_index[(day, p)] for p in teaching_periods if (day, p) in slot_index}
            day_vars = [var for (ti, si, _), var in x.items() if ti == t_idx and si in day_s_indices]
            if len(day_vars) > 1:
                excess = model.NewIntVar(0, len(day_vars), f"excess_t{t_idx}_d{day}")
                model.Add(excess >= sum(day_vars) - 1)
                penalties.append(excess)

    if penalties:
        model.Minimize(sum(penalties))

    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = 10.0
    status = solver.Solve(model)

    if status not in {cp_model.OPTIMAL, cp_model.FEASIBLE}:
        sufficient = solver.SufficientAssumptionsForInfeasibility()
        infeasible_reasons = [
            assumption_labels[idx]
            for idx in sufficient
            if idx in assumption_labels
        ]
        if not infeasible_reasons:
            infeasible_reasons = [
                "No valid conflict-free schedule satisfies all simultaneous section, faculty, and room availability constraints."
            ]
        return {
            "success": False,
            "created_count": 0,
            "blockers": sorted(set(infeasible_reasons)),
            "solver_status": solver.StatusName(status),
            "entries": [],
        }

    # Persist solved timetable transactionally
    created_entries: list[TimetableEntry] = []
    with transaction.atomic():
        if clear_existing_for_sections:
            TimetableEntry.objects.filter(
                semester=configuration.semester,
                section_id__in=target_section_ids,
            ).delete()

        for (t_idx, s_idx, r_idx), var in x.items():
            if solver.Value(var) == 1:
                task = tasks[t_idx]
                day, period = all_slots[s_idx]
                room = active_rooms[r_idx]
                entry = TimetableEntry.objects.create(
                    configuration=configuration,
                    academic_year=configuration.semester.academic_year,
                    semester=configuration.semester,
                    section=task.section,
                    subject=task.assignment.subject,
                    faculty=task.faculty,
                    room=room,
                    day_of_week=day,
                    period_number=period,
                    is_manual_override=False,
                    created_by=actor,
                )
                created_entries.append(entry)

    return {
        "success": True,
        "created_count": len(created_entries),
        "blockers": [],
        "solver_status": solver.StatusName(status),
        "entries": created_entries,
    }


def _solve_timetable_with_backtracking(
    *,
    configuration,
    tasks,
    sections,
    active_rooms,
    lab_rooms,
    theory_rooms,
    all_slots,
    working_days,
    faculty_unavail,
    locked_faculty_slots,
    locked_room_slots,
    target_section_ids,
    clear_existing_for_sections: bool,
    enforce_room_capacity: bool,
    actor=None,
) -> dict:
    """Deterministic backtracking CSP solver enforcing exact section, faculty, room, and lab constraints."""
    units: list[tuple[int, ScheduleTask]] = []
    # Most-constrained-first ordering (labs first, higher weekly hours first)
    for idx, task in sorted(
        enumerate(tasks),
        key=lambda pair: (not pair[1].requires_lab, -pair[1].weekly_hours, pair[0]),
    ):
        for _ in range(task.weekly_hours):
            units.append((idx, task))

    task_allowed_rooms: dict[int, list[CampusRoom]] = {}
    for idx, task in enumerate(tasks):
        pool = lab_rooms if task.requires_lab else theory_rooms
        if enforce_room_capacity:
            pool = [r for r in pool if r.capacity >= task.min_capacity]
        task_allowed_rooms[idx] = pool

    used_section_slots: set[tuple[str, int, int]] = set()
    used_faculty_slots: set[tuple[str, int, int]] = set(locked_faculty_slots)
    used_room_slots: set[tuple[str, int, int]] = set(locked_room_slots)
    task_day_counts: dict[tuple[int, int], int] = defaultdict(int)
    assignments_out: list[tuple[ScheduleTask, int, int, CampusRoom]] = []

    def _backtrack(pos: int) -> bool:
        if pos == len(units):
            return True
        t_idx, task = units[pos]
        sec_id = str(task.section.pk)
        fac_id = str(task.faculty.pk)
        # Prefer days with fewer hours of this subject first
        ordered_slots = sorted(
            all_slots,
            key=lambda dp: (task_day_counts[(t_idx, dp[0])], dp[0], dp[1]),
        )
        for day, period in ordered_slots:
            if (sec_id, day, period) in used_section_slots:
                continue
            if (fac_id, day, period) in faculty_unavail or (fac_id, day, period) in used_faculty_slots:
                continue
            if not task.requires_lab and task_day_counts[(t_idx, day)] >= 2:
                continue
            for room in task_allowed_rooms[t_idx]:
                rid = str(room.pk)
                if (rid, day, period) in used_room_slots:
                    continue
                used_section_slots.add((sec_id, day, period))
                used_faculty_slots.add((fac_id, day, period))
                used_room_slots.add((rid, day, period))
                task_day_counts[(t_idx, day)] += 1
                assignments_out.append((task, day, period, room))
                if _backtrack(pos + 1):
                    return True
                assignments_out.pop()
                task_day_counts[(t_idx, day)] -= 1
                used_room_slots.remove((rid, day, period))
                used_faculty_slots.remove((fac_id, day, period))
                used_section_slots.remove((sec_id, day, period))
        return False

    if not _backtrack(0):
        return {
            "success": False,
            "created_count": 0,
            "blockers": [
                "No valid conflict-free schedule satisfies all simultaneous section, faculty, and room availability constraints."
            ],
            "solver_status": "INFEASIBLE",
            "entries": [],
        }

    created_entries: list[TimetableEntry] = []
    with transaction.atomic():
        if clear_existing_for_sections:
            TimetableEntry.objects.filter(
                semester=configuration.semester,
                section_id__in=target_section_ids,
            ).delete()
        for task, day, period, room in assignments_out:
            created_entries.append(
                TimetableEntry.objects.create(
                    configuration=configuration,
                    academic_year=configuration.semester.academic_year,
                    semester=configuration.semester,
                    section=task.section,
                    subject=task.assignment.subject,
                    faculty=task.faculty,
                    room=room,
                    day_of_week=day,
                    period_number=period,
                    is_manual_override=False,
                    created_by=actor,
                )
            )
    return {
        "success": True,
        "created_count": len(created_entries),
        "blockers": [],
        "solver_status": "FEASIBLE_CSP",
        "entries": created_entries,
    }
