"""Automated tests for Phase 5 Examination, Configurable Grading, GPA/CGPA, Publication Privacy & PDFs."""
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.academics.models import AcademicYear, Course, Department, Section, Semester, Subject
from apps.examinations.grading import (
    calculate_custom_cgpa,
    compute_credit_gpa,
    compute_student_academic_performance,
    ensure_default_grading_scheme,
    evaluate_mark_against_scheme,
)
from apps.examinations.models import (
    Examination,
    GradeScaleBand,
    GradingScheme,
    MarkAuditLog,
    StudentMark,
)
from apps.examinations.services import save_exam_marks, transition_exam_status
from apps.faculty.models import FacultyProfile, FacultySubjectAssignment
from apps.students.models import ParentProfile, StudentEnrollment, StudentProfile

User = get_user_model()


class ExamFixturesMixin:
    @classmethod
    def setUpTestData(cls):
        cls.password = "Campus360!Phase5"
        cls.admin = User.objects.create_user(
            email="ex.admin@campus360.edu",
            full_name="Exam Admin",
            role=User.Role.COLLEGE_ADMIN,
            password=cls.password,
        )
        cls.hod_it = User.objects.create_user(
            email="ex.hod.it@campus360.edu",
            full_name="Exam HOD IT",
            role=User.Role.HOD,
            password=cls.password,
        )
        cls.hod_cse = User.objects.create_user(
            email="ex.hod.cse@campus360.edu",
            full_name="Exam HOD CSE",
            role=User.Role.HOD,
            password=cls.password,
        )
        cls.dept_it = Department.objects.create(code="IT5", name="Information Tech 5", hod=cls.hod_it)
        cls.dept_cse = Department.objects.create(code="CS5", name="Computer Sci 5", hod=cls.hod_cse)

        cls.ay_prev = AcademicYear.objects.create(label="2025-2026", start_date=date(2025, 7, 1), end_date=date(2026, 5, 31))
        cls.ay_curr = AcademicYear.objects.create(
            label="2026-2027", start_date=date(2026, 7, 1), end_date=date(2027, 5, 31), is_current=True
        )
        cls.sem_6 = Semester.objects.create(
            academic_year=cls.ay_prev, number=6, name="Sem 6", term_type=Semester.TermType.EVEN,
            start_date=date(2026, 1, 5), end_date=date(2026, 5, 15),
        )
        cls.sem_7 = Semester.objects.create(
            academic_year=cls.ay_curr, number=7, name="Sem 7", term_type=Semester.TermType.ODD,
            start_date=date(2026, 7, 15), end_date=date(2026, 12, 20), is_current=True,
        )
        cls.course_it = Course.objects.create(department=cls.dept_it, code="BT-IT5", name="B.Tech IT")
        cls.course_cse = Course.objects.create(department=cls.dept_cse, code="BT-CS5", name="B.Tech CSE")

        cls.fac_it_user = User.objects.create_user(
            email="ex.fac.it@campus360.edu", full_name="Prof Exam IT", role=User.Role.FACULTY, password=cls.password
        )
        cls.fac_it = FacultyProfile.objects.create(user=cls.fac_it_user, employee_id="FAC-EX-01", department=cls.dept_it)

        cls.sec_it = Section.objects.create(course=cls.course_it, semester=cls.sem_7, name="IT5-A", academic_year=cls.ay_curr)
        cls.sec_cse = Section.objects.create(course=cls.course_cse, semester=cls.sem_7, name="CS5-A", academic_year=cls.ay_curr)

        cls.subj1 = Subject.objects.create(department=cls.dept_it, course=cls.course_it, code="IT501", name="Distributed Systems", semester_number=7, credits=Decimal("4.0"))
        cls.subj2 = Subject.objects.create(department=cls.dept_it, course=cls.course_it, code="IT502", name="Cloud Architecture", semester_number=7, credits=Decimal("3.0"))
        cls.subj_prev = Subject.objects.create(department=cls.dept_it, course=cls.course_it, code="IT401P", name="DBMS", semester_number=6, credits=Decimal("4.0"))

        FacultySubjectAssignment.objects.create(faculty=cls.fac_it, subject=cls.subj1, section=cls.sec_it, semester=cls.sem_7, academic_year=cls.ay_curr)
        FacultySubjectAssignment.objects.create(faculty=cls.fac_it, subject=cls.subj2, section=cls.sec_it, semester=cls.sem_7, academic_year=cls.ay_curr)

        cls.parent_user = User.objects.create_user(
            email="ex.parent@campus360.edu", full_name="Exam Parent", role=User.Role.PARENT, password=cls.password
        )
        cls.parent = ParentProfile.objects.create(user=cls.parent_user)

        cls.stu1_user = User.objects.create_user(
            email="ex.stu1@campus360.edu", full_name="Stu One", role=User.Role.STUDENT, password=cls.password
        )
        cls.stu1 = StudentProfile.objects.create(
            user=cls.stu1_user, register_number="23IT501", roll_number="501",
            department=cls.dept_it, course=cls.course_it, admission_year=2023, current_semester_number=7,
        )
        cls.stu1.parents.add(cls.parent)
        StudentEnrollment.objects.create(student=cls.stu1, section=cls.sec_it, semester=cls.sem_7, academic_year=cls.ay_curr)

        cls.stu2_user = User.objects.create_user(
            email="ex.stu2@campus360.edu", full_name="Stu Two", role=User.Role.STUDENT, password=cls.password
        )
        cls.stu2 = StudentProfile.objects.create(
            user=cls.stu2_user, register_number="23IT502", roll_number="502",
            department=cls.dept_it, course=cls.course_it, admission_year=2023, current_semester_number=7,
        )
        StudentEnrollment.objects.create(student=cls.stu2, section=cls.sec_it, semester=cls.sem_7, academic_year=cls.ay_curr)

        ensure_default_grading_scheme()


