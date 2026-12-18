"""Automated tests for Phase 7 Placement Management, Smart Eligibility Engine, Analytics & Permissions."""
from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.academics.models import AcademicYear, Course, Department, Section, Semester, Subject
from apps.examinations.grading import ensure_default_grading_scheme
from apps.examinations.models import Examination
from apps.examinations.services import save_exam_marks, transition_exam_status
from apps.faculty.models import FacultyProfile
from apps.notifications.models import Notification
from apps.placements.analytics import build_placement_analytics
from apps.placements.eligibility import evaluate_student_eligibility
from apps.placements.models import (
    Company,
    PlacementApplication,
    PlacementDrive,
    StudentPlacementProfile,
)
from apps.placements.services import apply_to_placement_drive, update_placement_application_stage
from apps.students.models import StudentEnrollment, StudentProfile

User = get_user_model()
VALID_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


class PlacementEligibilityAndAnalyticsTests(TestCase):
    """Verify Smart Eligibility Engine (no missing-data pass), drive flow, analytics & RBAC."""

    @classmethod
    def setUpTestData(cls):
        cls.password = "Campus360!Phase7Plc"
        cls.officer = User.objects.create_user(
            email="plc.officer@campus360.edu", full_name="Placement Officer", role=User.Role.PLACEMENT_OFFICER, password=cls.password
        )
        cls.hod_it = User.objects.create_user(email="plc.hod@campus360.edu", full_name="HOD IT", role=User.Role.HOD, password=cls.password)
        cls.dept_it = Department.objects.create(code="IT12", name="IT Placements", hod=cls.hod_it)
        cls.dept_ece = Department.objects.create(code="EC12", name="ECE Placements")

        cls.ay = AcademicYear.objects.create(label="2026-2027", start_date=date(2026, 7, 1), end_date=date(2027, 5, 31), is_current=True)
        cls.sem = Semester.objects.create(
            academic_year=cls.ay, number=7, name="Sem 7", start_date=date(2026, 7, 15), end_date=date(2026, 12, 20), is_current=True
        )
        cls.course_it = Course.objects.create(department=cls.dept_it, code="BT-IT12", name="B.Tech IT")
        cls.course_ece = Course.objects.create(department=cls.dept_ece, code="BT-EC12", name="B.Tech ECE")
        cls.sec_it = Section.objects.create(course=cls.course_it, semester=cls.sem, name="IT12-A", academic_year=cls.ay)
        cls.fac_user = User.objects.create_user(email="plc.fac@campus360.edu", full_name="Prof", role=User.Role.FACULTY, password=cls.password)
        cls.fac = FacultyProfile.objects.create(user=cls.fac_user, employee_id="FAC-PLC-01", department=cls.dept_it)
        cls.subj = Subject.objects.create(department=cls.dept_it, course=cls.course_it, code="IT1201", name="Sys Design", semester_number=7, credits=Decimal("4.0"))

        ensure_default_grading_scheme()

        # Student 1: Complete profile, published CGPA 9.0 (0 arrears)
        cls.stu_ok_user = User.objects.create_user(email="plc.stu1@campus360.edu", full_name="Eligible Stu", role=User.Role.STUDENT, password=cls.password)
        cls.stu_ok = StudentProfile.objects.create(
            user=cls.stu_ok_user, register_number="23IT121", roll_number="121",
            department=cls.dept_it, course=cls.course_it, admission_year=2023, current_semester_number=7,
        )
        StudentEnrollment.objects.create(student=cls.stu_ok, section=cls.sec_it, semester=cls.sem, academic_year=cls.ay)
        prof_ok = StudentPlacementProfile.objects.create(
            student=cls.stu_ok, skills_csv="Python, Django, SQL", is_registered=True, resume_filename="stu1.pdf"
        )
        prof_ok.resume.save("stu1.pdf", SimpleUploadedFile("stu1.pdf", VALID_PDF), save=True)

        # Student 2: Complete profile, published failing result (0.0 GP -> 1 arrear, CGPA < 7.0)
        cls.stu_fail_user = User.objects.create_user(email="plc.stu2@campus360.edu", full_name="Arrear Stu", role=User.Role.STUDENT, password=cls.password)
        cls.stu_fail = StudentProfile.objects.create(
            user=cls.stu_fail_user, register_number="23IT122", roll_number="122",
            department=cls.dept_it, course=cls.course_it, admission_year=2023, current_semester_number=7,
        )
        StudentEnrollment.objects.create(student=cls.stu_fail, section=cls.sec_it, semester=cls.sem, academic_year=cls.ay)
        prof_fail = StudentPlacementProfile.objects.create(
            student=cls.stu_fail, skills_csv="Python", is_registered=True, resume_filename="stu2.pdf"
        )
        prof_fail.resume.save("stu2.pdf", SimpleUploadedFile("stu2.pdf", VALID_PDF), save=True)

        # Student 3: NO published semester exam results & no resume -> MUST be INCOMPLETE_PROFILE!
        cls.stu_inc_user = User.objects.create_user(email="plc.stu3@campus360.edu", full_name="Incomplete Stu", role=User.Role.STUDENT, password=cls.password)
        cls.stu_inc = StudentProfile.objects.create(
            user=cls.stu_inc_user, register_number="23IT123", roll_number="123",
            department=cls.dept_it, course=cls.course_it, admission_year=2023, current_semester_number=7,
        )
        StudentEnrollment.objects.create(student=cls.stu_inc, section=cls.sec_it, semester=cls.sem, academic_year=cls.ay)

        # Publish Semester Exam for stu_ok (85% -> GP 9.0, pass) & stu_fail (25% -> F, 1 arrear)
        ex = Examination.objects.create(
            department=cls.dept_it, academic_year=cls.ay, semester=cls.sem, course=cls.course_it,
            section=cls.sec_it, subject=cls.subj, faculty=cls.fac, title="Sem 7 Final",
            exam_type=Examination.ExamType.SEMESTER, exam_date=date(2026, 11, 10),
            max_marks=Decimal("100.00"), passing_marks=Decimal("40.00"), created_by=cls.fac_user,
        )
        save_exam_marks(
            exam=ex,
            marks_payload={
                cls.stu_ok.pk: {"marks_obtained": "85.00"},
                cls.stu_fail.pk: {"marks_obtained": "25.00"},
            },
            actor=cls.fac_user,
        )
        transition_exam_status(exam=ex, target_status=Examination.ResultStatus.SUBMITTED, actor=cls.fac_user)
        transition_exam_status(exam=ex, target_status=Examination.ResultStatus.APPROVED, actor=cls.hod_it)
        transition_exam_status(exam=ex, target_status=Examination.ResultStatus.PUBLISHED, actor=cls.hod_it)

        cls.company = Company.objects.create(name="Apex Cloud Corp", industry="Cloud", created_by=cls.officer)
        cls.drive = PlacementDrive.objects.create(
            company=cls.company,
            job_title="Backend Engineer",
            job_description="Python microservices.",
            salary_package_lpa=Decimal("10.00"),
            job_location="Bengaluru",
            minimum_cgpa=Decimal("7.50"),
            max_active_arrears=0,
            required_skills_csv="Python, Django",
            application_deadline=timezone.now() + timedelta(days=10),
            created_by=cls.officer,
        )
        cls.drive.eligible_departments.set([cls.dept_it])

    def test_smart_eligibility_engine_missing_data_never_passes_and_analytics_accuracy(self):
        # 1. Incomplete student (missing profile + missing published exams) -> INCOMPLETE_PROFILE
        res_inc = evaluate_student_eligibility(self.stu_inc, self.drive)
        self.assertEqual(res_inc["status"], "INCOMPLETE_PROFILE")
        self.assertFalse(res_inc["is_eligible"])
        self.assertTrue(any("published semester examination" in r.lower() for r in res_inc["reasons"]))

        # 2. Student with arrear, low CGPA, and missing Django skill -> NOT_ELIGIBLE with exact reasons
        res_fail = evaluate_student_eligibility(self.stu_fail, self.drive)
        self.assertEqual(res_fail["status"], "NOT_ELIGIBLE")
        self.assertFalse(res_fail["is_eligible"])
        self.assertTrue(any("cgpa" in r.lower() for r in res_fail["reasons"]))
        self.assertTrue(any("arrears" in r.lower() for r in res_fail["reasons"]))
        self.assertTrue(any("django" in r.lower() for r in res_fail["reasons"]))

        with self.assertRaises(ValidationError):
            apply_to_placement_drive(student=self.stu_fail, drive=self.drive, actor=self.stu_fail_user)

        # 3. Eligible student -> ELIGIBLE -> applies -> shortlisted -> interview -> SELECTED -> Analytics verified
        res_ok = evaluate_student_eligibility(self.stu_ok, self.drive)
        self.assertEqual(res_ok["status"], "ELIGIBLE")
        self.assertTrue(res_ok["is_eligible"])

        app = apply_to_placement_drive(student=self.stu_ok, drive=self.drive, actor=self.stu_ok_user)
        update_placement_application_stage(
            application=app,
            status_val=PlacementApplication.Status.INTERVIEW_SCHEDULED,
            current_round="Technical Interview",
            interview_at=timezone.now() + timedelta(days=2),
            interview_venue="Room 101",
            actor=self.officer,
        )
        update_placement_application_stage(
            application=app,
            status_val=PlacementApplication.Status.SELECTED,
            offered_package_lpa=Decimal("11.00"),
            actor=self.officer,
        )
        self.assertTrue(Notification.objects.filter(recipient=self.stu_ok_user).exists())

        stats = build_placement_analytics()
        self.assertEqual(stats["total_companies"], 1)
        self.assertEqual(stats["registered_candidates"], 2)  # stu_ok & stu_fail have StudentPlacementProfile
        self.assertEqual(stats["eligible_candidates"], 1)    # only stu_ok
        self.assertEqual(stats["students_placed"], 1)
        self.assertEqual(stats["placement_percentage"], Decimal("50.00"))
        self.assertEqual(stats["average_salary_lpa"], Decimal("11.00"))

    def test_placement_permissions_private_resume_and_pdf_reports(self):
        # Cross-student cannot download stu_ok's private resume (403)
        self.client.force_login(self.stu_fail_user)
        self.assertEqual(
            self.client.get(reverse("placements:resume_download", kwargs={"student_id": self.stu_ok.pk})).status_code,
            403,
        )
        # Student forbidden from Officer dashboard, company create, and PDF placement reports
        self.assertEqual(self.client.get(reverse("placements:officer_dashboard")).status_code, 403)
        self.assertEqual(self.client.get(reverse("placements:companies")).status_code, 403)
        self.assertEqual(self.client.get(reverse("placements:export_report", kwargs={"fmt": "pdf"})).status_code, 403)

        # Placement Officer accesses dashboard, resume download & exports PDF/CSV reports
        self.client.force_login(self.officer)
        self.assertEqual(self.client.get(reverse("placements:officer_dashboard")).status_code, 200)
        res_dl = self.client.get(reverse("placements:resume_download", kwargs={"student_id": self.stu_ok.pk}))
        self.assertEqual(res_dl.status_code, 200)
        self.assertEqual(res_dl["X-Content-Type-Options"], "nosniff")
        pdf = self.client.get(reverse("placements:export_report", kwargs={"fmt": "pdf"}))
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))
