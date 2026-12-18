"""Management command to seed synthetic Campus360 Phase 1 demonstration data."""
import os
import secrets
from datetime import date, time, timedelta
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from apps.academics.models import (
    AcademicEvent,
    AcademicYear,
    CampusRoom,
    Course,
    Department,
    FacultyUnavailability,
    Section,
    Semester,
    Subject,
    SubjectWeeklyRequirement,
    TimetableConfiguration,
    TimetableEntry,
)
from apps.academics.timetable_solver import generate_timetable_with_ortools
from apps.accounts.models import User
from apps.ai_assistant.models import CollegeDocument
from apps.ai_assistant.rag import index_college_document
from apps.assignments.models import Assignment, AssignmentSubmission, StudyMaterial
from apps.assignments.services import evaluate_assignment_submission
from apps.attendance.leave_models import LeaveApplication
from apps.attendance.leave_services import review_leave_application, submit_leave_application
from apps.attendance.models import (
    AttendanceCorrectionRequest,
    AttendanceRecord,
    AttendanceSession,
    AttendanceSettings,
)
from apps.attendance.services import save_session_attendance
from apps.complaints.models import Complaint
from apps.complaints.services import assign_complaint, create_complaint_ticket, transition_complaint_status
from apps.fees.models import FeeStructure, FeeTransaction, StudentFeeAccount
from apps.fees.services import assign_fee_account_to_student, process_simulated_payment
from apps.placements.models import Company, PlacementApplication, PlacementDrive, StudentPlacementProfile
from apps.placements.services import apply_to_placement_drive, update_placement_application_stage
from apps.examinations.grading import ensure_default_grading_scheme
from apps.examinations.models import Examination
from apps.examinations.services import save_exam_marks, transition_exam_status
from apps.faculty.models import FacultyProfile, FacultySubjectAssignment
from apps.notifications.models import Announcement
from apps.notifications.services import publish_announcement_notifications
from apps.students.models import ParentProfile, StudentEnrollment, StudentProfile


