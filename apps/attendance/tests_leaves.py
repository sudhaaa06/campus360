"""Automated tests for Phase 6 Digital Leave Management (Advisor -> HOD workflow, overlaps & doc security)."""
from datetime import date, timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from apps.academics.models import AcademicYear, Course, Department, Section, Semester
from apps.attendance.leave_models import LeaveApplication, LeaveApprovalHistory
from apps.attendance.leave_services import review_leave_application, submit_leave_application
from apps.faculty.models import FacultyProfile
from apps.notifications.models import Notification
from apps.students.models import ParentProfile, StudentEnrollment, StudentProfile

User = get_user_model()
VALID_PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n"


class DigitalLeaveWorkflowTests(TestCase):
    """Verify Student -> Class Advisor -> HOD leave approvals, overlap prevention, invalid transitions & privacy."""

    @classmethod
    def setUpTestData(cls):
        cls.password = "Campus360!Phase6LV"
        cls.hod_it = User.objects.create_user(email="lv.hod.it@campus360.edu", full_name="HOD IT", role=User.Role.HOD, password=cls.password)
        cls.hod_cse = User.objects.create_user(email="lv.hod.cse@campus360.edu", full_name="HOD CSE", role=User.Role.HOD, password=cls.password)
        cls.dept_it = Department.objects.create(code="IT9", name="IT Leave", hod=cls.hod_it)
        cls.dept_cse = Department.objects.create(code="CS9", name="CSE Leave", hod=cls.hod_cse)

        cls.ay = AcademicYear.objects.create(label="2026-2027", start_date=date(2026, 7, 1), end_date=date(2027, 5, 31), is_current=True)
        cls.sem = Semester.objects.create(
            academic_year=cls.ay, number=7, name="Sem 7", start_date=date(2026, 7, 15), end_date=date(2026, 12, 20), is_current=True
        )
        cls.course_it = Course.objects.create(department=cls.dept_it, code="BT-IT9", name="B.Tech IT")

        cls.advisor_user = User.objects.create_user(email="lv.adv@campus360.edu", full_name="Advisor IT", role=User.Role.FACULTY, password=cls.password)
        cls.advisor = FacultyProfile.objects.create(user=cls.advisor_user, employee_id="FAC-LV-01", department=cls.dept_it)

        cls.other_fac_user = User.objects.create_user(email="lv.otherfac@campus360.edu", full_name="Other Fac", role=User.Role.FACULTY, password=cls.password)
        cls.other_fac = FacultyProfile.objects.create(user=cls.other_fac_user, employee_id="FAC-LV-02", department=cls.dept_it)

        cls.sec_it = Section.objects.create(
            course=cls.course_it, semester=cls.sem, name="IT9-A", academic_year=cls.ay, class_advisor=cls.advisor
        )

        cls.parent_user = User.objects.create_user(email="lv.parent@campus360.edu", full_name="Leave Parent", role=User.Role.PARENT, password=cls.password)
        cls.parent = ParentProfile.objects.create(user=cls.parent_user)

        cls.stu1_user = User.objects.create_user(email="lv.stu1@campus360.edu", full_name="Leave Stu 1", role=User.Role.STUDENT, password=cls.password)
        cls.stu1 = StudentProfile.objects.create(
            user=cls.stu1_user, register_number="23IT951", roll_number="951",
            department=cls.dept_it, course=cls.course_it, admission_year=2023, current_semester_number=7,
        )
        cls.stu1.parents.add(cls.parent)
        StudentEnrollment.objects.create(student=cls.stu1, section=cls.sec_it, semester=cls.sem, academic_year=cls.ay)

        cls.stu2_user = User.objects.create_user(email="lv.stu2@campus360.edu", full_name="Leave Stu 2", role=User.Role.STUDENT, password=cls.password)
        cls.stu2 = StudentProfile.objects.create(
            user=cls.stu2_user, register_number="23IT952", roll_number="952",
            department=cls.dept_it, course=cls.course_it, admission_year=2023, current_semester_number=7,
        )
        StudentEnrollment.objects.create(student=cls.stu2, section=cls.sec_it, semester=cls.sem, academic_year=cls.ay)

    def test_advisor_to_hod_workflow_overlap_and_document_privacy(self):
        self.client.force_login(self.stu1_user)
        s_dt = date(2026, 10, 10)
        e_dt = date(2026, 10, 12)

        apply_resp = self.client.post(
            reverse("attendance:leave_apply"),
            {
                "leave_type": LeaveApplication.LeaveType.MEDICAL,
                "start_date": s_dt.isoformat(),
                "end_date": e_dt.isoformat(),
                "reason": "Viral fever medical recovery",
                "document": SimpleUploadedFile("med_cert.pdf", VALID_PDF, content_type="application/pdf"),
            },
        )
        self.assertEqual(apply_resp.status_code, 302)
        leave = LeaveApplication.objects.get(student=self.stu1)
        self.assertEqual(leave.status, LeaveApplication.Status.PENDING_ADVISOR)
        self.assertEqual(leave.total_days, 3)
        self.assertEqual(leave.document.storage.location, str(settings.PRIVATE_STORAGE_ROOT))

        # Overlapping date request (Oct 11 - Oct 14) must be blocked
        with self.assertRaises(ValidationError):
            submit_leave_application(
                student=self.stu1,
                leave_type=LeaveApplication.LeaveType.PERSONAL,
                start_date=date(2026, 10, 11),
                end_date=date(2026, 10, 14),
                reason="Duplicate dates",
                actor=self.stu1_user,
            )

        # Cross-student cannot view leave or download supporting doc (403)
        self.client.force_login(self.stu2_user)
        self.assertEqual(self.client.get(reverse("attendance:leave_detail", kwargs={"pk": leave.pk})).status_code, 403)
        self.assertEqual(self.client.get(reverse("attendance:leave_document", kwargs={"pk": leave.pk})).status_code, 403)

        # Non-advisor faculty and HOD CANNOT approve at PENDING_ADVISOR before Class Advisor!
        with self.assertRaises(PermissionDenied):
            review_leave_application(leave=leave, action="approve", reviewer=self.other_fac_user)
        with self.assertRaises(PermissionDenied):
            review_leave_application(leave=leave, action="approve", reviewer=self.hod_it)

        # Assigned Class Advisor approves -> moves to PENDING_HOD
        self.client.force_login(self.advisor_user)
        adv_resp = self.client.post(
            reverse("attendance:leave_detail", kwargs={"pk": leave.pk}),
            {"action": "approve", "remarks": "Medical certificate checked"},
        )
        self.assertEqual(adv_resp.status_code, 302)
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveApplication.Status.PENDING_HOD)
        self.assertIsNotNone(leave.advisor_reviewed_at)

        # Cross-dept HOD (CSE) cannot approve IT leave
        with self.assertRaises(PermissionDenied):
            review_leave_application(leave=leave, action="approve", reviewer=self.hod_cse)

        # IT HOD grants final approval -> APPROVED + notifies Student & Parent
        self.client.force_login(self.hod_it)
        hod_resp = self.client.post(
            reverse("attendance:leave_detail", kwargs={"pk": leave.pk}),
            {"action": "approve", "remarks": "Sanctioned by HOD"},
        )
        self.assertEqual(hod_resp.status_code, 302)
        leave.refresh_from_db()
        self.assertEqual(leave.status, LeaveApplication.Status.APPROVED)
        self.assertTrue(Notification.objects.filter(recipient=self.parent_user).exists())
        self.assertEqual(LeaveApprovalHistory.objects.filter(leave_application=leave).count(), 3)

        # Student CANNOT cancel an already APPROVED leave (invalid transition)
        with self.assertRaises(ValidationError):
            review_leave_application(leave=leave, action="cancel", reviewer=self.stu1_user)

    def test_student_can_cancel_pending_leave_allowing_reapply(self):
        lv = submit_leave_application(
            student=self.stu2,
            leave_type=LeaveApplication.LeaveType.PERSONAL,
            start_date=date(2026, 11, 2),
            end_date=date(2026, 11, 3),
            reason="Family travel",
            actor=self.stu2_user,
        )
        review_leave_application(leave=lv, action="cancel", reviewer=self.stu2_user, remarks="Plans changed")
        lv.refresh_from_db()
        self.assertEqual(lv.status, LeaveApplication.Status.CANCELLED)

        # Once cancelled, same dates are free for a new application
        lv2 = submit_leave_application(
            student=self.stu2,
            leave_type=LeaveApplication.LeaveType.ON_DUTY,
            start_date=date(2026, 11, 2),
            end_date=date(2026, 11, 3),
            reason="Workshop duty",
            actor=self.stu2_user,
        )
        self.assertEqual(lv2.status, LeaveApplication.Status.PENDING_ADVISOR)