class GradingAndCalculatorTests(ExamFixturesMixin, TestCase):
    """Verify configurable grading schemes, credit-weighted GPA/CGPA, and edge cases."""

    def test_configurable_grading_schemes_10pt_and_custom_4pt(self):
        # Custom 4.0-point department scale for CSE
        cse_scheme = GradingScheme.objects.create(name="CSE 4.0 Scale", department=self.dept_cse, max_grade_point=Decimal("4.00"))
        GradeScaleBand.objects.bulk_create([
            GradeScaleBand(scheme=cse_scheme, letter_grade="A", grade_point=Decimal("4.00"), min_percentage=Decimal("85.00"), max_percentage=Decimal("100.00"), is_pass=True, display_order=1),
            GradeScaleBand(scheme=cse_scheme, letter_grade="B", grade_point=Decimal("3.00"), min_percentage=Decimal("70.00"), max_percentage=Decimal("84.99"), is_pass=True, display_order=2),
            GradeScaleBand(scheme=cse_scheme, letter_grade="F", grade_point=Decimal("0.00"), min_percentage=Decimal("0.00"), max_percentage=Decimal("69.99"), is_pass=False, display_order=3),
        ])
        res = evaluate_mark_against_scheme(
            marks_obtained=Decimal("88.00"), is_absent=False, max_marks=Decimal("100.00"), passing_marks=Decimal("70.00"), scheme=cse_scheme
        )
        self.assertEqual(res["letter_grade"], "A")
        self.assertEqual(res["grade_point"], Decimal("4.00"))
        self.assertTrue(res["is_pass"])

        # Credit-weighted GPA: 4cr * 10 + 3cr * 8 = 64 / 7 = 9.14
        gpa = compute_credit_gpa([
            {"credits": Decimal("4.0"), "grade_point": Decimal("10.00"), "is_pass": True},
            {"credits": Decimal("3.0"), "grade_point": Decimal("8.00"), "is_pass": True},
        ])
        self.assertEqual(gpa["gpa"], Decimal("9.14"))
        self.assertEqual(gpa["total_credits"], Decimal("7.0"))

        # Cumulative CGPA across 2 semesters & zero-credit safe handling
        cgpa = calculate_custom_cgpa([
            {"credits": Decimal("20.0"), "sgpa": Decimal("8.50")},
            {"credits": Decimal("24.0"), "sgpa": Decimal("9.25")},
        ])
        self.assertEqual(cgpa["cgpa"], Decimal("8.91"))
        self.assertEqual(compute_credit_gpa([])["gpa"], Decimal("0.00"))

        # API GPA/CGPA calculator endpoint
        api = APIClient()
        api.force_authenticate(user=self.stu1_user)
        resp = api.post(
            reverse("examinations_api:gpa_calculate"),
            {
                "subjects": [
                    {"credits": 4, "grade_point": 10, "is_pass": True},
                    {"credits": 3, "grade_point": 8, "is_pass": True},
                ],
                "semesters": [
                    {"credits": 20, "sgpa": 8.5},
                    {"credits": 24, "sgpa": 9.25},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data["gpa"], "9.14")
        self.assertEqual(resp.data["cgpa"], "8.91")


class ExamWorkflowPrivacyAndReportTests(ExamFixturesMixin, TestCase):
    """Verify marks validation, workflow RBAC locks, unpublished privacy, bulk CSV, and PDFs."""

    def test_marks_validation_workflow_locks_and_unpublished_privacy(self):
        exam = Examination.objects.create(
            department=self.dept_it,
            academic_year=self.ay_curr,
            semester=self.sem_7,
            course=self.course_it,
            section=self.sec_it,
            subject=self.subj1,
            faculty=self.fac_it,
            title="Internal Test 1",
            exam_type=Examination.ExamType.INTERNAL,
            exam_date=date(2026, 9, 15),
            max_marks=Decimal("50.00"),
            passing_marks=Decimal("20.00"),
            created_by=self.fac_it_user,
        )

        # Out-of-bounds marks (> max_marks) must fail cleanly
        with self.assertRaises(ValidationError):
            save_exam_marks(
                exam=exam,
                marks_payload={self.stu1.pk: {"marks_obtained": "55.00", "is_absent": False}},
                actor=self.fac_it_user,
            )

        # Faculty enters valid draft marks via POST
        self.client.force_login(self.fac_it_user)
        save_resp = self.client.post(
            reverse("examinations:detail", kwargs={"pk": exam.pk}),
            {
                f"marks_{self.stu1.pk}": "45.00",
                f"marks_{self.stu2.pk}": "14.00",
            },
        )
        self.assertEqual(save_resp.status_code, 302)
        self.assertEqual(StudentMark.objects.get(examination=exam, student=self.stu1).letter_grade, "O")
        self.assertFalse(StudentMark.objects.get(examination=exam, student=self.stu2).is_pass)

        # Cannot publish directly without HOD approval
        with self.assertRaises(ValidationError):
            transition_exam_status(exam=exam, target_status=Examination.ResultStatus.PUBLISHED, actor=self.fac_it_user)

        # Faculty submits for approval -> marks locked against faculty edits!
        transition_exam_status(exam=exam, target_status=Examination.ResultStatus.SUBMITTED, actor=self.fac_it_user)
        self.assertEqual(
            self.client.post(
                reverse("examinations:detail", kwargs={"pk": exam.pk}),
                {f"marks_{self.stu1.pk}": "49.00"},
            ).status_code,
            403,
        )

        # Faculty CANNOT approve own results; Cross-dept HOD CANNOT approve
        with self.assertRaises(PermissionDenied):
            transition_exam_status(exam=exam, target_status=Examination.ResultStatus.APPROVED, actor=self.fac_it_user)
        with self.assertRaises(PermissionDenied):
            transition_exam_status(exam=exam, target_status=Examination.ResultStatus.APPROVED, actor=self.hod_cse)

        # Verify unpublished marks stay strictly PRIVATE from Student & Parent
        perf_hidden = compute_student_academic_performance(self.stu1, include_unpublished=False)
        self.assertEqual(len(perf_hidden["all_marks"]), 0)
        api = APIClient()
        api.force_authenticate(user=self.stu1_user)
        self.assertEqual(len(api.get(reverse("examinations_api:mark_list")).data["results"]), 0)

        self.client.force_login(self.stu1_user)
        res_page = self.client.get(reverse("examinations:student_results"))
        self.assertEqual(res_page.status_code, 200)
        self.assertNotContains(res_page, "45.00")

        # Same-department HOD approves, then publishes
        transition_exam_status(exam=exam, target_status=Examination.ResultStatus.APPROVED, actor=self.hod_it)
        transition_exam_status(exam=exam, target_status=Examination.ResultStatus.PUBLISHED, actor=self.hod_it)

        # Now visible to Student & Parent, and PDF marksheet generates cleanly
        self.assertEqual(len(api.get(reverse("examinations_api:mark_list")).data["results"]), 1)
        pdf_resp = self.client.get(reverse("examinations:marksheet_pdf"))
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.content.startswith(b"%PDF"))

        # Parent accesses linked stu1 marksheet OK, unlinked stu2 -> 403
        self.client.force_login(self.parent_user)
        self.assertEqual(
            self.client.get(reverse("examinations:student_marksheet_pdf", kwargs={"student_id": self.stu1.pk})).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(reverse("examinations:student_marksheet_pdf", kwargs={"student_id": self.stu2.pk})).status_code,
            403,
        )

        # HOD dashboard shows pass % (50%) and flags stu2 for academic support + exports PDF
        self.client.force_login(self.hod_it)
        hod_dash = self.client.get(reverse("examinations:hod_dashboard"))
        self.assertEqual(hod_dash.status_code, 200)
        self.assertContains(hod_dash, "23IT502")
        self.assertEqual(self.client.get(reverse("examinations:hod_report_pdf")).status_code, 200)
        self.assertTrue(MarkAuditLog.objects.filter(examination=exam).exists())

    def test_bulk_csv_marks_validation_and_commit(self):
        exam = Examination.objects.create(
            department=self.dept_it, academic_year=self.ay_curr, semester=self.sem_7,
            course=self.course_it, section=self.sec_it, subject=self.subj2, faculty=self.fac_it,
            title="Mid-Term CSV Exam", exam_type=Examination.ExamType.MODEL,
            exam_date=date(2026, 10, 5), max_marks=Decimal("100.00"), passing_marks=Decimal("40.00"),
            created_by=self.fac_it_user,
        )
        self.client.force_login(self.fac_it_user)
        csv_content = "register_number,marks_obtained,is_absent,remarks\n23IT501,88,false,Good\n23IT502,120,false,Too High\n"
        preview_resp = self.client.post(
            reverse("examinations:bulk_csv", kwargs={"pk": exam.pk}),
            {"csv_file": SimpleUploadedFile("marks.csv", csv_content.encode("utf-8"), content_type="text/csv")},
        )
        self.assertEqual(preview_resp.status_code, 200)
        self.assertContains(preview_resp, "out of bounds")
        self.assertContains(preview_resp, "23IT501")

        # Confirm commit valid staged row (stu1 = 88)
        commit_resp = self.client.post(
            reverse("examinations:bulk_csv", kwargs={"pk": exam.pk}),
            {"confirm_commit": "1", "staged_rows": preview_resp.context["staged_json"]},
        )
        self.assertEqual(commit_resp.status_code, 302)
        self.assertEqual(StudentMark.objects.get(examination=exam, student=self.stu1).letter_grade, "A+")
