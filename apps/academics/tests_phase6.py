"""Automated tests for Phase 6 Smart Timetable Generator (OR-Tools CP-SAT), Conflicts, Manual Editing & PDF."""
from datetime import date, time
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from apps.academics.models import AcademicYear, Course, Department, Section, Semester, Subject
from apps.academics.timetable_models import (
    CampusRoom,
    FacultyUnavailability,
    SubjectWeeklyRequirement,
    TimetableConfiguration,
    TimetableEntry,
)
from apps.academics.timetable_services import validate_and_save_manual_entry
from apps.academics.timetable_solver import generate_timetable_with_ortools
from apps.faculty.models import FacultyProfile, FacultySubjectAssignment
from apps.students.models import StudentEnrollment, StudentProfile

User = get_user_model()


class SmartTimetableTests(TestCase):
    """Verify OR-Tools constraint solving, conflict prevention, blocker diagnostics, manual edit guards & PDF."""

    @classmethod
    def setUpTestData(cls):
        cls.password = "Campus360!Phase6TT"
        cls.hod = User.objects.create_user(email="tt.hod@campus360.edu", full_name="TT HOD", role=User.Role.HOD, password=cls.password)
        cls.dept = Department.objects.create(code="IT8", name="IT Timetable", hod=cls.hod)
        cls.ay = AcademicYear.objects.create(label="2026-2027", start_date=date(2026, 7, 1), end_date=date(2027, 5, 31), is_current=True)
        cls.sem = Semester.objects.create(
            academic_year=cls.ay, number=7, name="Sem 7", start_date=date(2026, 7, 15), end_date=date(2026, 12, 20), is_current=True
        )
        cls.course = Course.objects.create(department=cls.dept, code="BT-IT8", name="B.Tech IT")

        cls.fac1_user = User.objects.create_user(email="tt.fac1@campus360.edu", full_name="Prof Alpha", role=User.Role.FACULTY, password=cls.password)
        cls.fac1 = FacultyProfile.objects.create(user=cls.fac1_user, employee_id="FAC-TT-01", department=cls.dept)
        cls.fac2_user = User.objects.create_user(email="tt.fac2@campus360.edu", full_name="Prof Beta", role=User.Role.FACULTY, password=cls.password)
        cls.fac2 = FacultyProfile.objects.create(user=cls.fac2_user, employee_id="FAC-TT-02", department=cls.dept)

        cls.sec_a = Section.objects.create(course=cls.course, semester=cls.sem, name="IT8-A", academic_year=cls.ay, capacity=50)
        cls.sec_b = Section.objects.create(course=cls.course, semester=cls.sem, name="IT8-B", academic_year=cls.ay, capacity=50)

        cls.subj_th = Subject.objects.create(
            department=cls.dept, course=cls.course, code="IT801", name="Distributed Systems",
            semester_number=7, credits=Decimal("4.0"), subject_type=Subject.SubjectType.CORE,
        )
        cls.subj_lab = Subject.objects.create(
            department=cls.dept, course=cls.course, code="IT802L", name="Cloud Systems Lab",
            semester_number=7, credits=Decimal("2.0"), subject_type=Subject.SubjectType.LAB,
        )

        FacultySubjectAssignment.objects.create(faculty=cls.fac1, subject=cls.subj_th, section=cls.sec_a, semester=cls.sem, academic_year=cls.ay)
        FacultySubjectAssignment.objects.create(faculty=cls.fac1, subject=cls.subj_th, section=cls.sec_b, semester=cls.sem, academic_year=cls.ay)
        FacultySubjectAssignment.objects.create(faculty=cls.fac2, subject=cls.subj_lab, section=cls.sec_a, semester=cls.sem, academic_year=cls.ay)

        cls.stu_user = User.objects.create_user(email="tt.stu@campus360.edu", full_name="TT Student", role=User.Role.STUDENT, password=cls.password)
        cls.stu = StudentProfile.objects.create(
            user=cls.stu_user, register_number="23IT801", roll_number="801",
            department=cls.dept, course=cls.course, admission_year=2023, current_semester_number=7,
        )
        StudentEnrollment.objects.create(student=cls.stu, section=cls.sec_a, semester=cls.sem, academic_year=cls.ay)

        cls.room_lh = CampusRoom.objects.create(code="LH-801", name="Lecture Hall 801", room_type=CampusRoom.RoomType.CLASSROOM, department=cls.dept, capacity=60)
        cls.room_lab = CampusRoom.objects.create(code="LAB-801", name="Cloud Lab 801", room_type=CampusRoom.RoomType.LAB, department=cls.dept, capacity=60)

        cls.cfg = TimetableConfiguration.objects.create(
            name="Sem 7 Schedule",
            department=cls.dept,
            semester=cls.sem,
            working_days=[0, 1, 2, 3, 4],
            periods_per_day=5,
            period_duration_minutes=50,
            start_time=time(9, 0),
            break_periods=[3],
        )

    def test_ortools_conflict_free_generation_unavailability_breaks_and_labs(self):
        SubjectWeeklyRequirement.objects.update_or_create(
            section=self.sec_a, subject=self.subj_th, semester=self.sem,
            defaults={"weekly_hours": 4, "requires_lab": False},
        )
        SubjectWeeklyRequirement.objects.update_or_create(
            section=self.sec_b, subject=self.subj_th, semester=self.sem,
            defaults={"weekly_hours": 4, "requires_lab": False},
        )
        SubjectWeeklyRequirement.objects.update_or_create(
            section=self.sec_a, subject=self.subj_lab, semester=self.sem,
            defaults={"weekly_hours": 2, "requires_lab": True},
        )
        FacultyUnavailability.objects.create(faculty=self.fac1, day_of_week=0, period_number=1, reason="Meeting")

        result = generate_timetable_with_ortools(configuration=self.cfg, sections=[self.sec_a, self.sec_b], actor=self.hod)
        self.assertTrue(result["success"], result["blockers"])
        self.assertEqual(result["created_count"], 10)  # 4 + 4 + 2

        entries = list(TimetableEntry.objects.filter(semester=self.sem))
        # No classes scheduled during break period 3
        self.assertFalse(any(e.period_number == 3 for e in entries))
        # Faculty unavailability (Mon P1) respected for fac1
        self.assertFalse(any(e.faculty_id == self.fac1.pk and e.day_of_week == 0 and e.period_number == 1 for e in entries))
        # Lab subject scheduled ONLY in LAB room
        for e in entries:
            if e.subject_id == self.subj_lab.pk:
                self.assertEqual(e.room.room_type, CampusRoom.RoomType.LAB)
            else:
                self.assertEqual(e.room.room_type, CampusRoom.RoomType.CLASSROOM)

        # No faculty double-booking across sections, no room double-booking
        fac_slots = [(e.faculty_id, e.day_of_week, e.period_number) for e in entries]
        room_slots = [(e.room_id, e.day_of_week, e.period_number) for e in entries]
        sec_slots = [(e.section_id, e.day_of_week, e.period_number) for e in entries]
        self.assertEqual(len(fac_slots), len(set(fac_slots)))
        self.assertEqual(len(room_slots), len(set(room_slots)))
        self.assertEqual(len(sec_slots), len(set(sec_slots)))

        # Weekly UI + PDF export + Student 403 check on generator
        self.client.force_login(self.stu_user)
        tt_page = self.client.get(reverse("academics:timetable"))
        self.assertEqual(tt_page.status_code, 200)
        self.assertContains(tt_page, "IT801")
        pdf_resp = self.client.get(reverse("academics:timetable_pdf"))
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.content.startswith(b"%PDF"))
        self.assertEqual(self.client.post(reverse("academics:timetable_generate"), {"config_id": self.cfg.pk}).status_code, 403)

    def test_infeasible_schedule_blocker_diagnostics_and_manual_guards(self):
        # 1. Impossible weekly hours (> non-break capacity 5 days * 4 periods = 20)
        SubjectWeeklyRequirement.objects.update_or_create(
            section=self.sec_a, subject=self.subj_th, semester=self.sem,
            defaults={"weekly_hours": 25, "requires_lab": False},
        )
        res_overflow = generate_timetable_with_ortools(configuration=self.cfg, sections=[self.sec_a], actor=self.hod)
        self.assertFalse(res_overflow["success"])
        self.assertTrue(any("exceeding" in b.lower() for b in res_overflow["blockers"]))

        # Reset to 2 hrs, deactivate LAB room -> lab allocation blocker
        SubjectWeeklyRequirement.objects.update_or_create(
            section=self.sec_a, subject=self.subj_th, semester=self.sem,
            defaults={"weekly_hours": 2, "requires_lab": False},
        )
        SubjectWeeklyRequirement.objects.update_or_create(
            section=self.sec_a, subject=self.subj_lab, semester=self.sem,
            defaults={"weekly_hours": 2, "requires_lab": True},
        )
        self.room_lab.is_active = False
        self.room_lab.save()
        res_nolab = generate_timetable_with_ortools(configuration=self.cfg, sections=[self.sec_a], actor=self.hod)
        self.assertFalse(res_nolab["success"])
        self.assertTrue(any("laboratory" in b.lower() for b in res_nolab["blockers"]))

        # Re-enable lab room and test manual validation guards
        self.room_lab.is_active = True
        self.room_lab.save()

        # Cannot manually schedule on break period 3
        with self.assertRaises(ValidationError):
            validate_and_save_manual_entry(
                configuration=self.cfg, section=self.sec_a, subject=self.subj_th,
                faculty=self.fac1, room=self.room_lh, day_of_week=0, period_number=3, actor=self.hod,
            )

        # Cannot manually schedule Lab subject in Lecture Hall
        with self.assertRaises(ValidationError):
            validate_and_save_manual_entry(
                configuration=self.cfg, section=self.sec_a, subject=self.subj_lab,
                faculty=self.fac2, room=self.room_lh, day_of_week=0, period_number=2, actor=self.hod,
            )

        # Valid manual slot then test double-booking rejection for Section B with same faculty & slot
        validate_and_save_manual_entry(
            configuration=self.cfg, section=self.sec_a, subject=self.subj_th,
            faculty=self.fac1, room=self.room_lh, day_of_week=1, period_number=1, actor=self.hod,
        )
        with self.assertRaises(ValidationError):
            validate_and_save_manual_entry(
                configuration=self.cfg, section=self.sec_b, subject=self.subj_th,
                faculty=self.fac1, room=self.room_lh, day_of_week=1, period_number=1, actor=self.hod,
            )
