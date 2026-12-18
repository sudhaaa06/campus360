"""Reproducible large-scale synthetic seed command: 5 departments, 500 students, 40 faculty & full domain data."""
import random
import secrets
from datetime import date, time, timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.contrib.auth.hashers import make_password
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.academics.models import (
    AcademicYear,
    Course,
    Department,
    Section,
    Semester,
    Subject,
)
from apps.accounts.models import User
from apps.assignments.models import Assignment, AssignmentSubmission
from apps.attendance.models import AttendanceRecord, AttendanceSession, AttendanceSettings
from apps.complaints.models import Complaint
from apps.examinations.grading import ensure_default_grading_scheme, evaluate_mark_against_scheme
from apps.examinations.models import Examination, StudentMark
from apps.faculty.models import FacultyProfile, FacultySubjectAssignment
from apps.fees.models import FeeStructure, FeeTransaction, StudentFeeAccount
from apps.notifications.models import Announcement, Notification
from apps.placements.models import Company, PlacementDrive, StudentPlacementProfile
from apps.students.models import ParentProfile, StudentEnrollment, StudentProfile


class Command(BaseCommand):
    help = "Seed reproducible large-scale synthetic dataset: 5 departments, 500 students, 40 faculty, and domain records."

    def add_arguments(self, parser):
        parser.add_argument(
            "--write-file",
            action="store_true",
            help="Write generated scale sample account credentials to .demo-scale-credentials.local.txt (gitignored).",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        rng = random.Random(2026)
        scale_password = f"C360Scale!{secrets.token_urlsafe(10)}"
        hashed_pw = make_password(scale_password)
        today = date.today()

        # Ensure academic year & multiple semesters
        acad_year, _ = AcademicYear.objects.get_or_create(
            label="2026-2027",
            defaults={
                "start_date": date(2026, 7, 1),
                "end_date": date(2027, 5, 31),
                "is_current": True,
            },
        )
        sem_5, _ = Semester.objects.get_or_create(
            academic_year=acad_year,
            number=5,
            defaults={
                "name": "Semester 5",
                "term_type": Semester.TermType.ODD,
                "start_date": date(2026, 7, 15),
                "end_date": date(2026, 12, 20),
                "is_current": False,
            },
        )
        sem_6, _ = Semester.objects.get_or_create(
            academic_year=acad_year,
            number=6,
            defaults={
                "name": "Semester 6",
                "term_type": Semester.TermType.EVEN,
                "start_date": date(2027, 1, 5),
                "end_date": date(2027, 5, 25),
                "is_current": False,
            },
        )
        sem_7, _ = Semester.objects.get_or_create(
            academic_year=acad_year,
            number=7,
            defaults={
                "name": "Semester 7",
                "term_type": Semester.TermType.ODD,
                "start_date": date(2026, 7, 15),
                "end_date": date(2026, 12, 20),
                "is_current": True,
            },
        )

        # Admin & Placement Officer
        admin_user, _ = User.objects.get_or_create(
            email="scale.admin@campus360.edu",
            defaults={
                "full_name": "Scale Institutional Admin",
                "role": User.Role.COLLEGE_ADMIN,
                "password": hashed_pw,
                "is_staff": True,
            },
        )
        placement_user, _ = User.objects.get_or_create(
            email="scale.placement@campus360.edu",
            defaults={
                "full_name": "Scale Placement Officer",
                "role": User.Role.PLACEMENT_OFFICER,
                "password": hashed_pw,
            },
        )

        # 1. 5 Departments + Courses + 10 Sections + 30 Subjects + 40 Faculty
        dept_specs = [
            ("IT", "Information Technology", "B.Tech Information Technology"),
            ("CSE", "Computer Science and Engineering", "B.Tech Computer Science"),
            ("ECE", "Electronics and Communication", "B.Tech Electronics & Comm"),
            ("MECH", "Mechanical Engineering", "B.Tech Mechanical Engineering"),
            ("CIVIL", "Civil Engineering", "B.Tech Civil Engineering"),
        ]

        departments: list[Department] = []
        courses: dict[str, Course] = {}
        sections: dict[str, list[Section]] = {}
        subjects_by_dept: dict[str, list[Subject]] = {}
        faculty_by_dept: dict[str, list[FacultyProfile]] = {}

        AttendanceSettings.objects.get_or_create(
            department=None,
            defaults={
                "minimum_percentage": Decimal("75.00"),
                "warning_buffer_percentage": Decimal("5.00"),
                "consecutive_absence_threshold": 3,
            },
        )
        scheme = ensure_default_grading_scheme()

        for d_code, d_name, c_name in dept_specs:
            hod_email = f"scale.hod.{d_code.lower()}@campus360.edu"
            hod_user, _ = User.objects.get_or_create(
                email=hod_email,
                defaults={
                    "full_name": f"Dr. HOD {d_code}",
                    "role": User.Role.HOD,
                    "password": hashed_pw,
                },
            )
            dept, _ = Department.objects.get_or_create(
                code=d_code,
                defaults={"name": d_name, "hod": hod_user},
            )
            if dept.hod_id is None:
                dept.hod = hod_user
                dept.save(update_fields=["hod"])
            departments.append(dept)

            course, _ = Course.objects.get_or_create(
                department=dept,
                code=f"BTECH-{d_code}",
                defaults={"name": c_name, "duration_years": 4},
            )
            courses[d_code] = course

            sec_list: list[Section] = []
            for sec_suffix in ("A", "B"):
                sec, _ = Section.objects.get_or_create(
                    course=course,
                    academic_year=acad_year,
                    semester=sem_7,
                    name=f"{d_code}-SC-{sec_suffix}",
                    defaults={"capacity": 60},
                )
                sec_list.append(sec)
            sections[d_code] = sec_list

            # 6 subjects per department across Sem 5, 6, 7
            subj_list: list[Subject] = []
            for s_idx in range(1, 7):
                sem_num = 5 if s_idx <= 2 else (6 if s_idx <= 4 else 7)
                s_code = f"{d_code}S{sem_num}0{s_idx}"
                subj, _ = Subject.objects.get_or_create(
                    department=dept,
                    course=course,
                    code=s_code,
                    defaults={
                        "name": f"{d_code} Core Subject {s_idx}",
                        "semester_number": sem_num,
                        "credits": Decimal("4.0"),
                        "subject_type": Subject.SubjectType.CORE,
                    },
                )
                subj_list.append(subj)
            subjects_by_dept[d_code] = subj_list

            # 8 Faculty members per department => 40 total faculty
            fac_list: list[FacultyProfile] = []
            for f_idx in range(1, 9):
                emp_id = f"SC-FAC-{d_code}-{f_idx:02d}"
                f_email = f"scale.fac.{d_code.lower()}{f_idx}@campus360.edu"
                f_user, _ = User.objects.get_or_create(
                    email=f_email,
                    defaults={
                        "full_name": f"Prof. {d_code} Faculty {f_idx}",
                        "role": User.Role.FACULTY,
                        "password": hashed_pw,
                    },
                )
                fac_prof, _ = FacultyProfile.objects.get_or_create(
                    employee_id=emp_id,
                    defaults={
                        "user": f_user,
                        "department": dept,
                        "designation": "Assistant Professor" if f_idx > 2 else "Professor",
                        "experience_years": 3 + f_idx,
                        "qualification": "Ph.D." if f_idx <= 3 else "M.Tech",
                    },
                )
                fac_list.append(fac_prof)
            faculty_by_dept[d_code] = fac_list

            # Allocate subjects & advisors cleanly
            for sec_i, sec in enumerate(sec_list):
                if sec.class_advisor_id is None:
                    sec.class_advisor = fac_list[sec_i]
                    sec.save(update_fields=["class_advisor"])
                for s_i, subj in enumerate(subj_list[4:]):
                    FacultySubjectAssignment.objects.get_or_create(
                        faculty=fac_list[(sec_i * 2 + s_i) % len(fac_list)],
                        subject=subj,
                        section=sec,
                        academic_year=acad_year,
                        semester=sem_7,
                    )

        # 2. Create 500 Students (100 per department across 2 sections each) via bulk creation
        existing_regs = set(
            StudentProfile.objects.filter(register_number__startswith="SC26").values_list("register_number", flat=True)
        )
        new_student_users: list[User] = []
        pending_student_meta: list[tuple[str, str, Department, Course, Section, int]] = []

        for dept in departments:
            d_code = dept.code
            sec_list = sections[d_code]
            course = courses[d_code]
            for idx in range(1, 101):
                reg_no = f"SC26{d_code[:2]}{idx:03d}"
                if reg_no in existing_regs:
                    continue
                email = f"{reg_no.lower()}@campus360.edu"
                sec = sec_list[0] if idx <= 50 else sec_list[1]
                new_student_users.append(
                    User(
                        email=email,
                        full_name=f"{d_code} Student {idx:03d}",
                        role=User.Role.STUDENT,
                        password=hashed_pw,
                        is_active=True,
                    )
                )
                pending_student_meta.append((email, reg_no, dept, course, sec, idx))

        if new_student_users:
            User.objects.bulk_create(new_student_users, ignore_conflicts=True)
            created_users_map = {
                u.email: u
                for u in User.objects.filter(email__in=[m[0] for m in pending_student_meta])
            }
            new_profiles = [
                StudentProfile(
                    user=created_users_map[email],
                    register_number=reg_no,
                    roll_number=f"{idx:03d}",
                    department=dept,
                    course=course,
                    admission_year=2023,
                    current_semester_number=7,
                    guardian_phone=f"+91-98000{idx:05d}",
                )
                for email, reg_no, dept, course, sec, idx in pending_student_meta
                if email in created_users_map
            ]
            StudentProfile.objects.bulk_create(new_profiles, ignore_conflicts=True)

            profiles_map = {
                sp.register_number: sp
                for sp in StudentProfile.objects.filter(register_number__in=[m[1] for m in pending_student_meta])
            }
            new_enrollments = [
                StudentEnrollment(
                    student=profiles_map[reg_no],
                    section=sec,
                    academic_year=acad_year,
                    semester=sem_7,
                    status=StudentEnrollment.Status.ENROLLED,
                )
                for _, reg_no, _, _, sec, _ in pending_student_meta
                if reg_no in profiles_map
            ]
            StudentEnrollment.objects.bulk_create(new_enrollments, ignore_conflicts=True)

        scale_students = list(
            StudentProfile.objects.filter(register_number__startswith="SC26")
            .select_related("user", "department", "course")
            .order_by("register_number")
        )

        # Ensure sample linked parent for first scale student
        if scale_students:
            p_user, _ = User.objects.get_or_create(
                email="scale.parent.it001@campus360.edu",
                defaults={"full_name": "Scale Parent IT 001", "role": User.Role.PARENT, "password": hashed_pw},
            )
            p_prof, _ = ParentProfile.objects.get_or_create(user=p_user)
            p_prof.linked_students.add(scale_students[0])

        # 3. Attendance Sessions & Bulk Attendance Records across all 10 scale sections
        enrollments_by_section: dict = {}
        for enr in StudentEnrollment.objects.filter(
            student__in=scale_students, status=StudentEnrollment.Status.ENROLLED
        ).select_related("student"):
            enrollments_by_section.setdefault(enr.section_id, []).append(enr.student)

        attendance_records_to_create: list[AttendanceRecord] = []
        for dept in departments:
            d_code = dept.code
            subj = subjects_by_dept[d_code][4]
            fac = faculty_by_dept[d_code][0]
            for sec in sections[d_code]:
                for day_offset in (2, 1):
                    sess, created = AttendanceSession.objects.get_or_create(
                        section=sec,
                        subject=subj,
                        date=today - timedelta(days=day_offset),
                        period_number=1,
                        defaults={
                            "department": dept,
                            "academic_year": acad_year,
                            "semester": sem_7,
                            "faculty": fac,
                            "created_by": fac.user,
                            "topic": f"{subj.code} Lecture Unit {day_offset}",
                            "is_finalized": True,
                        },
                    )
                    if created:
                        for stu in enrollments_by_section.get(sec.id, []):
                            st = AttendanceRecord.Status.PRESENT if rng.random() > 0.18 else AttendanceRecord.Status.ABSENT
                            attendance_records_to_create.append(
                                AttendanceRecord(session=sess, student=stu, status=st, marked_by=fac.user)
                            )
        if attendance_records_to_create:
            AttendanceRecord.objects.bulk_create(attendance_records_to_create, ignore_conflicts=True)

        # 4. Examinations, Bulk Marks & Assignments across all 10 sections
        marks_to_create: list[StudentMark] = []
        for dept in departments:
            d_code = dept.code
            subj = subjects_by_dept[d_code][4]
            fac = faculty_by_dept[d_code][0]
            for sec in sections[d_code]:
                exam, e_created = Examination.objects.get_or_create(
                    section=sec,
                    subject=subj,
                    title=f"{sec.name} Scale Internal Assessment",
                    defaults={
                        "department": dept,
                        "academic_year": acad_year,
                        "semester": sem_7,
                        "course": courses[d_code],
                        "faculty": fac,
                        "exam_type": Examination.ExamType.INTERNAL,
                        "exam_date": today - timedelta(days=5),
                        "max_marks": Decimal("100.00"),
                        "passing_marks": Decimal("40.00"),
                        "result_status": Examination.ResultStatus.PUBLISHED,
                        "published_by": admin_user,
                        "published_at": timezone.now(),
                    },
                )
                if e_created:
                    for stu in enrollments_by_section.get(sec.id, []):
                        score = Decimal(str(rng.randint(36, 98)))
                        ev = evaluate_mark_against_scheme(
                            marks_obtained=score,
                            is_absent=False,
                            max_marks=Decimal("100.00"),
                            passing_marks=Decimal("40.00"),
                            scheme=scheme,
                        )
                        marks_to_create.append(
                            StudentMark(
                                examination=exam,
                                student=stu,
                                marks_obtained=score,
                                percentage=ev["percentage"],
                                letter_grade=ev["letter_grade"],
                                grade_point=ev["grade_point"],
                                is_pass=ev["is_pass"],
                                entered_by=fac.user,
                            )
                        )
                Assignment.objects.get_or_create(
                    section=sec,
                    subject=subj,
                    title=f"{sec.name} Case Study Submission",
                    defaults={
                        "department": dept,
                        "academic_year": acad_year,
                        "semester": sem_7,
                        "faculty": fac,
                        "created_by": fac.user,
                        "description": "Analyze system architecture trade-offs and submit report PDF.",
                        "max_marks": Decimal("25.00"),
                        "due_at": timezone.now() + timedelta(days=4),
                        "is_published": True,
                    },
                )
        if marks_to_create:
            StudentMark.objects.bulk_create(marks_to_create, ignore_conflicts=True)

        # 5. Fee Structures & 500 Fee Accounts
        fee_struct_by_dept: dict[str, FeeStructure] = {}
        for dept in departments:
            fs, _ = FeeStructure.objects.get_or_create(
                course=courses[dept.code],
                semester=sem_7,
                defaults={
                    "department": dept,
                    "academic_year": acad_year,
                    "name": f"{dept.code} Sem 7 Scale Fee",
                    "tuition_fee": Decimal("45000.00"),
                    "hostel_fee": Decimal("0.00"),
                    "transport_fee": Decimal("4500.00"),
                    "examination_fee": Decimal("2500.00"),
                    "other_fee": Decimal("1000.00"),
                    "due_date": today + timedelta(days=15),
                },
            )
            fee_struct_by_dept[dept.code] = fs

        existing_fee_students = set(
            StudentFeeAccount.objects.filter(student__in=scale_students).values_list("student_id", flat=True)
        )
        new_fee_accounts = [
            StudentFeeAccount(
                student=stu,
                fee_structure=fee_struct_by_dept[stu.department.code],
                tuition_amount=Decimal("45000.00"),
                transport_amount=Decimal("4500.00"),
                examination_amount=Decimal("2500.00"),
                other_amount=Decimal("1000.00"),
                scholarship_adjustment=Decimal("5000.00") if i % 5 == 0 else Decimal("0.00"),
                due_date=today + timedelta(days=15),
                status=StudentFeeAccount.Status.UNPAID,
            )
            for i, stu in enumerate(scale_students)
            if stu.id not in existing_fee_students
        ]
        if new_fee_accounts:
            StudentFeeAccount.objects.bulk_create(new_fee_accounts, ignore_conflicts=True)

        # 6. Placement Companies & Drives
        comp, _ = Company.objects.get_or_create(
            name="Apex Scale Systems",
            defaults={"industry": "Enterprise Software", "headquarters": "Bengaluru", "is_active": True},
        )
        drv, drv_created = PlacementDrive.objects.get_or_create(
            company=comp,
            job_title="Graduate Software Engineer",
            defaults={
                "job_description": "Full-stack & distributed systems engineering track.",
                "salary_package_lpa": Decimal("9.50"),
                "job_location": "Bengaluru / Hybrid",
                "minimum_cgpa": Decimal("6.50"),
                "max_active_arrears": 1,
                "required_skills_csv": "Python, SQL",
                "application_deadline": timezone.now() + timedelta(days=30),
                "created_by": placement_user,
                "is_active": True,
            },
        )
        if drv_created:
            drv.eligible_departments.set(departments)

        # 7. Complaints (10 sample scale tickets)
        if scale_students and not Complaint.objects.filter(title__startswith="[Scale]").exists():
            categories = list(Complaint.Category.values)
            for i in range(10):
                stu = scale_students[i * 10]
                Complaint.objects.create(
                    ticket_id=f"CMP-SC-{i+1:04d}",
                    title=f"[Scale] Facility Ticket #{i+1}",
                    description="Routine maintenance check requested by section representative.",
                    category=categories[i % len(categories)],
                    priority=Complaint.Priority.MEDIUM,
                    status=Complaint.Status.OPEN if i % 2 == 0 else Complaint.Status.IN_PROGRESS,
                    department=stu.department,
                    submitted_by=stu.user,
                )

        # 8. Announcements & Bulk Scale Notifications
        ann, _ = Announcement.objects.get_or_create(
            title="Scale Academic Term Verification Notice",
            defaults={
                "content": "All 5 departments are active for Semester 7 coursework and placements.",
                "category": Announcement.Category.ACADEMIC,
                "priority": Announcement.Priority.NORMAL,
                "author": admin_user,
                "is_published": True,
            },
        )
        existing_scale_notif_users = set(
            Notification.objects.filter(announcement=ann).values_list("recipient_id", flat=True)
        )
        bulk_notifs = [
            Notification(
                recipient=stu.user,
                announcement=ann,
                title=ann.title,
                message=ann.content,
                notification_type=Notification.NotificationType.ANNOUNCEMENT,
                event_type=Notification.EventType.COLLEGE_ANNOUNCEMENT,
                event_key=f"scale_ann:{ann.pk}:{stu.user_id}",
                link_url="/notifications/",
            )
            for stu in scale_students
            if stu.user_id not in existing_scale_notif_users
        ]
        if bulk_notifs:
            Notification.objects.bulk_create(bulk_notifs, ignore_conflicts=True)

        summary = (
            f"Scale seed completed: {Department.objects.count()} departments, "
            f"{StudentProfile.objects.filter(register_number__startswith='SC26').count()} scale students "
            f"({StudentProfile.objects.count()} total students), "
            f"{FacultyProfile.objects.filter(employee_id__startswith='SC-FAC-').count()} scale faculty "
            f"({FacultyProfile.objects.count()} total faculty), "
            f"{AttendanceRecord.objects.count()} attendance records, "
            f"{StudentMark.objects.count()} exam marks, "
            f"{StudentFeeAccount.objects.count()} fee accounts."
        )
        self.stdout.write(self.style.SUCCESS(summary))

        if options.get("write_file"):
            out_path = Path(settings.BASE_DIR) / ".demo-scale-credentials.local.txt"
            out_path.write_text(
                f"Scale Admin   | scale.admin@campus360.edu   | {scale_password}\n"
                f"Scale Faculty | scale.fac.it1@campus360.edu | {scale_password}\n"
                f"Scale Student | sc26it001@campus360.edu     | {scale_password}\n"
                f"Scale Parent  | scale.parent.it001@campus360.edu | {scale_password}\n",
                encoding="utf-8",
            )
            self.stdout.write(self.style.WARNING(f"Scale credentials written to {out_path} (gitignored)."))
