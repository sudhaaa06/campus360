"""Automated tests for Phase 5 Smart Academic Analytics and privacy boundaries."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.academics.models import AcademicYear, Course, Department, Section, Semester, Subject
from apps.analytics.academic_analytics import build_smart_academic_analytics
from apps.assignments.models import Assignment, AssignmentSubmission
from apps.attendance.models import AttendanceRecord, AttendanceSession
from apps.examinations.grading import ensure_default_grading_scheme
from apps.examinations.models import Examination
from apps.examinations.services import save_exam_marks, transition_exam_status
from apps.faculty.models import FacultyProfile, FacultySubjectAssignment
from apps.students.models import StudentEnrollment, StudentProfile

User = get_user_model()


class SmartAcademicAnalyticsTests(TestCase):
    """Verify multi-semester comparison, attendance-vs-marks correlation, assignment completion & improvement delta."""

    @classmethod
    def setUpTestData(cls):
        cls.password = "Campus360!Analytics5"
        cls.hod = User.objects.create_user(email="an.hod@campus360.edu", full_name="HOD", role=User.Role.HOD, password=cls.password)
        cls.dept = Department.objects.create(code="IT7", name="IT Analytics", hod=cls.hod)
        cls.ay1 = AcademicYear.objects.create(label="2025-2026", start_date=date(2025, 7, 1), end_date=date(2026, 5, 31))
        cls.ay2 = AcademicYear.objects.create(label="2026-2027", start_date=date(2026, 7, 1), end_date=date(2027, 5, 31), is_current=True)
        cls.sem6 = Semester.objects.create(academic_year=cls.ay1, number=6, name="Sem 6", start_date=date(2026, 1, 1), end_date=date(2026, 5, 1))
        cls.sem7 = Semester.objects.create(academic_year=cls.ay2, number=7, name="Sem 7", start_date=date(2026, 7, 1), end_date=date(2026, 12, 1), is_current=True)
        cls.course = Course.objects.create(department=cls.dept, code="BT-IT7", name="B.Tech IT")
        cls.fac_user = User.objects.create_user(email="an.fac@campus360.edu", full_name="Fac", role=User.Role.FACULTY, password=cls.password)
        cls.fac = FacultyProfile.objects.create(user=cls.fac_user, employee_id="FAC-AN-01", department=cls.dept)
        cls.sec = Section.objects.create(course=cls.course, semester=cls.sem7, name="IT7-A", academic_year=cls.ay2)
        cls.subj6 = Subject.objects.create(department=cls.dept, course=cls.course, code="IT600", name="Prev Subj", semester_number=6, credits=Decimal("4.0"))
        cls.subj7 = Subject.objects.create(department=cls.dept, course=cls.course, code="IT700", name="Curr Subj", semester_number=7, credits=Decimal("4.0"))
        FacultySubjectAssignment.objects.create(faculty=cls.fac, subject=cls.subj7, section=cls.sec, semester=cls.sem7, academic_year=cls.ay2)

        cls.stu_user = User.objects.create_user(email="an.stu@campus360.edu", full_name="Stu", role=User.Role.STUDENT, password=cls.password)
        cls.stu = StudentProfile.objects.create(
            user=cls.stu_user, register_number="23IT701", roll_number="701",
            department=cls.dept, course=cls.course, admission_year=2023, current_semester_number=7,
        )
        StudentEnrollment.objects.create(student=cls.stu, section=cls.sec, semester=cls.sem7, academic_year=cls.ay2)
        ensure_default_grading_scheme()

        # Sem 6 published semester exam: 70%
        ex6 = Examination.objects.create(
            department=cls.dept, academic_year=cls.ay1, semester=cls.sem6, course=cls.course,
            section=cls.sec, subject=cls.subj6, faculty=cls.fac, title="Sem 6 Exam",
            exam_type=Examination.ExamType.SEMESTER, exam_date=date(2026, 5, 5),
            max_marks=Decimal("100.00"), passing_marks=Decimal("40.00"), created_by=cls.fac_user,
        )
        save_exam_marks(exam=ex6, marks_payload={cls.stu.pk: {"marks_obtained": "70.00"}}, actor=cls.fac_user)
        transition_exam_status(exam=ex6, target_status=Examination.ResultStatus.SUBMITTED, actor=cls.fac_user)
        transition_exam_status(exam=ex6, target_status=Examination.ResultStatus.APPROVED, actor=cls.hod)
        transition_exam_status(exam=ex6, target_status=Examination.ResultStatus.PUBLISHED, actor=cls.hod)

        # Sem 7 published semester exam: 85% (+15% improvement!)
        ex7 = Examination.objects.create(
            department=cls.dept, academic_year=cls.ay2, semester=cls.sem7, course=cls.course,
            section=cls.sec, subject=cls.subj7, faculty=cls.fac, title="Sem 7 Exam",
            exam_type=Examination.ExamType.SEMESTER, exam_date=date(2026, 11, 5),
            max_marks=Decimal("100.00"), passing_marks=Decimal("40.00"), created_by=cls.fac_user,
        )
        save_exam_marks(exam=ex7, marks_payload={cls.stu.pk: {"marks_obtained": "85.00"}}, actor=cls.fac_user)
        transition_exam_status(exam=ex7, target_status=Examination.ResultStatus.SUBMITTED, actor=cls.fac_user)
        transition_exam_status(exam=ex7, target_status=Examination.ResultStatus.APPROVED, actor=cls.hod)
        transition_exam_status(exam=ex7, target_status=Examination.ResultStatus.PUBLISHED, actor=cls.hod)

        # Unpublished Draft exam (must NEVER leak into student analytics)
        ex_draft = Examination.objects.create(
            department=cls.dept, academic_year=cls.ay2, semester=cls.sem7, course=cls.course,
            section=cls.sec, subject=cls.subj7, faculty=cls.fac, title="Draft Internal",
            exam_type=Examination.ExamType.INTERNAL, exam_date=date(2026, 11, 20),
            max_marks=Decimal("50.00"), passing_marks=Decimal("20.00"), created_by=cls.fac_user,
        )
        save_exam_marks(exam=ex_draft, marks_payload={cls.stu.pk: {"marks_obtained": "10.00"}}, actor=cls.fac_user)

        # Attendance: 1 Present / 2 classes = 50% on subj7
        for i in range(2):
            sess = AttendanceSession.objects.create(
                department=cls.dept, academic_year=cls.ay2, semester=cls.sem7,
                section=cls.sec, subject=cls.subj7, faculty=cls.fac,
                date=date(2026, 9, 1) + timedelta(days=i), period_number=1,
            )
            AttendanceRecord.objects.create(
                session=sess, student=cls.stu,
                status=AttendanceRecord.Status.PRESENT if i == 0 else AttendanceRecord.Status.ABSENT,
            )

        # Assignments: 1 of 2 completed = 50.0%
        a1 = Assignment.objects.create(
            department=cls.dept, academic_year=cls.ay2, semester=cls.sem7,
            section=cls.sec, subject=cls.subj7, faculty=cls.fac, title="A1", description="Desc",
            due_at=timezone.now() + timedelta(days=2), is_published=True,
        )
        Assignment.objects.create(
            department=cls.dept, academic_year=cls.ay2, semester=cls.sem7,
            section=cls.sec, subject=cls.subj7, faculty=cls.fac, title="A2", description="Desc",
            due_at=timezone.now() + timedelta(days=4), is_published=True,
        )
        AssignmentSubmission.objects.create(
            assignment=a1, student=cls.stu, original_filename="a1.pdf", file_size=100
        )

    def test_smart_academic_analytics_metrics_and_endpoints(self):
        smart = build_smart_academic_analytics(self.stu_user)
        self.assertEqual(smart["assignment_completion_pct"], 50.0)
        self.assertEqual(smart["improvement_delta"], 15.0)
        self.assertEqual(smart["improvement_status"], "Improving")
        self.assertEqual(len(smart["semester_comparison"]), 2)
        self.assertEqual(smart["semester_comparison"][0]["avg_pct"], 70.0)
        self.assertEqual(smart["semester_comparison"][1]["avg_pct"], 85.0)

        # Unpublished Draft score (10/50 = 20%) must NOT lower subj7 marks_pct (remains 85.0%)
        subj7_pair = next(x for x in smart["attendance_vs_marks"] if x["label"] == "IT700")
        self.assertEqual(subj7_pair["attendance_pct"], 50.0)
        self.assertEqual(subj7_pair["marks_pct"], 85.0)

        self.client.force_login(self.stu_user)
        page = self.client.get(reverse("analytics:overview"))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Assignment Completion")

        api = APIClient()
        api.force_authenticate(user=self.stu_user)
        api_res = api.get(reverse("analytics_api:summary"))
        self.assertEqual(api_res.status_code, 200)
        self.assertEqual(api_res.data["smart_academic"]["improvement_delta"], 15.0)
