"""Phase 3 automated tests for Academic CRUD, Enrollments, Allocations, and Calendar."""
from datetime import date

from django.test import TestCase
from django.urls import reverse

from apps.academics.models import (
    AcademicEvent,
    AcademicYear,
    Course,
    Department,
    Section,
    Semester,
    Subject,
)
from apps.accounts.models import User
from apps.faculty.models import FacultyProfile, FacultySubjectAssignment
from apps.students.models import StudentEnrollment, StudentProfile


class AcademicManagementPhase3Tests(TestCase):
    """Verify Academic Structure CRUD, soft archival, enrollments, allocations, and calendar."""

    @classmethod
    def setUpTestData(cls):
        cls.pw = "Campus360!Phase3#Acad"
        cls.admin = User.objects.create_user(email="a3admin@test.edu", password=cls.pw, full_name="Admin", role=User.Role.COLLEGE_ADMIN)
        cls.hod_it = User.objects.create_user(email="a3hod@test.edu", password=cls.pw, full_name="IT HOD", role=User.Role.HOD)
        cls.student_user = User.objects.create_user(email="a3stu@test.edu", password=cls.pw, full_name="Student", role=User.Role.STUDENT)
        cls.fac_user = User.objects.create_user(email="a3fac@test.edu", password=cls.pw, full_name="Faculty", role=User.Role.FACULTY)

        cls.dept_it = Department.objects.create(code="IT", name="Information Technology", hod=cls.hod_it)
        cls.dept_cse = Department.objects.create(code="CSE", name="Computer Science")
        cls.year = AcademicYear.objects.create(label="2026-2027", start_date=date(2026, 7, 1), end_date=date(2027, 5, 31), is_current=True)
        cls.sem = Semester.objects.create(academic_year=cls.year, number=7, name="Sem 7", start_date=date(2026, 7, 15), end_date=date(2026, 12, 20), is_current=True)
        cls.course_it = Course.objects.create(department=cls.dept_it, code="BTECH-IT", name="B.Tech IT")
        cls.course_cse = Course.objects.create(department=cls.dept_cse, code="BTECH-CSE", name="B.Tech CSE")
        cls.subj_it = Subject.objects.create(department=cls.dept_it, course=cls.course_it, code="IT709", name="Cloud Computing", semester_number=7)
        cls.fac_it = FacultyProfile.objects.create(user=cls.fac_user, employee_id="A3-FAC-1", department=cls.dept_it)
        cls.sec_it = Section.objects.create(course=cls.course_it, academic_year=cls.year, semester=cls.sem, name="IT-A")
        cls.sec_cse = Section.objects.create(course=cls.course_cse, academic_year=cls.year, semester=cls.sem, name="CSE-A")
        cls.stu_it = StudentProfile.objects.create(user=cls.student_user, register_number="23IT601", roll_number="601", department=cls.dept_it, course=cls.course_it, admission_year=2023)

    def test_academic_crud_class_advisor_and_soft_archive(self):
        self.client.force_login(self.student_user)
        self.assertEqual(self.client.get(reverse("academics:department_create")).status_code, 403)

        self.client.force_login(self.admin)
        # Create course & subject & assign class advisor on section
        self.assertRedirects(
            self.client.post(
                reverse("academics:course_create"),
                {"department": str(self.dept_it.pk), "code": "MTECH-IT", "name": "M.Tech IT", "degree_level": "PG", "duration_years": 2, "total_semesters": 4, "is_active": "on"},
            ),
            reverse("academics:overview"),
        )
        mtech = Course.objects.get(code="MTECH-IT")

        # Update section with class advisor
        self.client.post(
            reverse("academics:section_edit", args=[self.sec_it.pk]),
            {"course": str(self.course_it.pk), "academic_year": str(self.year.pk), "semester": str(self.sem.pk), "name": "IT-A", "capacity": 60, "class_advisor": str(self.fac_it.pk), "is_active": "on"},
        )
        self.sec_it.refresh_from_db()
        self.assertEqual(self.sec_it.class_advisor, self.fac_it)

        # Soft archive course
        self.client.post(reverse("academics:course_archive", args=[mtech.pk]))
        mtech.refresh_from_db()
        self.assertTrue(mtech.is_archived)
        self.assertFalse(mtech.is_active)

    def test_enrollment_and_allocation_with_hod_boundary(self):
        # HOD of IT can enroll IT student in IT section, blocked from CSE section (403)
        self.client.force_login(self.hod_it)
        ok = self.client.post(
            reverse("academics:enrollments"),
            {"student": str(self.stu_it.pk), "section": str(self.sec_it.pk), "academic_year": str(self.year.pk), "semester": str(self.sem.pk), "status": "ENROLLED"},
        )
        self.assertRedirects(ok, reverse("academics:enrollments"))
        self.assertTrue(StudentEnrollment.objects.filter(student=self.stu_it, section=self.sec_it).exists())

        blocked = self.client.post(
            reverse("academics:allocations"),
            {"faculty": str(self.fac_it.pk), "subject": str(self.subj_it.pk), "section": str(self.sec_cse.pk), "academic_year": str(self.year.pk), "semester": str(self.sem.pk), "is_primary": "on", "is_active": "on"},
        )
        self.assertEqual(blocked.status_code, 403)

        ok_alloc = self.client.post(
            reverse("academics:allocations"),
            {"faculty": str(self.fac_it.pk), "subject": str(self.subj_it.pk), "section": str(self.sec_it.pk), "academic_year": str(self.year.pk), "semester": str(self.sem.pk), "is_primary": "on", "is_active": "on"},
        )
        self.assertRedirects(ok_alloc, reverse("academics:allocations"))
        self.assertTrue(FacultySubjectAssignment.objects.filter(faculty=self.fac_it, subject=self.subj_it, section=self.sec_it).exists())

    def test_academic_calendar_and_holiday_management(self):
        # Student can view calendar, cannot create events
        self.client.force_login(self.student_user)
        self.assertEqual(self.client.get(reverse("academics:calendar")).status_code, 200)
        self.assertEqual(
            self.client.post(
                reverse("academics:calendar"),
                {"academic_year": str(self.year.pk), "title": "Fake Holiday", "event_type": "HOLIDAY", "start_date": "2026-10-02", "end_date": "2026-10-02"},
            ).status_code,
            403,
        )

        # Admin adds Holiday
        self.client.force_login(self.admin)
        resp = self.client.post(
            reverse("academics:calendar"),
            {"academic_year": str(self.year.pk), "title": "Gandhi Jayanti", "event_type": "HOLIDAY", "start_date": "2026-10-02", "end_date": "2026-10-02", "description": "National Holiday"},
        )
        self.assertRedirects(resp, reverse("academics:calendar"))
        ev = AcademicEvent.objects.get(title="Gandhi Jayanti")
        self.assertTrue(ev.is_holiday)

        cal_holidays = self.client.get(reverse("academics:calendar"), {"holidays": "1"})
        self.assertContains(cal_holidays, "Gandhi Jayanti")