class Command(BaseCommand):
    help = "Seed synthetic departments, academics, profiles, and demo accounts for all 7 Campus360 roles."

    def add_arguments(self, parser):
        parser.add_argument(
            "--reset-passwords",
            action="store_true",
            help="Regenerate locally generated passwords even for already-existing demo accounts.",
        )
        parser.add_argument(
            "--write-file",
            action="store_true",
            help="Write locally generated demo credentials to .demo-credentials.local.txt (gitignored).",
        )

    @transaction.atomic
    def handle(self, *args, **options):
        reset_passwords = options["reset_passwords"]
        write_file = options["write_file"]
        env_password = os.environ.get("CAMPUS360_DEMO_PASSWORD", "").strip()

        generated_credentials: list[tuple[str, str, str]] = []

        def ensure_user(email: str, full_name: str, role: str, phone: str = "") -> User:
            user, created = User.objects.get_or_create(
                email=email.lower(),
                defaults={
                    "full_name": full_name,
                    "role": role,
                    "phone_number": phone,
                    "is_active": True,
                    "is_staff": role == User.Role.SUPER_ADMIN,
                    "is_superuser": role == User.Role.SUPER_ADMIN,
                },
            )
            if not created:
                user.full_name = full_name
                user.role = role
                user.phone_number = phone
                user.is_active = True
                if role == User.Role.SUPER_ADMIN:
                    user.is_staff = True
                    user.is_superuser = True

            if created or reset_passwords:
                raw_password = env_password if env_password else f"C360!{secrets.token_urlsafe(10)}"
                user.set_password(raw_password)
                user.save()
                generated_credentials.append((user.get_role_display(), user.email, raw_password))
            else:
                user.save()
                generated_credentials.append((user.get_role_display(), user.email, "<unchanged: pass --reset-passwords to rotate>"))
            return user

        # 1. Administrative & Placement Users
        ensure_user("superadmin@campus360.edu", "Dr. Aravind Krishnan", User.Role.SUPER_ADMIN, "+91-9840010001")
        college_admin = ensure_user("admin@campus360.edu", "Meenakshi Sundaram", User.Role.COLLEGE_ADMIN, "+91-9840010002")
        placement_officer = ensure_user("placement@campus360.edu", "Vikramaditya Rao", User.Role.PLACEMENT_OFFICER, "+91-9840010003")

        # 2. HOD Users
        hod_it = ensure_user("hod.it@campus360.edu", "Dr. Kavitha Subramanian", User.Role.HOD, "+91-9840010010")
        hod_cse = ensure_user("hod.cse@campus360.edu", "Dr. Rajeshwar Iyer", User.Role.HOD, "+91-9840010011")

        # 3. Departments
        dept_it, _ = Department.objects.update_or_create(
            code="IT",
            defaults={
                "name": "Information Technology",
                "short_name": "Info Tech",
                "description": "Department of Information Technology & Cloud Systems.",
                "hod": hod_it,
                "established_year": 2004,
                "is_active": True,
            },
        )
        dept_cse, _ = Department.objects.update_or_create(
            code="CSE",
            defaults={
                "name": "Computer Science & Engineering",
                "short_name": "CS & Engg",
                "description": "Department of Computer Science, AI & Distributed Systems.",
                "hod": hod_cse,
                "established_year": 2001,
                "is_active": True,
            },
        )
        dept_ece, _ = Department.objects.update_or_create(
            code="ECE",
            defaults={
                "name": "Electronics & Communication Engineering",
                "short_name": "ECE",
                "description": "Department of Embedded Systems & VLSI.",
                "hod": None,
                "established_year": 2002,
                "is_active": True,
            },
        )

        # 4. Academic Year & Semesters
        acad_year, _ = AcademicYear.objects.update_or_create(
            label="2026-2027",
            defaults={
                "start_date": date(2026, 7, 1),
                "end_date": date(2027, 5, 31),
                "is_current": True,
            },
        )
        sem_7, _ = Semester.objects.update_or_create(
            academic_year=acad_year,
            number=7,
            defaults={
                "name": "Semester 7 (Odd)",
                "term_type": Semester.TermType.ODD,
                "start_date": date(2026, 7, 15),
                "end_date": date(2026, 12, 20),
                "is_current": True,
            },
        )
        sem_5, _ = Semester.objects.update_or_create(
            academic_year=acad_year,
            number=5,
            defaults={
                "name": "Semester 5 (Odd)",
                "term_type": Semester.TermType.ODD,
                "start_date": date(2026, 7, 15),
                "end_date": date(2026, 12, 20),
                "is_current": False,
            },
        )

        sem_3, _ = Semester.objects.update_or_create(
            academic_year=acad_year,
            number=3,
            defaults={
                "name": "Semester 3 (Odd)",
                "term_type": Semester.TermType.ODD,
                "start_date": date(2026, 7, 15),
                "end_date": date(2026, 12, 20),
                "is_current": False,
            },
        )
        sem_1, _ = Semester.objects.update_or_create(
            academic_year=acad_year,
            number=1,
            defaults={
                "name": "Semester 1 (Odd)",
                "term_type": Semester.TermType.ODD,
                "start_date": date(2026, 7, 15),
                "end_date": date(2026, 12, 20),
                "is_current": False,
            },
        )

        # 5. Courses
        course_it, _ = Course.objects.update_or_create(
            code="BTECH-IT",
            defaults={"department": dept_it, "name": "B.Tech Information Technology", "degree_level": Course.DegreeLevel.UG, "duration_years": 4, "total_semesters": 8},
        )
        course_cse, _ = Course.objects.update_or_create(
            code="BTECH-CSE",
            defaults={"department": dept_cse, "name": "B.Tech Computer Science & Engineering", "degree_level": Course.DegreeLevel.UG, "duration_years": 4, "total_semesters": 8},
        )
        course_ece, _ = Course.objects.update_or_create(
            code="BTECH-ECE",
            defaults={"department": dept_ece, "name": "B.Tech Electronics & Communication", "degree_level": Course.DegreeLevel.UG, "duration_years": 4, "total_semesters": 8},
        )

        # 6. Faculty Accounts & Profiles
        fac_it1_user = ensure_user("faculty.it1@campus360.edu", "Prof. Siddharth Nair", User.Role.FACULTY, "+91-9840010020")
        fac_it2_user = ensure_user("faculty.it2@campus360.edu", "Prof. Ananya Deshmukh", User.Role.FACULTY, "+91-9840010021")
        fac_cse1_user = ensure_user("faculty.cse1@campus360.edu", "Prof. Raghavendra Menon", User.Role.FACULTY, "+91-9840010022")

        fac_hod_it, _ = FacultyProfile.objects.update_or_create(
            employee_id="FAC-IT-001",
            defaults={"user": hod_it, "department": dept_it, "designation": "Professor & HOD", "specialization": "Distributed Computing", "qualification": "Ph.D. (IT)", "experience_years": Decimal("14.5"), "availability_status": FacultyProfile.AvailabilityStatus.AVAILABLE, "office_room": "IT-101"},
        )
        fac_it1, _ = FacultyProfile.objects.update_or_create(
            employee_id="FAC-IT-012",
            defaults={"user": fac_it1_user, "department": dept_it, "designation": "Associate Professor", "specialization": "Enterprise Web Architecture", "qualification": "M.Tech, Ph.D.", "experience_years": Decimal("9.0"), "availability_status": FacultyProfile.AvailabilityStatus.IN_CLASS, "office_room": "IT-204"},
        )
        fac_it2, _ = FacultyProfile.objects.update_or_create(
            employee_id="FAC-IT-018",
            defaults={"user": fac_it2_user, "department": dept_it, "designation": "Assistant Professor", "specialization": "Cloud Security", "qualification": "M.E. (CSE)", "experience_years": Decimal("5.5"), "availability_status": FacultyProfile.AvailabilityStatus.AVAILABLE, "office_room": "IT-208"},
        )
        fac_cse1, _ = FacultyProfile.objects.update_or_create(
            employee_id="FAC-CSE-007",
            defaults={"user": fac_cse1_user, "department": dept_cse, "designation": "Associate Professor", "specialization": "Machine Learning", "qualification": "Ph.D. (CS)", "experience_years": Decimal("10.0"), "availability_status": FacultyProfile.AvailabilityStatus.AVAILABLE, "office_room": "CSE-112"},
        )

        # 7. Sections
        sec_ita, _ = Section.objects.update_or_create(
            course=course_it,
            semester=sem_7,
            name="IT-A",
            defaults={"academic_year": acad_year, "batch_label": "2023-2027", "capacity": 60, "class_advisor": fac_it1},
        )
        sec_itb, _ = Section.objects.update_or_create(
            course=course_it,
            semester=sem_7,
            name="IT-B",
            defaults={"academic_year": acad_year, "batch_label": "2023-2027", "capacity": 60, "class_advisor": fac_it2},
        )
        sec_csea, _ = Section.objects.update_or_create(
            course=course_cse,
            semester=sem_7,
            name="CSE-A",
            defaults={"academic_year": acad_year, "batch_label": "2023-2027", "capacity": 60, "class_advisor": fac_cse1},
        )
        sec_ecea, _ = Section.objects.update_or_create(
            course=course_ece,
            semester=sem_5,
            name="ECE-A",
            defaults={"academic_year": acad_year, "batch_label": "2024-2028", "capacity": 60, "class_advisor": None},
        )
        sec_it_jr, _ = Section.objects.update_or_create(
            course=course_it,
            semester=sem_3,
            name="IT-2025",
            defaults={"academic_year": acad_year, "batch_label": "2025-2029", "capacity": 60, "class_advisor": None},
        )
        sec_cse_fy, _ = Section.objects.update_or_create(
            course=course_cse,
            semester=sem_1,
            name="CSE-2026",
            defaults={"academic_year": acad_year, "batch_label": "2026-2030", "capacity": 60, "class_advisor": None},
        )

        # 8. Subjects
        subj_it701, _ = Subject.objects.update_or_create(
            code="IT701",
            defaults={"department": dept_it, "course": course_it, "name": "Enterprise Software Architecture", "semester_number": 7, "credits": Decimal("4.0"), "subject_type": Subject.SubjectType.CORE},
        )
        subj_it702, _ = Subject.objects.update_or_create(
            code="IT702",
            defaults={"department": dept_it, "course": course_it, "name": "Cloud Native Systems", "semester_number": 7, "credits": Decimal("3.0"), "subject_type": Subject.SubjectType.ELECTIVE},
        )
        subj_it703, _ = Subject.objects.update_or_create(
            code="IT703L",
            defaults={"department": dept_it, "course": course_it, "name": "Full-Stack Engineering Lab", "semester_number": 7, "credits": Decimal("2.0"), "subject_type": Subject.SubjectType.LAB},
        )
        subj_cs701, _ = Subject.objects.update_or_create(
            code="CS701",
            defaults={"department": dept_cse, "course": course_cse, "name": "Deep Learning & Neural Networks", "semester_number": 7, "credits": Decimal("4.0"), "subject_type": Subject.SubjectType.CORE},
        )
        subj_ec501, _ = Subject.objects.update_or_create(
            code="EC501",
            defaults={"department": dept_ece, "course": course_ece, "name": "Digital Signal Processing", "semester_number": 5, "credits": Decimal("4.0"), "subject_type": Subject.SubjectType.CORE},
        )

        # 9. Faculty Subject Assignments
        FacultySubjectAssignment.objects.update_or_create(
            faculty=fac_it1, subject=subj_it701, section=sec_ita, semester=sem_7,
            defaults={"academic_year": acad_year, "is_primary": True, "is_active": True},
        )
        FacultySubjectAssignment.objects.update_or_create(
            faculty=fac_hod_it, subject=subj_it702, section=sec_ita, semester=sem_7,
            defaults={"academic_year": acad_year, "is_primary": True, "is_active": True},
        )
        FacultySubjectAssignment.objects.update_or_create(
            faculty=fac_it1, subject=subj_it703, section=sec_ita, semester=sem_7,
            defaults={"academic_year": acad_year, "is_primary": True, "is_active": True},
        )
        FacultySubjectAssignment.objects.update_or_create(
            faculty=fac_it2, subject=subj_it701, section=sec_itb, semester=sem_7,
            defaults={"academic_year": acad_year, "is_primary": True, "is_active": True},
        )
        FacultySubjectAssignment.objects.update_or_create(
            faculty=fac_cse1, subject=subj_cs701, section=sec_csea, semester=sem_7,
            defaults={"academic_year": acad_year, "is_primary": True, "is_active": True},
        )

        # 10. Parents & Students
        parent_it_user = ensure_user("parent.it@campus360.edu", "Suresh Kumar Sharma", User.Role.PARENT, "+91-9840020001")
        parent_cse_user = ensure_user("parent.cse@campus360.edu", "Lakshmi Narayanan", User.Role.PARENT, "+91-9840020002")

        parent_it, _ = ParentProfile.objects.update_or_create(
            user=parent_it_user,
            defaults={"relationship": ParentProfile.Relationship.FATHER, "occupation": "Systems Architect", "emergency_contact": "+91-9840020001"},
        )
        parent_cse, _ = ParentProfile.objects.update_or_create(
            user=parent_cse_user,
            defaults={"relationship": ParentProfile.Relationship.MOTHER, "occupation": "Chartered Accountant", "emergency_contact": "+91-9840020002"},
        )

        students_spec = [
            ("student.ita1@campus360.edu", "Aarav Sharma", "23IT101", "IT01", dept_it, course_it, 2023, 7, sec_ita, sem_7, True, parent_it),
            ("student.ita2@campus360.edu", "Diya Venkatesh", "23IT102", "IT02", dept_it, course_it, 2023, 7, sec_ita, sem_7, True, None),
            ("student.itb1@campus360.edu", "Rohan Kulkarni", "23IT201", "IT51", dept_it, course_it, 2023, 7, sec_itb, sem_7, True, None),
            ("student.cse1@campus360.edu", "Ishaan Narayanan", "23CS101", "CS01", dept_cse, course_cse, 2023, 7, sec_csea, sem_7, True, parent_cse),
            ("student.cse2@campus360.edu", "Neha Verma", "23CS102", "CS02", dept_cse, course_cse, 2023, 7, sec_csea, sem_7, False, None),
            ("student.ece1@campus360.edu", "Karthik Balaji", "24EC101", "EC01", dept_ece, course_ece, 2024, 5, sec_ecea, sem_5, False, None),
            ("student.it25@campus360.edu", "Meera Krishnan", "25IT101", "IT11", dept_it, course_it, 2025, 3, sec_it_jr, sem_3, False, None),
            ("student.cs26@campus360.edu", "Siddharth Joshi", "26CS101", "CS11", dept_cse, course_cse, 2026, 1, sec_cse_fy, sem_1, False, None),
        ]

        for email, name, reg_no, roll_no, dept, course, adm_year, sem_num, section, sem_obj, eligible, parent_obj in students_spec:
            s_user = ensure_user(email, name, User.Role.STUDENT)
            student_prof, _ = StudentProfile.objects.update_or_create(
                register_number=reg_no,
                defaults={
                    "user": s_user,
                    "roll_number": roll_no,
                    "department": dept,
                    "course": course,
                    "admission_year": adm_year,
                    "current_semester_number": sem_num,
                    "is_placement_eligible": eligible,
                    "academic_status": StudentProfile.AcademicStatus.ACTIVE,
                },
            )
            if parent_obj is not None:
                student_prof.parents.add(parent_obj)
            StudentEnrollment.objects.update_or_create(
                student=student_prof,
                semester=sem_obj,
                defaults={
                    "section": section,
                    "academic_year": acad_year,
                    "status": StudentEnrollment.Status.ENROLLED,
                },
            )

        # 11. Phase 2 Announcements & Notifications
        announcements_spec = [
            (
                "Academic Calendar 2026-2027 Odd Semester Commencement",
                "All departments have finalized section enrollments and faculty subject allocations for the 2026-2027 Odd Semester.",
                Announcement.Category.ACADEMIC,
                Announcement.Priority.HIGH,
                college_admin,
                None,
                "",
                True,
            ),
            (
                "IT Department Project Review Schedule",
                "Final-year B.Tech Information Technology students in IT-A and IT-B should confirm their profile details before review allocation.",
                Announcement.Category.ACADEMIC,
                Announcement.Priority.NORMAL,
                hod_it,
                dept_it,
                User.Role.STUDENT,
                False,
            ),
            (
                "CSE Deep Learning Lab Orientation",
                "CSE Semester 7 students are requested to review updated curriculum credits under My Academics.",
                Announcement.Category.GENERAL,
                Announcement.Priority.NORMAL,
                hod_cse,
                dept_cse,
                User.Role.STUDENT,
                False,
            ),
            (
                "Campus Placement Readiness Verification",
                "Placement-eligible students must ensure their institutional phone number and profile metadata are up to date.",
                Announcement.Category.PLACEMENT,
                Announcement.Priority.HIGH,
                placement_officer,
                None,
                User.Role.STUDENT,
                False,
            ),
        ]

        for title, content, cat, prio, author, dept, t_role, pinned in announcements_spec:
            ann, _ = Announcement.objects.update_or_create(
                title=title,
                defaults={
                    "content": content,
                    "category": cat,
                    "priority": prio,
                    "author": author,
                    "department": dept,
                    "target_role": t_role,
                    "is_pinned": pinned,
                    "is_published": True,
                },
            )
            publish_announcement_notifications(ann)

        # 12. Phase 3 Academic Calendar & Holidays
        calendar_spec = [
            ("Odd Semester Instruction Begins", AcademicEvent.EventType.ACADEMIC, date(2026, 7, 15), date(2026, 7, 15), False, None, "First day of classes for Odd Semester 2026-2027."),
            ("Independence Day Holiday", AcademicEvent.EventType.HOLIDAY, date(2026, 8, 15), date(2026, 8, 15), True, None, "National public holiday."),
            ("Mid-Semester Internal Assessments", AcademicEvent.EventType.EXAM, date(2026, 9, 21), date(2026, 9, 26), False, None, "Internal Assessment Cycle 1 across UG programs."),
            ("IT Department Project Symposium", AcademicEvent.EventType.EVENT, date(2026, 10, 14), date(2026, 10, 15), False, dept_it, "Annual final-year IT project review showcase."),
        ]
        for title, ev_type, s_dt, e_dt, is_hol, dept_obj, desc in calendar_spec:
            AcademicEvent.objects.update_or_create(
                title=title,
                academic_year=acad_year,
                defaults={
                    "semester": sem_7,
                    "department": dept_obj,
                    "event_type": ev_type,
                    "start_date": s_dt,
                    "end_date": e_dt,
                    "is_holiday": is_hol,
                    "description": desc,
                },
            )

        # 13. Phase 4 Smart Attendance Configuration & Synthetic Sessions
        AttendanceSettings.objects.update_or_create(
            department=None,
            defaults={
                "minimum_percentage": Decimal("75.00"),
                "warning_buffer_percentage": Decimal("5.00"),
                "consecutive_absence_threshold": 3,
                "on_duty_treatment": AttendanceSettings.OnDutyTreatment.COUNT_AS_ATTENDED,
            },
        )

        stu_ita1 = StudentProfile.objects.get(register_number="23IT101")
        stu_ita2 = StudentProfile.objects.get(register_number="23IT102")
        stu_cse1 = StudentProfile.objects.get(register_number="23CS101")
        stu_cse2 = StudentProfile.objects.get(register_number="23CS102")

        P = AttendanceRecord.Status.PRESENT
        A = AttendanceRecord.Status.ABSENT
        OD = AttendanceRecord.Status.ON_DUTY

        today = date.today()
        recent_days = [today - timedelta(days=d) for d in range(18, 0, -1)]
        # Seed IT701 (12 sessions): Aarav (23IT101) = 10P + 1OD = 11/12 (91.67%), Diya (23IT102) = 8P/12 (66.67% -> shortage)
        it701_patterns = [
            (recent_days[0], 1, P, P),
            (recent_days[2], 1, P, P),
            (recent_days[3], 2, P, A),
            (recent_days[5], 1, OD, P),
            (recent_days[7], 1, P, P),
            (recent_days[8], 2, A, P),
            (recent_days[10], 1, P, P),
            (recent_days[11], 1, P, P),
            (recent_days[13], 2, P, A),
            (recent_days[15], 1, P, A),
            (recent_days[16], 1, P, A),
            (recent_days[17], 2, P, P),
        ]
        for s_dt, period_no, st_a, st_b in it701_patterns:
            session_obj, _ = AttendanceSession.objects.get_or_create(
                section=sec_ita,
                subject=subj_it701,
                date=s_dt,
                period_number=period_no,
                defaults={
                    "department": dept_it,
                    "academic_year": acad_year,
                    "semester": sem_7,
                    "faculty": fac_it1,
                    "created_by": fac_it1_user,
                    "topic": f"Enterprise Architecture Unit {(period_no % 4) + 1}",
                },
            )
            save_session_attendance(
                session=session_obj,
                status_by_student_id={stu_ita1.pk: st_a, stu_ita2.pk: st_b},
                remarks_by_student_id={
                    stu_ita1.pk: "Symposium duty approved" if st_a == OD else "",
                    stu_ita2.pk: "",
                },
                actor=fac_it1_user,
                finalize=True,
            )

        # Seed IT702 (8 sessions): Aarav = 6/8 (75.00% -> approaching shortage), Diya = 5/8 (62.50%)
        it702_patterns = [
            (recent_days[1], 3, P, P),
            (recent_days[4], 3, P, A),
            (recent_days[6], 4, A, P),
            (recent_days[9], 3, P, P),
            (recent_days[12], 3, P, A),
            (recent_days[14], 4, A, P),
            (recent_days[16], 3, P, A),
            (recent_days[17], 4, P, P),
        ]
        for s_dt, period_no, st_a, st_b in it702_patterns:
            session_obj, _ = AttendanceSession.objects.get_or_create(
                section=sec_ita,
                subject=subj_it702,
                date=s_dt,
                period_number=period_no,
                defaults={
                    "department": dept_it,
                    "academic_year": acad_year,
                    "semester": sem_7,
                    "faculty": fac_hod_it,
                    "created_by": hod_it,
                    "topic": "Cloud Native Container Orchestration",
                },
            )
            save_session_attendance(
                session=session_obj,
                status_by_student_id={stu_ita1.pk: st_a, stu_ita2.pk: st_b},
                actor=hod_it,
                finalize=True,
            )

        # Seed CS701 (6 sessions) for CSE-A
        for idx, offset in enumerate([12, 10, 8, 5, 3, 1]):
            cs_dt = today - timedelta(days=offset)
            session_obj, _ = AttendanceSession.objects.get_or_create(
                section=sec_csea,
                subject=subj_cs701,
                date=cs_dt,
                period_number=1,
                defaults={
                    "department": dept_cse,
                    "academic_year": acad_year,
                    "semester": sem_7,
                    "faculty": fac_cse1,
                    "created_by": fac_cse1_user,
                    "topic": "Deep Learning Backpropagation & Regularization",
                },
            )
            save_session_attendance(
                session=session_obj,
                status_by_student_id={
                    stu_cse1.pk: P,
                    stu_cse2.pk: A if idx in {1, 3, 5} else P,
                },
                actor=fac_cse1_user,
                finalize=True,
            )

        # Seed 1 pending AttendanceCorrectionRequest for Diya (23IT102) on an Absent IT701 record
        sample_absent_rec = (
            AttendanceRecord.objects.filter(
                student=stu_ita2,
                session__subject=subj_it701,
                status=A,
            )
            .order_by("-session__date")
            .first()
        )
        if sample_absent_rec is not None:
            AttendanceCorrectionRequest.objects.get_or_create(
                record=sample_absent_rec,
                approval_status=AttendanceCorrectionRequest.ApprovalStatus.PENDING,
                defaults={
                    "requested_by": fac_it1_user,
                    "previous_status": sample_absent_rec.status,
                    "requested_status": OD,
                    "reason": "Student represented IT Department at the inter-college hackathon finals.",
                },
            )

        # 14. Phase 5 Examinations, Configurable Grading, Study Materials & Assignments
        ensure_default_grading_scheme()

        acad_prev, _ = AcademicYear.objects.update_or_create(
            label="2025-2026",
            defaults={
                "start_date": date(2025, 7, 1),
                "end_date": date(2026, 5, 31),
                "is_current": False,
            },
        )
        sem_6, _ = Semester.objects.update_or_create(
            academic_year=acad_prev,
            number=6,
            defaults={
                "name": "Semester 6 (Even)",
                "term_type": Semester.TermType.EVEN,
                "start_date": date(2026, 1, 5),
                "end_date": date(2026, 5, 15),
                "is_current": False,
            },
        )
        subj_it601, _ = Subject.objects.update_or_create(
            code="IT601",
            defaults={
                "department": dept_it,
                "course": course_it,
                "name": "Database Management Systems",
                "semester_number": 6,
                "credits": Decimal("4.0"),
                "subject_type": Subject.SubjectType.CORE,
            },
        )
        subj_it602, _ = Subject.objects.update_or_create(
            code="IT602",
            defaults={
                "department": dept_it,
                "course": course_it,
                "name": "Computer Networks",
                "semester_number": 6,
                "credits": Decimal("3.0"),
                "subject_type": Subject.SubjectType.CORE,
            },
        )

        # Past Semester 6 Published Results (enables SGPA progression & Previous Semester Comparison)
        ex_sem6_1, _ = Examination.objects.get_or_create(
            section=sec_ita,
            subject=subj_it601,
            semester=sem_6,
            title="End-Semester Examination May 2026",
            exam_type=Examination.ExamType.SEMESTER,
            defaults={
                "department": dept_it,
                "academic_year": acad_prev,
                "course": course_it,
                "faculty": fac_it1,
                "exam_date": date(2026, 5, 6),
                "start_time": time(9, 30),
                "end_time": time(12, 30),
                "venue": "Main Exam Hall A",
                "max_marks": Decimal("100.00"),
                "passing_marks": Decimal("40.00"),
                "created_by": college_admin,
            },
        )
        if not ex_sem6_1.marks.exists():
            save_exam_marks(
                exam=ex_sem6_1,
                marks_payload={
                    stu_ita1.pk: {"marks_obtained": "84.00", "is_absent": False},
                    stu_ita2.pk: {"marks_obtained": "62.00", "is_absent": False},
                },
                actor=college_admin,
            )
            transition_exam_status(exam=ex_sem6_1, target_status=Examination.ResultStatus.SUBMITTED, actor=fac_it1_user)
            transition_exam_status(exam=ex_sem6_1, target_status=Examination.ResultStatus.APPROVED, actor=hod_it, review_notes="Verified Sem 6")
            transition_exam_status(exam=ex_sem6_1, target_status=Examination.ResultStatus.PUBLISHED, actor=hod_it)

        ex_sem6_2, _ = Examination.objects.get_or_create(
            section=sec_ita,
            subject=subj_it602,
            semester=sem_6,
            title="End-Semester Examination May 2026",
            exam_type=Examination.ExamType.SEMESTER,
            defaults={
                "department": dept_it,
                "academic_year": acad_prev,
                "course": course_it,
                "faculty": fac_it1,
                "exam_date": date(2026, 5, 10),
                "start_time": time(9, 30),
                "end_time": time(12, 30),
                "venue": "Main Exam Hall A",
                "max_marks": Decimal("100.00"),
                "passing_marks": Decimal("40.00"),
                "created_by": college_admin,
            },
        )
        if not ex_sem6_2.marks.exists():
            save_exam_marks(
                exam=ex_sem6_2,
                marks_payload={
                    stu_ita1.pk: {"marks_obtained": "78.00", "is_absent": False},
                    stu_ita2.pk: {"marks_obtained": "35.00", "is_absent": False, "remarks": "Remedial counseling advised"},
                },
                actor=college_admin,
            )
            transition_exam_status(exam=ex_sem6_2, target_status=Examination.ResultStatus.SUBMITTED, actor=fac_it1_user)
            transition_exam_status(exam=ex_sem6_2, target_status=Examination.ResultStatus.APPROVED, actor=hod_it, review_notes="Verified Sem 6")
            transition_exam_status(exam=ex_sem6_2, target_status=Examination.ResultStatus.PUBLISHED, actor=hod_it)

        # Current Semester 7: Published IT701 Semester + Published Internal 1 + Submitted IT702 (pending HOD approval)
        ex_sem7_1, _ = Examination.objects.get_or_create(
            section=sec_ita,
            subject=subj_it701,
            semester=sem_7,
            title="Continuous Internal Assessment 1",
            exam_type=Examination.ExamType.INTERNAL,
            defaults={
                "department": dept_it,
                "academic_year": acad_year,
                "course": course_it,
                "faculty": fac_it1,
                "exam_date": date(2026, 9, 22),
                "start_time": time(10, 0),
                "end_time": time(11, 30),
                "venue": "IT Block 204",
                "max_marks": Decimal("50.00"),
                "passing_marks": Decimal("20.00"),
                "created_by": fac_it1_user,
            },
        )
        if not ex_sem7_1.marks.exists():
            save_exam_marks(
                exam=ex_sem7_1,
                marks_payload={
                    stu_ita1.pk: {"marks_obtained": "46.00", "is_absent": False, "remarks": "Excellent architecture diagram"},
                    stu_ita2.pk: {"marks_obtained": "28.00", "is_absent": False},
                },
                actor=fac_it1_user,
            )
            transition_exam_status(exam=ex_sem7_1, target_status=Examination.ResultStatus.SUBMITTED, actor=fac_it1_user)
            transition_exam_status(exam=ex_sem7_1, target_status=Examination.ResultStatus.APPROVED, actor=hod_it, review_notes="CIA-1 Approved")
            transition_exam_status(exam=ex_sem7_1, target_status=Examination.ResultStatus.PUBLISHED, actor=fac_it1_user)

        ex_sem7_pub, _ = Examination.objects.get_or_create(
            section=sec_ita,
            subject=subj_it701,
            semester=sem_7,
            title="Model End-Semester Examination",
            exam_type=Examination.ExamType.SEMESTER,
            defaults={
                "department": dept_it,
                "academic_year": acad_year,
                "course": course_it,
                "faculty": fac_it1,
                "exam_date": date(2026, 11, 18),
                "start_time": time(9, 30),
                "end_time": time(12, 30),
                "venue": "Exam Hall C",
                "max_marks": Decimal("100.00"),
                "passing_marks": Decimal("40.00"),
                "created_by": fac_it1_user,
            },
        )
        if not ex_sem7_pub.marks.exists():
            save_exam_marks(
                exam=ex_sem7_pub,
                marks_payload={
                    stu_ita1.pk: {"marks_obtained": "92.00", "is_absent": False},
                    stu_ita2.pk: {"marks_obtained": "54.00", "is_absent": False},
                },
                actor=fac_it1_user,
            )
            transition_exam_status(exam=ex_sem7_pub, target_status=Examination.ResultStatus.SUBMITTED, actor=fac_it1_user)
            transition_exam_status(exam=ex_sem7_pub, target_status=Examination.ResultStatus.APPROVED, actor=hod_it)
            transition_exam_status(exam=ex_sem7_pub, target_status=Examination.ResultStatus.PUBLISHED, actor=hod_it)

        ex_sem7_sub, _ = Examination.objects.get_or_create(
            section=sec_ita,
            subject=subj_it702,
            semester=sem_7,
            title="Continuous Internal Assessment 1",
            exam_type=Examination.ExamType.INTERNAL,
            defaults={
                "department": dept_it,
                "academic_year": acad_year,
                "course": course_it,
                "faculty": fac_hod_it,
                "exam_date": date(2026, 9, 24),
                "start_time": time(10, 0),
                "end_time": time(11, 30),
                "venue": "IT Block 205",
                "max_marks": Decimal("50.00"),
                "passing_marks": Decimal("20.00"),
                "created_by": fac_it1_user,
            },
        )
        if not ex_sem7_sub.marks.exists():
            save_exam_marks(
                exam=ex_sem7_sub,
                marks_payload={
                    stu_ita1.pk: {"marks_obtained": "41.00", "is_absent": False},
                    stu_ita2.pk: {"marks_obtained": "31.00", "is_absent": False},
                },
                actor=hod_it,
            )
            transition_exam_status(exam=ex_sem7_sub, target_status=Examination.ResultStatus.SUBMITTED, actor=hod_it)

        # Study Material (Private Storage)
        sample_pdf = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"
        mat, mat_created = StudyMaterial.objects.get_or_create(
            subject=subj_it701,
            title="Unit 1 — Clean Modular Architecture & CQRS Notes",
            defaults={
                "department": dept_it,
                "semester": sem_7,
                "section": sec_ita,
                "uploaded_by": fac_it1_user,
                "description": "Comprehensive lecture notes covering layered services and domain isolation.",
                "material_type": StudyMaterial.MaterialType.LECTURE_NOTES,
                "original_filename": "IT701_Unit1_Architecture.pdf",
                "file_size": len(sample_pdf),
                "content_type": "application/pdf",
                "is_published": True,
            },
        )
        if mat_created:
            mat.file.save("IT701_Unit1_Architecture.pdf", ContentFile(sample_pdf), save=True)

        # Assignment & Evaluated Submission
        assign1, _ = Assignment.objects.get_or_create(
            section=sec_ita,
            subject=subj_it701,
            title="Microservices Saga Pattern Case Study",
            defaults={
                "department": dept_it,
                "academic_year": acad_year,
                "semester": sem_7,
                "faculty": fac_it1,
                "created_by": fac_it1_user,
                "description": "Design an orchestration vs choreography saga workflow with compensating transactions.",
                "max_marks": Decimal("20.00"),
                "due_at": timezone.now() + timedelta(days=7),
                "allow_late_submission": True,
                "is_published": True,
            },
        )
        sub1, sub1_created = AssignmentSubmission.objects.get_or_create(
            assignment=assign1,
            student=stu_ita1,
            defaults={
                "original_filename": "23IT101_Saga_CaseStudy.pdf",
                "file_size": len(sample_pdf),
                "content_type": "application/pdf",
                "submission_notes": "Submitted orchestration state diagram and failure recovery sequence.",
                "is_late": False,
                "status": AssignmentSubmission.Status.SUBMITTED,
            },
        )
        if sub1_created:
            sub1.file.save("23IT101_Saga_CaseStudy.pdf", ContentFile(sample_pdf), save=True)
            evaluate_assignment_submission(
                submission=sub1,
                marks_obtained=Decimal("18.50"),
                eval_status=AssignmentSubmission.Status.EVALUATED,
                feedback="Strong fault-tolerance analysis and clear compensating action matrix.",
                evaluator=fac_it1_user,
            )

        # 15. Phase 6 Smart Timetable (OR-Tools), Digital Leaves & Campus Complaints
        rooms_spec = [
            ("IT-LH-201", "IT Lecture Hall 201", CampusRoom.RoomType.CLASSROOM, dept_it, 65, "IT Block", "2nd Floor"),
            ("IT-LH-202", "IT Lecture Hall 202", CampusRoom.RoomType.CLASSROOM, dept_it, 65, "IT Block", "2nd Floor"),
            ("IT-LAB-01", "Enterprise Systems Lab 1", CampusRoom.RoomType.LAB, dept_it, 65, "IT Block", "1st Floor"),
            ("CS-LH-101", "CSE Lecture Hall 101", CampusRoom.RoomType.CLASSROOM, dept_cse, 65, "CSE Block", "1st Floor"),
        ]
        for code, name, rtype, dept_obj, cap, bldg, flr in rooms_spec:
            CampusRoom.objects.update_or_create(
                code=code,
                defaults={
                    "name": name,
                    "room_type": rtype,
                    "department": dept_obj,
                    "capacity": cap,
                    "building": bldg,
                    "floor": flr,
                    "is_active": True,
                },
            )

        tt_cfg, _ = TimetableConfiguration.objects.get_or_create(
            semester=sem_7,
            department=None,
            defaults={
                "name": "Sem 7 Standard Academic Schedule",
                "working_days": [0, 1, 2, 3, 4],
                "periods_per_day": 7,
                "period_duration_minutes": 50,
                "break_duration_minutes": 30,
                "start_time": time(9, 0),
                "break_periods": [4],
                "is_active": True,
            },
        )
        SubjectWeeklyRequirement.objects.update_or_create(
            section=sec_ita, subject=subj_it701, semester=sem_7,
            defaults={"weekly_hours": 4, "requires_lab": False, "consecutive_periods": 1},
        )
        SubjectWeeklyRequirement.objects.update_or_create(
            section=sec_ita, subject=subj_it702, semester=sem_7,
            defaults={"weekly_hours": 3, "requires_lab": False, "consecutive_periods": 1},
        )
        SubjectWeeklyRequirement.objects.update_or_create(
            section=sec_ita, subject=subj_it703, semester=sem_7,
            defaults={"weekly_hours": 2, "requires_lab": True, "consecutive_periods": 2},
        )
        SubjectWeeklyRequirement.objects.update_or_create(
            section=sec_itb, subject=subj_it701, semester=sem_7,
            defaults={"weekly_hours": 4, "requires_lab": False, "consecutive_periods": 1},
        )
        SubjectWeeklyRequirement.objects.update_or_create(
            section=sec_csea, subject=subj_cs701, semester=sem_7,
            defaults={"weekly_hours": 4, "requires_lab": False, "consecutive_periods": 1},
        )
        FacultyUnavailability.objects.get_or_create(
            faculty=fac_it1,
            day_of_week=0,
            period_number=1,
            defaults={"reason": "Department Quality Assurance Weekly Briefing"},
        )
        if not TimetableEntry.objects.filter(semester=sem_7).exists():
            generate_timetable_with_ortools(
                configuration=tt_cfg,
                sections=[sec_ita, sec_itb, sec_csea],
                actor=college_admin,
                enforce_room_capacity=False,
            )

        # Digital Leave Applications
        if not LeaveApplication.objects.filter(student=stu_ita1).exists():
            lv1 = submit_leave_application(
                student=stu_ita1,
                leave_type=LeaveApplication.LeaveType.ON_DUTY,
                start_date=today + timedelta(days=5),
                end_date=today + timedelta(days=6),
                reason="Attending IEEE National Student Symposium paper presentation.",
                actor=stu_ita1.user,
            )
            review_leave_application(
                leave=lv1,
                action="approve",
                reviewer=fac_it1_user,
                remarks="Advisor verified invitation letter; forwarding to HOD.",
            )
        if not LeaveApplication.objects.filter(student=stu_ita2).exists():
            lv2 = submit_leave_application(
                student=stu_ita2,
                leave_type=LeaveApplication.LeaveType.MEDICAL,
                start_date=today + timedelta(days=10),
                end_date=today + timedelta(days=11),
                reason="Scheduled outpatient dental procedure with rest advisory.",
                actor=stu_ita2.user,
            )
            review_leave_application(leave=lv2, action="approve", reviewer=fac_it1_user, remarks="Verified")
            review_leave_application(leave=lv2, action="approve", reviewer=hod_it, remarks="Medical leave sanctioned.")

        # Campus Complaints
        if not Complaint.objects.exists():
            c1 = create_complaint_ticket(
                submitted_by=stu_ita1.user,
                category=Complaint.Category.CLASSROOM,
                priority=Complaint.Priority.HIGH,
                title="Smart Projector Flickering in IT-LH-201",
                description="HDMI display drops intermittently during Enterprise Architecture lectures.",
                location_detail="IT Block Room 201",
                department=dept_it,
            )
            assign_complaint(complaint=c1, department=dept_it, assigned_to=fac_it1_user, actor=hod_it, comment="Assigned to IT lab coordinator")
            transition_complaint_status(complaint=c1, target_status=Complaint.Status.IN_PROGRESS, actor=fac_it1_user, comment="Replacement HDMI booster ordered")

            c2 = create_complaint_ticket(
                submitted_by=stu_ita2.user,
                category=Complaint.Category.INTERNET,
                priority=Complaint.Priority.MEDIUM,
                title="Lab Wi-Fi Packet Loss on East Bench",
                description="Workstations 12-16 experience high latency during container builds.",
                location_detail="IT-LAB-01",
                department=dept_it,
            )
            assign_complaint(complaint=c2, department=dept_it, assigned_to=fac_it1_user, actor=hod_it)
            transition_complaint_status(complaint=c2, target_status=Complaint.Status.IN_PROGRESS, actor=fac_it1_user)
            transition_complaint_status(complaint=c2, target_status=Complaint.Status.RESOLVED, actor=fac_it1_user, comment="Switched bench uplink to Gigabit port 4.")

        # 16. Phase 7 Fee Management & Training / Placement Cell
        fs_it, _ = FeeStructure.objects.update_or_create(
            course=course_it,
            semester=sem_7,
            defaults={
                "name": "B.Tech IT Semester 7 Fee Schedule (2026-2027)",
                "academic_year": acad_year,
                "department": dept_it,
                "tuition_fee": Decimal("55000.00"),
                "hostel_fee": Decimal("28000.00"),
                "transport_fee": Decimal("9000.00"),
                "examination_fee": Decimal("2500.00"),
                "other_fee": Decimal("1500.00"),
                "due_date": today + timedelta(days=15),
                "allow_installments": True,
                "installment_count": 2,
                "is_active": True,
            },
        )
        acct1 = assign_fee_account_to_student(
            student=stu_ita1,
            fee_structure=fs_it,
            include_hostel=False,
            include_transport=True,
            scholarship_adjustment=Decimal("10000.00"),
            scholarship_notes="Dean's Academic Merit Scholarship",
            actor=college_admin,
        )
        if not acct1.transactions.exists():
            process_simulated_payment(
                account=acct1,
                amount=Decimal("29000.00"),
                payment_mode=FeeTransaction.PaymentMode.SIMULATED_UPI,
                idempotency_key="SEED-ITA1-INST1",
                actor=stu_ita1.user,
                payer_note="Installment 1 via Simulated UPI",
            )
        assign_fee_account_to_student(
            student=stu_ita2,
            fee_structure=fs_it,
            include_hostel=True,
            include_transport=False,
            scholarship_adjustment=Decimal("0.00"),
            actor=college_admin,
        )

        # Placements: Companies, Drives, Student Profiles & Selections
        comp1, _ = Company.objects.update_or_create(
            name="CloudScale Technologies",
            defaults={
                "industry": "Cloud Infrastructure & SaaS",
                "website": "https://cloudscale.example.edu",
                "headquarters": "Bengaluru",
                "description": "Distributed cloud platform and site reliability engineering.",
                "hr_contact_name": "Priya Natarajan",
                "hr_contact_email": "campus.hiring@cloudscale.example.edu",
                "created_by": placement_officer,
                "is_active": True,
            },
        )
        comp2, _ = Company.objects.update_or_create(
            name="FinTech Nova Systems",
            defaults={
                "industry": "Financial Software",
                "website": "https://fintechnova.example.edu",
                "headquarters": "Chennai",
                "description": "Core banking APIs and high-throughput payment ledgers.",
                "hr_contact_name": "Arjun Deshpande",
                "hr_contact_email": "talent@fintechnova.example.edu",
                "created_by": placement_officer,
                "is_active": True,
            },
        )

        drv1, drv1_created = PlacementDrive.objects.get_or_create(
            company=comp1,
            job_title="Software Engineer — Distributed Backend",
            defaults={
                "job_description": "Build resilient Python/Django and microservice backend platforms.",
                "salary_package_lpa": Decimal("12.50"),
                "job_location": "Bengaluru",
                "minimum_cgpa": Decimal("7.50"),
                "max_active_arrears": 0,
                "required_skills_csv": "Python, Django, PostgreSQL",
                "application_deadline": timezone.now() + timedelta(days=20),
                "recruitment_rounds": ["Online Coding", "System Design", "HR Discussion"],
                "created_by": placement_officer,
                "is_active": True,
            },
        )
        if drv1_created:
            drv1.eligible_departments.set([dept_it, dept_cse])

        drv2, drv2_created = PlacementDrive.objects.get_or_create(
            company=comp2,
            job_title="Associate Platform Engineer",
            defaults={
                "job_description": "Work on high-integrity payment reconciliation and compliance services.",
                "salary_package_lpa": Decimal("8.00"),
                "job_location": "Chennai",
                "minimum_cgpa": Decimal("6.50"),
                "max_active_arrears": 0,
                "required_skills_csv": "Python, SQL",
                "application_deadline": timezone.now() + timedelta(days=25),
                "recruitment_rounds": ["Aptitude", "Technical Interview", "HR Round"],
                "created_by": placement_officer,
                "is_active": True,
            },
        )
        if drv2_created:
            drv2.eligible_departments.set([dept_it])

        prof1, prof1_created = StudentPlacementProfile.objects.get_or_create(
            student=stu_ita1,
            defaults={
                "skills_csv": "Python, Django, PostgreSQL, Docker, SQL",
                "preferred_roles": "Backend Software Engineer",
                "resume_filename": "23IT101_Aarav_Resume.pdf",
                "resume_size": len(sample_pdf),
                "resume_content_type": "application/pdf",
                "is_registered": True,
            },
        )
        if prof1_created or not prof1.resume:
            prof1.resume.save("23IT101_Aarav_Resume.pdf", ContentFile(sample_pdf), save=True)

        prof2, _ = StudentPlacementProfile.objects.get_or_create(
            student=stu_ita2,
            defaults={
                "skills_csv": "HTML, CSS, Python",
                "preferred_roles": "Full Stack Developer",
                "is_registered": True,
            },
        )

        if not PlacementApplication.objects.filter(drive=drv1, student=stu_ita1).exists():
            app1 = apply_to_placement_drive(student=stu_ita1, drive=drv1, actor=stu_ita1.user)
            update_placement_application_stage(
                application=app1,
                status_val=PlacementApplication.Status.SELECTED,
                current_round="HR Discussion",
                interview_at=timezone.now() - timedelta(days=2),
                interview_venue="Main Seminar Hall",
                offered_package_lpa=Decimal("12.50"),
                officer_notes="Strong distributed systems & Django architecture round.",
                actor=placement_officer,
            )
        if not PlacementApplication.objects.filter(drive=drv2, student=stu_ita1).exists():
            app2 = apply_to_placement_drive(student=stu_ita1, drive=drv2, actor=stu_ita1.user)
            update_placement_application_stage(
                application=app2,
                status_val=PlacementApplication.Status.INTERVIEW_SCHEDULED,
                current_round="Technical Interview",
                interview_at=timezone.now() + timedelta(days=3),
                interview_venue="Placement Cell Room B",
                actor=placement_officer,
            )

        # 20. Phase 8 Institutional Knowledge Documents for RAG Q&A
        sample_docs = [
            (
                "Academic Regulations & 75% Attendance Policy",
                CollegeDocument.Category.REGULATION,
                None,
                "Institutional UG Academic Regulations 2026.",
                [
                    (
                        1,
                        "Campus360 B.Tech Academic Regulations: Students must maintain a minimum of 75% attendance in each "
                        "subject per semester to be eligible for end-semester university examinations. Medical condonation of up "
                        "to 10% (minimum 65% physical attendance) may be approved by the Principal/HOD on valid medical certificates.",
                    ),
                    (
                        2,
                        "Approved On-Duty (OD) participation in technical symposiums, hackathons, and university sports events "
                        "is counted as attended when verified by the department faculty advisor.",
                    ),
                ],
                "academic_regulations_2026.txt",
            ),
            (
                "Examination Circular & Grading Manual",
                CollegeDocument.Category.EXAM_CIRCULAR,
                None,
                "Official evaluation, passing threshold, and 10-point CGPA circular.",
                [
                    (
                        1,
                        "Examination Passing Rules: The minimum passing mark in internal and end-semester theory examinations is "
                        "40% overall. Grade O is awarded for 90% to 100% (10.0 grade points), Grade A+ for 80% to 89.99% (9.0 points), "
                        "and Grade F indicates Fail with 0.0 points.",
                    ),
                ],
                "exam_grading_circular_2026.txt",
            ),
            (
                "Placement Cell Eligibility Guidelines",
                CollegeDocument.Category.PLACEMENT_GUIDE,
                None,
                "Campus placement eligibility, resume verification, and offer rules.",
                [
                    (
                        1,
                        "Placement Cell Eligibility Guidelines: Final-year candidates registering for campus recruitment drives "
                        "must upload an updated PDF resume, maintain verified technical skills, and satisfy company-specific minimum CGPA "
                        "and zero active arrears criteria unless explicitly relaxed by the recruiter.",
                    ),
                ],
                "placement_guidelines_2026.txt",
            ),
        ]
        for title, category, dept_obj, desc, raw_pages, fname in sample_docs:
            doc_obj, created = CollegeDocument.objects.get_or_create(
                title=title,
                defaults={
                    "category": category,
                    "department": dept_obj,
                    "description": desc,
                    "original_filename": fname,
                    "content_type": "text/plain",
                    "uploaded_by": college_admin,
                    "is_published": True,
                },
            )
            full_text = "\f".join(page_text for _, page_text in raw_pages)
            if created or not doc_obj.file:
                doc_obj.file.save(fname, ContentFile(full_text.encode("utf-8")), save=False)
                doc_obj.file_size_bytes = len(full_text.encode("utf-8"))
                doc_obj.save()
            if not doc_obj.chunks.exists():
                index_college_document(doc_obj, raw_pages=raw_pages)

        lines = [
            "Campus360 Demo Credentials (Locally Generated — Do Not Commit)",
            "=" * 68,
        ]
        for role_label, email, pwd in generated_credentials:
            lines.append(f"{role_label:<20} | {email:<28} | {pwd}")

        report = "\n".join(lines)
        self.stdout.write(self.style.SUCCESS("\nSeeded Campus360 Phase 1 demonstration dataset successfully.\n"))
        self.stdout.write(report)

        if write_file:
            out_path = Path(settings.BASE_DIR) / ".demo-credentials.local.txt"
            out_path.write_text(report + "\n", encoding="utf-8")
            self.stdout.write(self.style.WARNING(f"\nLocal credentials written to {out_path} (gitignored)."))
