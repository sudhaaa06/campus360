"""Phase 3 automated tests for Student CRUD, ID Cards, Bulk CSV Import, and Exports."""
import io
from datetime import date

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image
from rest_framework import status
from rest_framework.test import APIClient

from apps.academics.models import AcademicYear, Course, Department, Section, Semester
from apps.accounts.models import AdminAuditLog, User
from apps.students.models import StudentEnrollment, StudentProfile


def _make_test_image_file(name="photo.png") -> SimpleUploadedFile:
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color=(79, 70, 229)).save(buf, format="PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


class StudentManagementPhase3Tests(TestCase):
    """Verify Student CRUD, archival, photo upload, ID card PDF, CSV import, and exports."""

    @classmethod
    def setUpTestData(cls):
        cls.pw = "Campus360!Phase3#Stu"
        cls.admin = User.objects.create_user(email="s3admin@test.edu", password=cls.pw, full_name="Admin", role=User.Role.COLLEGE_ADMIN)
        cls.hod_it = User.objects.create_user(email="s3hod@test.edu", password=cls.pw, full_name="IT HOD", role=User.Role.HOD)
        cls.student_user = User.objects.create_user(email="s3stu@test.edu", password=cls.pw, full_name="Existing Student", role=User.Role.STUDENT)
        cls.other_student_user = User.objects.create_user(email="s3other@test.edu", password=cls.pw, full_name="Other Student", role=User.Role.STUDENT)

        cls.dept_it = Department.objects.create(code="IT", name="Information Technology", hod=cls.hod_it)
        cls.dept_cse = Department.objects.create(code="CSE", name="Computer Science")
        cls.course_it = Course.objects.create(department=cls.dept_it, code="BTECH-IT", name="B.Tech IT")
        cls.course_cse = Course.objects.create(department=cls.dept_cse, code="BTECH-CSE", name="B.Tech CSE")
        cls.year = AcademicYear.objects.create(label="2026-2027", start_date=date(2026, 7, 1), end_date=date(2027, 5, 31), is_current=True)
        cls.sem = Semester.objects.create(academic_year=cls.year, number=7, name="Sem 7", start_date=date(2026, 7, 15), end_date=date(2026, 12, 20), is_current=True)
        cls.sec_ita = Section.objects.create(course=cls.course_it, academic_year=cls.year, semester=cls.sem, name="IT-A")

        cls.stu_it = StudentProfile.objects.create(
            user=cls.student_user, register_number="23IT501", roll_number="501",
            department=cls.dept_it, course=cls.course_it, admission_year=2023, current_semester_number=7,
        )
        cls.stu_cse = StudentProfile.objects.create(
            user=cls.other_student_user, register_number="23CS501", roll_number="501",
            department=cls.dept_cse, course=cls.course_cse, admission_year=2023, current_semester_number=7,
        )
        StudentEnrollment.objects.create(student=cls.stu_it, section=cls.sec_ita, academic_year=cls.year, semester=cls.sem)

    def test_admin_create_update_archive_restore_student_and_audit(self):
        self.client.force_login(self.admin)

        # Duplicate register number is rejected
        dup_resp = self.client.post(
            reverse("students:create"),
            {
                "email": "dupstu@test.edu",
                "full_name": "Dup Student",
                "register_number": "23IT501",
                "roll_number": "99",
                "department": str(self.dept_it.pk),
                "course": str(self.course_it.pk),
                "admission_year": 2026,
                "admission_type": "REGULAR",
                "current_semester_number": 1,
                "academic_status": "ACTIVE",
            },
        )
        self.assertEqual(dup_resp.status_code, 400)
        self.assertFalse(User.objects.filter(email="dupstu@test.edu").exists())

        # Valid student creation with photo + enrollment + parent
        create_resp = self.client.post(
            reverse("students:create"),
            {
                "email": "created.stu@test.edu",
                "full_name": "Created Student",
                "phone_number": "+91-9876543210",
                "register_number": "26IT509",
                "roll_number": "09",
                "department": str(self.dept_it.pk),
                "course": str(self.course_it.pk),
                "admission_year": 2026,
                "admission_type": "REGULAR",
                "current_semester_number": 7,
                "academic_status": "ACTIVE",
                "blood_group": "O+",
                "academic_year": str(self.year.pk),
                "semester": str(self.sem.pk),
                "section": str(self.sec_ita.pk),
                "profile_photo": _make_test_image_file(),
                "parent_email": "newparent@test.edu",
                "parent_name": "Parent Created",
                "parent_relationship": "MOTHER",
            },
        )
        created = StudentProfile.objects.get(register_number="26IT509")
        self.assertRedirects(create_resp, reverse("students:detail", args=[created.pk]))
        self.assertTrue(bool(created.profile_photo))
        self.assertEqual(created.parents.count(), 1)
        self.assertTrue(AdminAuditLog.objects.filter(action="CREATE", target_model="StudentProfile", target_id=str(created.pk)).exists())

        # Update student
        upd_resp = self.client.post(
            reverse("students:edit", args=[created.pk]),
            {
                "full_name": "Created Student Updated",
                "phone_number": "+91-9876543210",
                "register_number": "26IT509",
                "roll_number": "09",
                "department": str(self.dept_it.pk),
                "course": str(self.course_it.pk),
                "admission_year": 2026,
                "admission_type": "REGULAR",
                "current_semester_number": 7,
                "academic_status": "ACTIVE",
                "blood_group": "A+",
            },
        )
        self.assertRedirects(upd_resp, reverse("students:detail", args=[created.pk]))
        created.refresh_from_db()
        self.assertEqual(created.blood_group, "A+")

        # Archive student -> disables user login & hides from active list
        arch_resp = self.client.post(reverse("students:archive", args=[created.pk]))
        self.assertRedirects(arch_resp, reverse("students:list"))
        created.refresh_from_db()
        self.assertTrue(created.is_archived)
        self.assertFalse(created.user.is_active)

        # Restore student
        self.client.post(reverse("students:archive", args=[created.pk]))
        created.refresh_from_db()
        self.assertFalse(created.is_archived)
        self.assertTrue(created.user.is_active)

    def test_digital_id_card_html_and_pdf_permissions(self):
        self.client.force_login(self.student_user)
        own_html = self.client.get(reverse("students:id_card", args=[self.stu_it.pk]))
        self.assertEqual(own_html.status_code, 200)
        self.assertContains(own_html, "23IT501")

        own_pdf = self.client.get(reverse("students:id_card_pdf", args=[self.stu_it.pk]))
        self.assertEqual(own_pdf.status_code, 200)
        self.assertEqual(own_pdf["Content-Type"], "application/pdf")
        self.assertTrue(own_pdf.content.startswith(b"%PDF"))

        # Cannot access another student's ID card
        self.assertEqual(self.client.get(reverse("students:id_card", args=[self.stu_cse.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("students:id_card_pdf", args=[self.stu_cse.pk])).status_code, 403)

    def test_bulk_csv_import_validation_preview_and_atomic_commit(self):
        self.client.force_login(self.admin)

        # Invalid CSV (duplicate register number + invalid course) -> 0 created
        bad_csv = (
            "email,full_name,register_number,roll_number,department_code,course_code,admission_year,semester_number\n"
            "ok1@test.edu,Valid Row,26IT701,01,IT,BTECH-IT,2026,1\n"
            "bad@test.edu,Bad Row,23IT501,02,IT,NOPE,2026,1\n"
        ).encode("utf-8")
        bad_upload = SimpleUploadedFile("bad.csv", bad_csv, content_type="text/csv")
        prev_bad = self.client.post(reverse("students:import"), {"step": "preview", "csv_file": bad_upload})
        self.assertEqual(prev_bad.status_code, 200)
        self.assertEqual(prev_bad.context["preview"]["error_count"], 1)
        self.assertFalse(StudentProfile.objects.filter(register_number="26IT701").exists())

        # Valid CSV -> Preview then Atomic Commit
        good_csv = (
            "email,full_name,register_number,roll_number,department_code,course_code,admission_year,semester_number,section_name\n"
            "csv1@test.edu,CSV One,26IT702,02,IT,BTECH-IT,2026,7,IT-A\n"
            "csv2@test.edu,CSV Two,26IT703,03,IT,BTECH-IT,2026,7,IT-A\n"
        ).encode("utf-8")
        good_upload = SimpleUploadedFile("good.csv", good_csv, content_type="text/csv")
        prev_ok = self.client.post(reverse("students:import"), {"step": "preview", "csv_file": good_upload})
        self.assertEqual(prev_ok.context["preview"]["error_count"], 0)
        self.assertEqual(prev_ok.context["preview"]["valid_count"], 2)

        commit_resp = self.client.post(reverse("students:import"), {"step": "commit"})
        self.assertRedirects(commit_resp, reverse("students:list"))
        self.assertTrue(StudentProfile.objects.filter(register_number="26IT702").exists())
        self.assertTrue(StudentProfile.objects.filter(register_number="26IT703").exists())
        self.assertTrue(AdminAuditLog.objects.filter(action="IMPORT", target_model="StudentProfile").exists())

    def test_csv_and_pdf_exports_enforce_permissions_and_scoping(self):
        # Student cannot bulk export
        self.client.force_login(self.student_user)
        self.assertEqual(self.client.get(reverse("students:export_csv")).status_code, 403)
        self.assertEqual(self.client.get(reverse("students:export_pdf")).status_code, 403)

        # HOD IT export contains only IT students, never CSE students
        self.client.force_login(self.hod_it)
        csv_resp = self.client.get(reverse("students:export_csv"))
        self.assertEqual(csv_resp.status_code, 200)
        body = csv_resp.content.decode("utf-8")
        self.assertIn("23IT501", body)
        self.assertNotIn("23CS501", body)

        pdf_resp = self.client.get(reverse("students:export_pdf"))
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.content.startswith(b"%PDF"))

    def test_student_drf_api_crud_and_permissions(self):
        api = APIClient()
        api.force_authenticate(user=self.student_user)
        forbidden = api.post("/api/v1/students/", {}, format="json")
        self.assertEqual(forbidden.status_code, status.HTTP_403_FORBIDDEN)

        api.force_authenticate(user=self.admin)
        created = api.post(
            "/api/v1/students/",
            {
                "email": "apistu@test.edu",
                "full_name": "API Student",
                "register_number": "26IT888",
                "roll_number": "88",
                "department": str(self.dept_it.pk),
                "course": str(self.course_it.pk),
                "admission_year": 2026,
                "current_semester_number": 1,
            },
            format="json",
        )
        self.assertEqual(created.status_code, status.HTTP_201_CREATED)
        stu_id = created.data["id"]

        archived = api.post(f"/api/v1/students/{stu_id}/archive/")
        self.assertEqual(archived.status_code, status.HTTP_200_OK)
        self.assertTrue(archived.data["is_archived"])
