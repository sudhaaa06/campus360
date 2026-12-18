"""Automated tests for Phase 4 Smart Attendance Management System."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from apps.academics.models import AcademicYear, Course, Department, Section, Semester, Subject
from apps.attendance.calculator import (
    calculate_attendance_metrics,
    compute_student_attendance_summary,
    count_attendance_buckets,
)
from apps.attendance.models import (
    AttendanceAlertLog,
    AttendanceCorrectionAudit,
    AttendanceCorrectionRequest,
    AttendanceRecord,
    AttendanceSession,
    AttendanceSettings,
)
from apps.attendance.qr import generate_qr_session_token, verify_qr_session_token
from apps.attendance.services import (
    process_qr_checkin,
    save_session_attendance,
)
from apps.faculty.models import FacultyProfile, FacultySubjectAssignment
from apps.notifications.models import Notification
from apps.students.models import ParentProfile, StudentEnrollment, StudentProfile

User = get_user_model()


class AttendanceTestFixturesMixin:
    """Shared deterministic fixture setup across departments, roles, and enrollments."""

    @classmethod
    def setUpTestData(cls):
        cls.password = "Campus360!Phase4"
        cls.admin = User.objects.create_user(
            email="att.admin@campus360.edu",
            full_name="Attendance Admin",
            role=User.Role.COLLEGE_ADMIN,
            password=cls.password,
        )
        cls.hod_it = User.objects.create_user(
            email="att.hod.it@campus360.edu",
            full_name="HOD IT",
            role=User.Role.HOD,
            password=cls.password,
        )
        cls.hod_cse = User.objects.create_user(
            email="att.hod.cse@campus360.edu",
            full_name="HOD CSE",
            role=User.Role.HOD,
            password=cls.password,
        )
        cls.dept_it = Department.objects.create(code="IT4", name="Information Technology", short_name="IT", hod=cls.hod_it)
        cls.dept_cse = Department.objects.create(code="CS4", name="Computer Science", short_name="CSE", hod=cls.hod_cse)

        cls.acad_year = AcademicYear.objects.create(
            label="2026-2027",
            start_date=date(2026, 7, 1),
            end_date=date(2027, 5, 31),
            is_current=True,
        )
        cls.sem_7 = Semester.objects.create(
            academic_year=cls.acad_year,
            number=7,
            term_type=Semester.TermType.ODD,
            start_date=date(2026, 7, 15),
            end_date=date(2026, 12, 20),
            is_current=True,
        )
        cls.course_it = Course.objects.create(department=cls.dept_it, code="BTECH-IT4", name="B.Tech IT")
        cls.course_cse = Course.objects.create(department=cls.dept_cse, code="BTECH-CS4", name="B.Tech CSE")

        cls.fac_it_user = User.objects.create_user(
            email="att.fac.it@campus360.edu",
            full_name="Prof IT",
            role=User.Role.FACULTY,
            password=cls.password,
        )
        cls.fac_it = FacultyProfile.objects.create(
            user=cls.fac_it_user,
            employee_id="FAC-ATT-01",
            department=cls.dept_it,
            designation="Associate Professor",
        )
        cls.fac_cse_user = User.objects.create_user(
            email="att.fac.cse@campus360.edu",
            full_name="Prof CSE",
            role=User.Role.FACULTY,
            password=cls.password,
        )
        cls.fac_cse = FacultyProfile.objects.create(
            user=cls.fac_cse_user,
            employee_id="FAC-ATT-02",
            department=cls.dept_cse,
            designation="Assistant Professor",
        )

        cls.sec_ita = Section.objects.create(
            course=cls.course_it,
            semester=cls.sem_7,
            name="IT4-A",
            academic_year=cls.acad_year,
            class_advisor=cls.fac_it,
        )
        cls.sec_csea = Section.objects.create(
            course=cls.course_cse,
            semester=cls.sem_7,
            name="CSE4-A",
            academic_year=cls.acad_year,
            class_advisor=cls.fac_cse,
        )

        cls.subj_it1 = Subject.objects.create(
            department=cls.dept_it,
            course=cls.course_it,
            code="IT401",
            name="Distributed Systems",
            semester_number=7,
        )
        cls.subj_it2 = Subject.objects.create(
            department=cls.dept_it,
            course=cls.course_it,
            code="IT402",
            name="Information Security",
            semester_number=7,
        )
        cls.subj_cse1 = Subject.objects.create(
            department=cls.dept_cse,
            course=cls.course_cse,
            code="CS401",
            name="Compiler Design",
            semester_number=7,
        )

        FacultySubjectAssignment.objects.create(
            faculty=cls.fac_it,
            subject=cls.subj_it1,
            section=cls.sec_ita,
            semester=cls.sem_7,
            academic_year=cls.acad_year,
            is_active=True,
        )
        FacultySubjectAssignment.objects.create(
            faculty=cls.fac_it,
            subject=cls.subj_it2,
            section=cls.sec_ita,
            semester=cls.sem_7,
            academic_year=cls.acad_year,
            is_active=True,
        )
        FacultySubjectAssignment.objects.create(
            faculty=cls.fac_cse,
            subject=cls.subj_cse1,
            section=cls.sec_csea,
            semester=cls.sem_7,
            academic_year=cls.acad_year,
            is_active=True,
        )

        cls.parent_user = User.objects.create_user(
            email="att.parent@campus360.edu",
            full_name="Parent One",
            role=User.Role.PARENT,
            password=cls.password,
        )
        cls.parent_profile = ParentProfile.objects.create(user=cls.parent_user)

        cls.stu1_user = User.objects.create_user(
            email="att.stu1@campus360.edu",
            full_name="Student One",
            role=User.Role.STUDENT,
            password=cls.password,
        )
        cls.stu1 = StudentProfile.objects.create(
            user=cls.stu1_user,
            register_number="23IT901",
            roll_number="901",
            department=cls.dept_it,
            course=cls.course_it,
            admission_year=2023,
            current_semester_number=7,
        )
        cls.stu1.parents.add(cls.parent_profile)
        StudentEnrollment.objects.create(
            student=cls.stu1,
            section=cls.sec_ita,
            semester=cls.sem_7,
            academic_year=cls.acad_year,
            status=StudentEnrollment.Status.ENROLLED,
        )

        cls.stu2_user = User.objects.create_user(
            email="att.stu2@campus360.edu",
            full_name="Student Two",
            role=User.Role.STUDENT,
            password=cls.password,
        )
        cls.stu2 = StudentProfile.objects.create(
            user=cls.stu2_user,
            register_number="23IT902",
            roll_number="902",
            department=cls.dept_it,
            course=cls.course_it,
            admission_year=2023,
            current_semester_number=7,
        )
        StudentEnrollment.objects.create(
            student=cls.stu2,
            section=cls.sec_ita,
            semester=cls.sem_7,
            academic_year=cls.acad_year,
            status=StudentEnrollment.Status.ENROLLED,
        )

        cls.stu_cse_user = User.objects.create_user(
            email="att.stucse@campus360.edu",
            full_name="Student CSE",
            role=User.Role.STUDENT,
            password=cls.password,
        )
        cls.stu_cse = StudentProfile.objects.create(
            user=cls.stu_cse_user,
            register_number="23CS901",
            roll_number="951",
            department=cls.dept_cse,
            course=cls.course_cse,
            admission_year=2023,
            current_semester_number=7,
        )
        StudentEnrollment.objects.create(
            student=cls.stu_cse,
            section=cls.sec_csea,
            semester=cls.sem_7,
            academic_year=cls.acad_year,
            status=StudentEnrollment.Status.ENROLLED,
        )

        cls.settings_global = AttendanceSettings.objects.create(
            department=None,
            minimum_percentage=Decimal("75.00"),
            warning_buffer_percentage=Decimal("5.00"),
            consecutive_absence_threshold=3,
            on_duty_treatment=AttendanceSettings.OnDutyTreatment.COUNT_AS_ATTENDED,
        )

    @classmethod
    def make_session(cls, *, section, subject, faculty, session_date, period_number=1, created_by=None):
        return AttendanceSession.objects.create(
            department=section.course.department,
            academic_year=section.academic_year,
            semester=section.semester,
            section=section,
            subject=subject,
            faculty=faculty,
            date=session_date,
            period_number=period_number,
            created_by=created_by,
        )


class AttendanceCalculatorTests(AttendanceTestFixturesMixin, TestCase):
    """Verify mathematical accuracy of Smart Attendance Calculator and OD policies."""

    def test_prompt_exact_example_32_of_44_at_75_percent(self):
        metrics = calculate_attendance_metrics(attended=32, total=44, threshold=Decimal("75.00"))
        self.assertEqual(metrics["percentage"], Decimal("72.73"))
        self.assertFalse(metrics["is_eligible"])
        self.assertEqual(metrics["required_consecutive"], 4)
        self.assertEqual(metrics["max_missable"], 0)
        self.assertEqual(metrics["status"], "SHORTAGE")

    def test_zero_classes_handling(self):
        metrics = calculate_attendance_metrics(attended=0, total=0, threshold=Decimal("75.00"))
        self.assertEqual(metrics["percentage"], Decimal("0.00"))
        self.assertFalse(metrics["has_classes"])
        self.assertTrue(metrics["is_eligible"])
        self.assertEqual(metrics["required_consecutive"], 0)
        self.assertEqual(metrics["max_missable"], 0)
        self.assertEqual(metrics["status"], "NO_CLASSES")

    def test_eligible_buffer_and_approaching_shortage_band(self):
        # 40/50 = 80.00% -> can miss 3 classes (40/53 = 75.47% >= 75%, 40/54 = 74.07% < 75%)
        eligible = calculate_attendance_metrics(attended=40, total=50, threshold=Decimal("75.00"))
        self.assertTrue(eligible["is_eligible"])
        self.assertEqual(eligible["max_missable"], 3)
        self.assertEqual(eligible["required_consecutive"], 0)
        self.assertEqual(eligible["status"], "ELIGIBLE")

        # 38/50 = 76.00% -> eligible but within [75%, 80%) approaching band
        approaching = calculate_attendance_metrics(attended=38, total=50, threshold=Decimal("75.00"))
        self.assertTrue(approaching["is_eligible"])
        self.assertEqual(approaching["max_missable"], 0)
        self.assertEqual(approaching["status"], "APPROACHING")

    def test_on_duty_treatment_variants_and_overall_weighted_calculation(self):
        # Subject 1: 4P + 1OD = 5 sessions; Subject 2: 2P + 3A = 5 sessions
        # Total = 10 sessions; overall under COUNT_AS_ATTENDED = (5 + 2) / 10 = 70.00%
        for idx in range(5):
            sess = self.make_session(
                section=self.sec_ita,
                subject=self.subj_it1,
                faculty=self.fac_it,
                session_date=date(2026, 8, 1) + timedelta(days=idx),
                period_number=1,
            )
            AttendanceRecord.objects.create(
                session=sess,
                student=self.stu1,
                status=AttendanceRecord.Status.ON_DUTY if idx == 4 else AttendanceRecord.Status.PRESENT,
            )

        for idx in range(5):
            sess = self.make_session(
                section=self.sec_ita,
                subject=self.subj_it2,
                faculty=self.fac_it,
                session_date=date(2026, 8, 10) + timedelta(days=idx),
                period_number=2,
            )
            AttendanceRecord.objects.create(
                session=sess,
                student=self.stu1,
                status=AttendanceRecord.Status.PRESENT if idx < 2 else AttendanceRecord.Status.ABSENT,
            )

        # COUNT_AS_ATTENDED -> 7 / 10 = 70.00%
        summary_attended = compute_student_attendance_summary(self.stu1, settings_obj=self.settings_global)
        self.assertEqual(summary_attended["overall"]["attended"], 7)
        self.assertEqual(summary_attended["overall"]["total"], 10)
        self.assertEqual(summary_attended["overall"]["percentage"], Decimal("70.00"))

        # EXCLUDE_FROM_TOTAL -> 6 / 9 = 66.67%
        self.settings_global.on_duty_treatment = AttendanceSettings.OnDutyTreatment.EXCLUDE_FROM_TOTAL
        self.settings_global.save()
        summary_excluded = compute_student_attendance_summary(self.stu1, settings_obj=self.settings_global)
        self.assertEqual(summary_excluded["overall"]["attended"], 6)
        self.assertEqual(summary_excluded["overall"]["total"], 9)
        self.assertEqual(summary_excluded["overall"]["percentage"], Decimal("66.67"))

        # COUNT_AS_ABSENT -> 6 / 10 = 60.00%
        counts_abs = count_attendance_buckets(
            AttendanceRecord.objects.filter(student=self.stu1),
            on_duty_treatment=AttendanceSettings.OnDutyTreatment.COUNT_AS_ABSENT,
        )
        self.assertEqual(counts_abs["attended"], 6)
        self.assertEqual(counts_abs["total_counted"], 10)

    def test_calculator_web_and_api_endpoints(self):
        self.client.force_login(self.stu1_user)
        resp = self.client.get(
            reverse("attendance:calculator"),
            {"attended": 32, "total": 44, "threshold": "75.00"},
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "72.73%")

        api = APIClient()
        api.force_authenticate(user=self.stu1_user)
        api_resp = api.get(
            reverse("attendance_api:calculator"),
            {"attended": 32, "total": 44, "threshold": "75.00"},
        )
        self.assertEqual(api_resp.status_code, 200)
        self.assertEqual(api_resp.data["percentage"], "72.73")
        self.assertEqual(api_resp.data["required_consecutive"], 4)


class AttendanceWorkflowAndPermissionTests(AttendanceTestFixturesMixin, TestCase):
    """Verify faculty register, duplicate DB guards, permissions, exports, and correction audits."""

    def test_faculty_take_attendance_and_duplicate_db_constraints(self):
        self.client.force_login(self.fac_it_user)
        target_day = date(2026, 9, 5)
        get_resp = self.client.get(
            reverse("attendance:take"),
            {
                "department": self.dept_it.pk,
                "semester": self.sem_7.pk,
                "section": self.sec_ita.pk,
                "subject": self.subj_it1.pk,
                "date": target_day.isoformat(),
                "period_number": 1,
            },
        )
        self.assertEqual(get_resp.status_code, 200)
        self.assertContains(get_resp, "23IT901")
        self.assertContains(get_resp, "23IT902")

        post_resp = self.client.post(
            reverse("attendance:take"),
            {
                "department": self.dept_it.pk,
                "semester": self.sem_7.pk,
                "section": self.sec_ita.pk,
                "subject": self.subj_it1.pk,
                "date": target_day.isoformat(),
                "period_number": 1,
                "topic": "Consensus & Raft",
                f"status_{self.stu1.pk}": AttendanceRecord.Status.PRESENT,
                f"status_{self.stu2.pk}": AttendanceRecord.Status.ON_DUTY,
                f"remarks_{self.stu2.pk}": "NSS duty",
            },
        )
        self.assertEqual(post_resp.status_code, 302)
        session = AttendanceSession.objects.get(
            section=self.sec_ita, subject=self.subj_it1, date=target_day, period_number=1
        )
        self.assertEqual(session.records.count(), 2)

        # Direct duplicate session insert must trigger DB IntegrityError
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self.make_session(
                    section=self.sec_ita,
                    subject=self.subj_it1,
                    faculty=self.fac_it,
                    session_date=target_day,
                    period_number=1,
                )

        # Direct duplicate student record insert in same session must trigger DB IntegrityError
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                AttendanceRecord.objects.create(
                    session=session,
                    student=self.stu1,
                    status=AttendanceRecord.Status.ABSENT,
                )

    def test_role_based_access_restrictions(self):
        session = self.make_session(
            section=self.sec_ita,
            subject=self.subj_it1,
            faculty=self.fac_it,
            session_date=date(2026, 9, 6),
            period_number=2,
        )
        AttendanceRecord.objects.create(session=session, student=self.stu1, status=AttendanceRecord.Status.ABSENT)

        # Student forbidden from faculty/admin endpoints & other students' dashboards
        self.client.force_login(self.stu1_user)
        for url_name, kwargs in [
            ("attendance:take", {}),
            ("attendance:history", {}),
            ("attendance:session_edit", {"pk": session.pk}),
            ("attendance:shortage", {}),
            ("attendance:settings", {}),
            ("attendance:export", {"fmt": "csv"}),
            ("attendance:student_detail_dashboard", {"student_id": self.stu2.pk}),
        ]:
            resp = self.client.get(reverse(url_name, kwargs=kwargs))
            self.assertEqual(resp.status_code, 403, f"Expected 403 for student on {url_name}")

        # Student CAN access own dashboard
        own_resp = self.client.get(reverse("attendance:student_dashboard"))
        self.assertEqual(own_resp.status_code, 200)

        # Parent can view linked child stu1, blocked on unlinked stu2
        self.client.force_login(self.parent_user)
        self.assertEqual(
            self.client.get(reverse("attendance:student_detail_dashboard", kwargs={"student_id": self.stu1.pk})).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(reverse("attendance:student_detail_dashboard", kwargs={"student_id": self.stu2.pk})).status_code,
            403,
        )

        # Cross-department CSE faculty blocked from editing IT session
        self.client.force_login(self.fac_cse_user)
        self.assertEqual(
            self.client.get(reverse("attendance:session_edit", kwargs={"pk": session.pk})).status_code,
            403,
        )

    def test_correction_workflow_department_scoping_and_immutable_audit(self):
        session = self.make_session(
            section=self.sec_ita,
            subject=self.subj_it1,
            faculty=self.fac_it,
            session_date=date(2026, 9, 7),
            period_number=1,
            created_by=self.fac_it_user,
        )
        save_session_attendance(
            session=session,
            status_by_student_id={self.stu1.pk: AttendanceRecord.Status.ABSENT},
            actor=self.fac_it_user,
            finalize=True,
        )
        record = AttendanceRecord.objects.get(session=session, student=self.stu1)

        # Faculty submits correction request
        self.client.force_login(self.fac_it_user)
        req_resp = self.client.post(
            reverse("attendance:request_correction", kwargs={"pk": record.pk}),
            {
                "requested_status": AttendanceRecord.Status.ON_DUTY,
                "reason": "Approved hackathon representation",
            },
        )
        self.assertEqual(req_resp.status_code, 302)
        correction = AttendanceCorrectionRequest.objects.get(record=record)
        self.assertEqual(correction.approval_status, AttendanceCorrectionRequest.ApprovalStatus.PENDING)

        # Cross-department HOD (CSE) cannot approve IT department correction
        self.client.force_login(self.hod_cse)
        cross_resp = self.client.post(
            reverse("attendance:review_correction", kwargs={"pk": correction.pk}),
            {"decision": "approve", "review_notes": "Cross-dept"},
        )
        self.assertEqual(cross_resp.status_code, 403)

        # Same-department HOD (IT) approves -> record updated + audit trail recorded
        self.client.force_login(self.hod_it)
        ok_resp = self.client.post(
            reverse("attendance:review_correction", kwargs={"pk": correction.pk}),
            {"decision": "approve", "review_notes": "Verified OD slip"},
        )
        self.assertEqual(ok_resp.status_code, 302)
        record.refresh_from_db()
        correction.refresh_from_db()
        self.assertEqual(record.status, AttendanceRecord.Status.ON_DUTY)
        self.assertEqual(record.marked_via, AttendanceRecord.MarkedVia.CORRECTION)
        self.assertEqual(correction.approval_status, AttendanceCorrectionRequest.ApprovalStatus.APPROVED)
        self.assertTrue(
            AttendanceCorrectionAudit.objects.filter(
                record=record,
                correction_request=correction,
                old_status=AttendanceRecord.Status.ABSENT,
                new_status=AttendanceRecord.Status.ON_DUTY,
                changed_by=self.hod_it,
            ).exists()
        )

    def test_csv_and_pdf_exports_and_hod_shortage_report(self):
        # Create 4 sessions: stu1 4P (100%), stu2 1P + 3A (25% -> shortage)
        for day_idx in range(4):
            sess = self.make_session(
                section=self.sec_ita,
                subject=self.subj_it1,
                faculty=self.fac_it,
                session_date=date(2026, 9, 8) + timedelta(days=day_idx),
                period_number=1,
            )
            save_session_attendance(
                session=sess,
                status_by_student_id={
                    self.stu1.pk: AttendanceRecord.Status.PRESENT,
                    self.stu2.pk: AttendanceRecord.Status.PRESENT if day_idx == 0 else AttendanceRecord.Status.ABSENT,
                },
                actor=self.fac_it_user,
            )

        self.client.force_login(self.hod_it)
        shortage_resp = self.client.get(reverse("attendance:shortage"))
        self.assertEqual(shortage_resp.status_code, 200)
        self.assertContains(shortage_resp, "23IT902")

        csv_resp = self.client.get(reverse("attendance:export", kwargs={"fmt": "csv"}))
        self.assertEqual(csv_resp.status_code, 200)
        self.assertIn("text/csv", csv_resp["Content-Type"])
        self.assertIn("23IT902", csv_resp.content.decode("utf-8"))

        pdf_resp = self.client.get(reverse("attendance:export", kwargs={"fmt": "pdf"}))
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertEqual(pdf_resp["Content-Type"], "application/pdf")
        self.assertTrue(pdf_resp.content.startswith(b"%PDF"))


class AttendanceSmartAlertTests(AttendanceTestFixturesMixin, TestCase):
    """Verify smart alert triggers, state transitions, and duplicate prevention."""

    def test_shortage_consecutive_and_restored_alerts_without_duplicates(self):
        # Day 1..3: stu2 Absent for 3 consecutive classes -> triggers BELOW_MINIMUM and CONSECUTIVE_ABSENCE once each
        for idx in range(3):
            sess = self.make_session(
                section=self.sec_ita,
                subject=self.subj_it1,
                faculty=self.fac_it,
                session_date=date(2026, 9, 1) + timedelta(days=idx),
                period_number=1,
            )
            save_session_attendance(
                session=sess,
                status_by_student_id={self.stu2.pk: AttendanceRecord.Status.ABSENT},
                actor=self.fac_it_user,
            )

        self.assertEqual(
            AttendanceAlertLog.objects.filter(
                student=self.stu2,
                alert_type=AttendanceAlertLog.AlertType.BELOW_MINIMUM,
                scope_key="OVERALL",
            ).count(),
            1,
        )
        self.assertEqual(
            AttendanceAlertLog.objects.filter(
                student=self.stu2,
                alert_type=AttendanceAlertLog.AlertType.CONSECUTIVE_ABSENCE,
                scope_key="OVERALL",
            ).count(),
            1,
        )

        # Day 4: still below 75% (1/4 = 25%) -> BELOW_MINIMUM count MUST remain 1 (no duplicate!)
        sess4 = self.make_session(
            section=self.sec_ita,
            subject=self.subj_it1,
            faculty=self.fac_it,
            session_date=date(2026, 9, 4),
            period_number=1,
        )
        save_session_attendance(
            session=sess4,
            status_by_student_id={self.stu2.pk: AttendanceRecord.Status.PRESENT},
            actor=self.fac_it_user,
        )
        self.assertEqual(
            AttendanceAlertLog.objects.filter(
                student=self.stu2,
                alert_type=AttendanceAlertLog.AlertType.BELOW_MINIMUM,
                scope_key="OVERALL",
            ).count(),
            1,
        )

        # Add 8 consecutive Present classes -> 9/12 = 75.00% -> triggers ELIGIBILITY_RESTORED
        for idx in range(8):
            sess_ok = self.make_session(
                section=self.sec_ita,
                subject=self.subj_it1,
                faculty=self.fac_it,
                session_date=date(2026, 9, 5) + timedelta(days=idx),
                period_number=1,
            )
            save_session_attendance(
                session=sess_ok,
                status_by_student_id={self.stu2.pk: AttendanceRecord.Status.PRESENT},
                actor=self.fac_it_user,
            )

        self.assertTrue(
            AttendanceAlertLog.objects.filter(
                student=self.stu2,
                alert_type=AttendanceAlertLog.AlertType.ELIGIBILITY_RESTORED,
                scope_key="OVERALL",
            ).exists()
        )
        self.assertTrue(Notification.objects.filter(recipient=self.stu2_user).exists())


class AttendanceQRTests(AttendanceTestFixturesMixin, TestCase):
    """Verify QR session signing, expiry, enrollment checks, duplication block, and confirmation."""

    def test_qr_lifecycle_checkin_duplicate_and_expiry(self):
        self.client.force_login(self.fac_it_user)
        qr_date = date(2026, 9, 20)
        start_resp = self.client.post(
            reverse("attendance:qr_start"),
            {
                "department": self.dept_it.pk,
                "semester": self.sem_7.pk,
                "section": self.sec_ita.pk,
                "subject": self.subj_it1.pk,
                "date": qr_date.isoformat(),
                "period_number": 3,
                "expiry_minutes": 5,
            },
        )
        self.assertEqual(start_resp.status_code, 302)
        session = AttendanceSession.objects.get(
            section=self.sec_ita, subject=self.subj_it1, date=qr_date, period_number=3
        )
        self.assertTrue(session.qr_is_active)
        self.assertTrue(bool(session.qr_token))

        live_resp = self.client.get(reverse("attendance:qr_live", kwargs={"pk": session.pk}))
        self.assertEqual(live_resp.status_code, 200)
        self.assertContains(live_resp, "<svg")

        # Enrolled student checks in via API
        api = APIClient()
        api.force_authenticate(user=self.stu1_user)
        checkin_ok = api.post(reverse("attendance_api:qr_checkin"), {"token": session.qr_token}, format="json")
        self.assertEqual(checkin_ok.status_code, 201)
        self.assertTrue(
            AttendanceRecord.objects.filter(
                session=session,
                student=self.stu1,
                status=AttendanceRecord.Status.PRESENT,
                marked_via=AttendanceRecord.MarkedVia.QR,
            ).exists()
        )

        # Duplicate check-in prevented
        checkin_dup = api.post(reverse("attendance_api:qr_checkin"), {"token": session.qr_token}, format="json")
        self.assertEqual(checkin_dup.status_code, 409)

        # Unenrolled CSE student rejected
        api.force_authenticate(user=self.stu_cse_user)
        checkin_unauth = api.post(reverse("attendance_api:qr_checkin"), {"token": session.qr_token}, format="json")
        self.assertEqual(checkin_unauth.status_code, 403)

        # Non-student role rejected
        api.force_authenticate(user=self.fac_it_user)
        checkin_fac = api.post(reverse("attendance_api:qr_checkin"), {"token": session.qr_token}, format="json")
        self.assertEqual(checkin_fac.status_code, 403)

        # Tampered token rejected
        verified_session, err = verify_qr_session_token(session.qr_token + "tamper")
        self.assertIsNone(verified_session)
        self.assertIsNotNone(err)

        # Faculty confirms and finalizes QR session (fallback marks stu2 absent cleanly)
        self.client.force_login(self.fac_it_user)
        fin_resp = self.client.post(
            reverse("attendance:qr_live", kwargs={"pk": session.pk}),
            {
                f"status_{self.stu1.pk}": AttendanceRecord.Status.PRESENT,
                f"status_{self.stu2.pk}": AttendanceRecord.Status.ABSENT,
            },
        )
        self.assertEqual(fin_resp.status_code, 302)
        session.refresh_from_db()
        self.assertTrue(session.is_finalized)
        self.assertFalse(session.qr_is_active)

        # Expired QR session check-in rejected cleanly
        expired_session = self.make_session(
            section=self.sec_ita,
            subject=self.subj_it2,
            faculty=self.fac_it,
            session_date=date(2026, 9, 21),
            period_number=4,
        )
        tok, _ = generate_qr_session_token(expired_session, expiry_minutes=5)
        expired_session.qr_token = tok
        expired_session.qr_expires_at = timezone.now() - timedelta(minutes=2)
        expired_session.qr_is_active = True
        expired_session.save()

        verified_exp, err_exp = verify_qr_session_token(tok)
        self.assertIsNone(verified_exp)
        self.assertIn("expired", err_exp.lower())

        rec_exp, msg_exp = process_qr_checkin(self.stu1, expired_session, self.stu1_user)
        self.assertIsNone(rec_exp)
        self.assertIn("expired", msg_exp.lower())
