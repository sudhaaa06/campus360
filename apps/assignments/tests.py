"""Automated tests for Phase 5 Assignments, Study Materials, Private Storage & File Security."""
from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from apps.academics.models import AcademicYear, Course, Department, Section, Semester, Subject
from apps.assignments.models import Assignment, AssignmentSubmission, StudyMaterial
from apps.faculty.models import FacultyProfile, FacultySubjectAssignment
from apps.students.models import ParentProfile, StudentEnrollment, StudentProfile

User = get_user_model()
VALID_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


class AssignmentsSecurityTests(TestCase):
    """Verify private storage, upload validation, deadline enforcement, evaluation, and RBAC file downloads."""

    @classmethod
    def setUpTestData(cls):
        cls.password = "Campus360!Phase5A"
        cls.hod_it = User.objects.create_user(
            email="as.hod@campus360.edu", full_name="HOD IT", role=User.Role.HOD, password=cls.password
        )
        cls.dept_it = Department.objects.create(code="IT6", name="IT Dept", hod=cls.hod_it)
        cls.dept_cse = Department.objects.create(code="CS6", name="CSE Dept")

        cls.ay = AcademicYear.objects.create(label="2026-2027", start_date=date(2026, 7, 1), end_date=date(2027, 5, 31), is_current=True)
        cls.sem = Semester.objects.create(
            academic_year=cls.ay, number=7, name="Sem 7", start_date=date(2026, 7, 15), end_date=date(2026, 12, 20), is_current=True
        )
        cls.course_it = Course.objects.create(department=cls.dept_it, code="BT-IT6", name="B.Tech IT")
        cls.course_cse = Course.objects.create(department=cls.dept_cse, code="BT-CS6", name="B.Tech CSE")

        cls.fac_user = User.objects.create_user(
            email="as.fac@campus360.edu", full_name="Prof Notes", role=User.Role.FACULTY, password=cls.password
        )
        cls.fac = FacultyProfile.objects.create(user=cls.fac_user, employee_id="FAC-AS-01", department=cls.dept_it)

        cls.sec_it = Section.objects.create(course=cls.course_it, semester=cls.sem, name="IT6-A", academic_year=cls.ay)
        cls.sec_cse = Section.objects.create(course=cls.course_cse, semester=cls.sem, name="CS6-A", academic_year=cls.ay)

        cls.subj_it = Subject.objects.create(department=cls.dept_it, course=cls.course_it, code="IT601", name="Software Design", semester_number=7)
        FacultySubjectAssignment.objects.create(faculty=cls.fac, subject=cls.subj_it, section=cls.sec_it, semester=cls.sem, academic_year=cls.ay)

        cls.stu_it_user = User.objects.create_user(email="as.stu1@campus360.edu", full_name="IT Stu", role=User.Role.STUDENT, password=cls.password)
        cls.stu_it = StudentProfile.objects.create(
            user=cls.stu_it_user, register_number="23IT601", roll_number="601",
            department=cls.dept_it, course=cls.course_it, admission_year=2023, current_semester_number=7,
        )
        StudentEnrollment.objects.create(student=cls.stu_it, section=cls.sec_it, semester=cls.sem, academic_year=cls.ay)

        cls.stu_it2_user = User.objects.create_user(email="as.stu2@campus360.edu", full_name="IT Stu2", role=User.Role.STUDENT, password=cls.password)
        cls.stu_it2 = StudentProfile.objects.create(
            user=cls.stu_it2_user, register_number="23IT602", roll_number="602",
            department=cls.dept_it, course=cls.course_it, admission_year=2023, current_semester_number=7,
        )
        StudentEnrollment.objects.create(student=cls.stu_it2, section=cls.sec_it, semester=cls.sem, academic_year=cls.ay)

        cls.stu_cse_user = User.objects.create_user(email="as.stucse@campus360.edu", full_name="CSE Stu", role=User.Role.STUDENT, password=cls.password)
        cls.stu_cse = StudentProfile.objects.create(
            user=cls.stu_cse_user, register_number="23CS601", roll_number="651",
            department=cls.dept_cse, course=cls.course_cse, admission_year=2023, current_semester_number=7,
        )
        StudentEnrollment.objects.create(student=cls.stu_cse, section=cls.sec_cse, semester=cls.sem, academic_year=cls.ay)

        cls.parent_user = User.objects.create_user(email="as.parent@campus360.edu", full_name="Parent", role=User.Role.PARENT, password=cls.password)
        cls.parent = ParentProfile.objects.create(user=cls.parent_user)
        cls.stu_it.parents.add(cls.parent)

    def test_private_storage_and_upload_validation(self):
        self.client.force_login(self.fac_user)
        # Reject dangerous script/executable file & forged PDF
        bad_exe = SimpleUploadedFile("payload.exe", b"MZ...", content_type="application/octet-stream")
        resp_exe = self.client.post(
            reverse("assignments:material_upload"),
            {
                "department": self.dept_it.pk,
                "semester": self.sem.pk,
                "section": self.sec_it.pk,
                "subject": self.subj_it.pk,
                "title": "Blocked Script",
                "material_type": StudyMaterial.MaterialType.LECTURE_NOTES,
                "file": bad_exe,
                "is_published": True,
            },
        )
        self.assertEqual(resp_exe.status_code, 400)

        fake_pdf = SimpleUploadedFile("forged.pdf", b"<script>alert(1)</script>", content_type="application/pdf")
        resp_fake = self.client.post(
            reverse("assignments:material_upload"),
            {
                "department": self.dept_it.pk,
                "semester": self.sem.pk,
                "section": self.sec_it.pk,
                "subject": self.subj_it.pk,
                "title": "Forged PDF",
                "material_type": StudyMaterial.MaterialType.LECTURE_NOTES,
                "file": fake_pdf,
                "is_published": True,
            },
        )
        self.assertEqual(resp_fake.status_code, 400)

        # Valid PDF upload succeeds and stores outside MEDIA_ROOT
        ok_pdf = SimpleUploadedFile("unit1.pdf", VALID_PDF, content_type="application/pdf")
        ok_resp = self.client.post(
            reverse("assignments:material_upload"),
            {
                "department": self.dept_it.pk,
                "semester": self.sem.pk,
                "section": self.sec_it.pk,
                "subject": self.subj_it.pk,
                "title": "Unit 1 Clean Architecture",
                "material_type": StudyMaterial.MaterialType.LECTURE_NOTES,
                "file": ok_pdf,
                "is_published": True,
            },
        )
        self.assertEqual(ok_resp.status_code, 302)
        mat = StudyMaterial.objects.get(title="Unit 1 Clean Architecture")
        self.assertEqual(mat.file.storage.location, str(settings.PRIVATE_STORAGE_ROOT))

        # Enrolled IT student can download; unenrolled CSE student is forbidden (403)
        self.client.force_login(self.stu_it_user)
        dl_ok = self.client.get(reverse("assignments:material_download", kwargs={"pk": mat.pk}))
        self.assertEqual(dl_ok.status_code, 200)
        self.assertEqual(dl_ok["X-Content-Type-Options"], "nosniff")

        self.client.force_login(self.stu_cse_user)
        self.assertEqual(self.client.get(reverse("assignments:material_download", kwargs={"pk": mat.pk})).status_code, 403)

    def test_assignment_submission_evaluation_and_cross_student_download_block(self):
        assign = Assignment.objects.create(
            department=self.dept_it, academic_year=self.ay, semester=self.sem,
            section=self.sec_it, subject=self.subj_it, faculty=self.fac, created_by=self.fac_user,
            title="Design Patterns Report", description="Compare Strategy and Observer.",
            max_marks=Decimal("20.00"), due_at=timezone.now() + timedelta(days=3),
            allow_late_submission=False, is_published=True,
        )

        # Student submits valid PDF
        self.client.force_login(self.stu_it_user)
        sub_resp = self.client.post(
            reverse("assignments:detail", kwargs={"pk": assign.pk}),
            {"file": SimpleUploadedFile("report.pdf", VALID_PDF, content_type="application/pdf"), "submission_notes": "Final"},
        )
        self.assertEqual(sub_resp.status_code, 302)
        submission = AssignmentSubmission.objects.get(assignment=assign, student=self.stu_it)

        # Same-section peer student stu_it2 CANNOT download stu_it's private submission (403)
        self.client.force_login(self.stu_it2_user)
        self.assertEqual(
            self.client.get(reverse("assignments:submission_download", kwargs={"pk": submission.pk})).status_code,
            403,
        )

        # Faculty evaluates submission with out-of-range marks -> ignored with error; valid marks -> saves + feedback
        self.client.force_login(self.fac_user)
        self.client.post(
            reverse("assignments:submission_evaluate", kwargs={"pk": submission.pk}),
            {"marks_obtained": "25.00", "status": "EVALUATED", "feedback": "Over max"},
        )
        submission.refresh_from_db()
        self.assertIsNone(submission.marks_obtained)

        self.client.post(
            reverse("assignments:submission_evaluate", kwargs={"pk": submission.pk}),
            {"marks_obtained": "18.00", "status": "EVALUATED", "feedback": "Clear UML"},
        )
        submission.refresh_from_db()
        self.assertEqual(submission.marks_obtained, Decimal("18.00"))
        self.assertEqual(submission.feedback, "Clear UML")

        # Expired deadline with allow_late_submission=False blocks stu_it2 upload cleanly
        assign.due_at = timezone.now() - timedelta(hours=1)
        assign.save(update_fields=["due_at"])
        self.client.force_login(self.stu_it2_user)
        self.client.post(
            reverse("assignments:detail", kwargs={"pk": assign.pk}),
            {"file": SimpleUploadedFile("late.pdf", VALID_PDF, content_type="application/pdf")},
        )
        self.assertFalse(AssignmentSubmission.objects.filter(assignment=assign, student=self.stu_it2).exists())
