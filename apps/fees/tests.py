"""Automated tests for Phase 7 Fee Management (Consistency, Duplicate Prevention, Reversals & Permissions)."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from rest_framework.test import APIClient

from apps.academics.models import AcademicYear, Course, Department, Semester
from apps.fees.models import FeeInstallment, FeeStructure, FeeTransaction, StudentFeeAccount
from apps.fees.services import (
    assign_fee_account_to_student,
    compute_account_financials,
    process_simulated_payment,
    reverse_fee_transaction,
    send_due_date_reminders,
)
from apps.notifications.models import Notification
from apps.students.models import ParentProfile, StudentProfile

User = get_user_model()


class FeeManagementTests(TestCase):
    """Verify decimal calculations, simulated gateway, duplicate prevention, no card storage, reversals & RBAC."""

    @classmethod
    def setUpTestData(cls):
        cls.password = "Campus360!Phase7Fee"
        cls.admin = User.objects.create_user(email="fee.admin@campus360.edu", full_name="Fee Admin", role=User.Role.COLLEGE_ADMIN, password=cls.password)
        cls.hod_it = User.objects.create_user(email="fee.hod@campus360.edu", full_name="HOD IT", role=User.Role.HOD, password=cls.password)
        cls.dept_it = Department.objects.create(code="IT11", name="IT Fees", hod=cls.hod_it)
        cls.ay = AcademicYear.objects.create(label="2026-2027", start_date=date(2026, 7, 1), end_date=date(2027, 5, 31), is_current=True)
        cls.sem = Semester.objects.create(
            academic_year=cls.ay, number=7, name="Sem 7", start_date=date(2026, 7, 15), end_date=date(2026, 12, 20), is_current=True
        )
        cls.course = Course.objects.create(department=cls.dept_it, code="BT-IT11", name="B.Tech IT")

        cls.parent_user = User.objects.create_user(email="fee.parent@campus360.edu", full_name="Fee Parent", role=User.Role.PARENT, password=cls.password)
        cls.parent = ParentProfile.objects.create(user=cls.parent_user)

        cls.stu1_user = User.objects.create_user(email="fee.stu1@campus360.edu", full_name="Fee Stu1", role=User.Role.STUDENT, password=cls.password)
        cls.stu1 = StudentProfile.objects.create(
            user=cls.stu1_user, register_number="23IT111", roll_number="111",
            department=cls.dept_it, course=cls.course, admission_year=2023, current_semester_number=7,
        )
        cls.stu1.parents.add(cls.parent)

        cls.stu2_user = User.objects.create_user(email="fee.stu2@campus360.edu", full_name="Fee Stu2", role=User.Role.STUDENT, password=cls.password)
        cls.stu2 = StudentProfile.objects.create(
            user=cls.stu2_user, register_number="23IT112", roll_number="112",
            department=cls.dept_it, course=cls.course, admission_year=2023, current_semester_number=7,
        )

        cls.structure = FeeStructure.objects.create(
            name="Sem 7 Tuition Schedule",
            academic_year=cls.ay,
            semester=cls.sem,
            department=cls.dept_it,
            course=cls.course,
            tuition_fee=Decimal("50000.00"),
            hostel_fee=Decimal("20000.00"),
            transport_fee=Decimal("8000.00"),
            examination_fee=Decimal("2000.00"),
            other_fee=Decimal("0.00"),
            due_date=date.today() + timedelta(days=5),
            allow_installments=True,
            installment_count=2,
        )

    def test_payment_consistency_duplicate_prevention_card_guard_and_reversal(self):
        # Tuition (50000) + Transport (8000) + Exam (2000) = 60000 gross - 10000 scholarship = 50000 net
        acct = assign_fee_account_to_student(
            student=self.stu1,
            fee_structure=self.structure,
            include_hostel=False,
            include_transport=True,
            scholarship_adjustment=Decimal("10000.00"),
            actor=self.admin,
        )
        fin = compute_account_financials(acct)
        self.assertEqual(fin["gross_fee"], Decimal("60000.00"))
        self.assertEqual(fin["net_payable"], Decimal("50000.00"))
        self.assertEqual(fin["outstanding"], Decimal("50000.00"))
        self.assertEqual(FeeInstallment.objects.filter(fee_account=acct).count(), 2)

        # Disabled simulated payment gateway route must return 404
        sim_resp = APIClient().post(f"/api/v1/fees/accounts/{acct.pk}/simulate-pay/", {"amount": "100.00"}, format="json")
        self.assertEqual(sim_resp.status_code, 404)

        # Non-admin student cannot record official payment directly (403 Forbidden)
        api = APIClient()
        api.force_authenticate(user=self.stu1_user)
        stu_forbidden = api.post(
            reverse("fees_api:record_payment", kwargs={"pk": acct.pk}),
            {"amount": "25000.00", "payment_mode": FeeTransaction.PaymentMode.BANK_TRANSFER, "idempotency_key": "KEY-STU"},
            format="json",
        )
        self.assertEqual(stu_forbidden.status_code, 403)

        # Admin authorized fee recording — reject any payload attempting to submit raw card fields
        api.force_authenticate(user=self.admin)
        bad_card_resp = api.post(
            reverse("fees_api:record_payment", kwargs={"pk": acct.pk}),
            {
                "amount": "25000.00",
                "payment_mode": FeeTransaction.PaymentMode.BANK_TRANSFER,
                "idempotency_key": "KEY-CARD-TEST",
                "card_number": "4111111111111111",
            },
            format="json",
        )
        self.assertEqual(bad_card_resp.status_code, 400)

        # Overpayment above 50000 must fail cleanly
        overpay_resp = api.post(
            reverse("fees_api:record_payment", kwargs={"pk": acct.pk}),
            {"amount": "60000.00", "idempotency_key": "KEY-OVERPAY"},
            format="json",
        )
        self.assertEqual(overpay_resp.status_code, 400)

        # Valid authorized installment 1 payment (25000.00)
        ok_resp = api.post(
            reverse("fees_api:record_payment", kwargs={"pk": acct.pk}),
            {
                "amount": "25000.00",
                "payment_mode": FeeTransaction.PaymentMode.BANK_TRANSFER,
                "idempotency_key": "KEY-DUP-CHECK-1",
            },
            format="json",
        )
        self.assertEqual(ok_resp.status_code, 201)
        self.assertEqual(ok_resp.data["payment_mode"], FeeTransaction.PaymentMode.BANK_TRANSFER)

        # Duplicate submission with same idempotency_key blocked (409 Conflict) -> ledger remains 25000!
        dup_resp = api.post(
            reverse("fees_api:record_payment", kwargs={"pk": acct.pk}),
            {
                "amount": "25000.00",
                "payment_mode": FeeTransaction.PaymentMode.BANK_TRANSFER,
                "idempotency_key": "KEY-DUP-CHECK-1",
            },
            format="json",
        )
        self.assertEqual(dup_resp.status_code, 409)
        acct.refresh_from_db()
        self.assertEqual(compute_account_financials(acct)["outstanding"], Decimal("25000.00"))
        self.assertEqual(acct.status, StudentFeeAccount.Status.PARTIAL)

        # Download simulated PDF receipt (allowed for owner & parent, 403 for stu2)
        txn = FeeTransaction.objects.get(idempotency_key="KEY-DUP-CHECK-1")
        self.client.force_login(self.stu1_user)
        pdf_resp = self.client.get(reverse("fees:receipt_pdf", kwargs={"pk": txn.pk}))
        self.assertEqual(pdf_resp.status_code, 200)
        self.assertTrue(pdf_resp.content.startswith(b"%PDF"))

        self.client.force_login(self.stu2_user)
        self.assertEqual(self.client.get(reverse("fees:account_detail", kwargs={"pk": acct.pk})).status_code, 403)
        self.assertEqual(self.client.get(reverse("fees:receipt_pdf", kwargs={"pk": txn.pk})).status_code, 403)

        # Non-admin cannot reverse; Admin reversal appends REVERSAL row restoring 50000 balance
        with self.assertRaises(PermissionDenied):
            reverse_fee_transaction(original_txn=txn, actor=self.hod_it, reason="Unauthorized")
        rev = reverse_fee_transaction(original_txn=txn, actor=self.admin, reason="Mistaken simulation entry")
        self.assertEqual(rev.transaction_type, FeeTransaction.TransactionType.REVERSAL)
        self.assertEqual(compute_account_financials(acct)["outstanding"], Decimal("50000.00"))
        # Cannot reverse same transaction twice
        with self.assertRaises(ValidationError):
            reverse_fee_transaction(original_txn=txn, actor=self.admin, reason="Double reverse")

    def test_due_date_reminders_and_financial_exports(self):
        acct2 = assign_fee_account_to_student(
            student=self.stu2, fee_structure=self.structure, actor=self.admin
        )
        sent = send_due_date_reminders(actor=self.admin)
        self.assertGreaterEqual(sent, 1)
        self.assertTrue(Notification.objects.filter(recipient=self.stu2_user).exists())

        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("fees:export_report", kwargs={"fmt": "csv"})).status_code, 200)
        pdf = self.client.get(reverse("fees:export_report", kwargs={"fmt": "pdf"}))
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))

        self.client.force_login(self.stu2_user)
        self.assertEqual(self.client.get(reverse("fees:export_report", kwargs={"fmt": "pdf"})).status_code, 403)
