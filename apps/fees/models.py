"""Database models for Campus360 Phase 7 Fee Management & Immutable Ledger."""
import uuid
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

from apps.academics.models import AcademicYear, Course, Department, Semester
from apps.students.models import StudentProfile


class FeeStructure(models.Model):
    """Semester fee structure defining tuition, hostel, transport & examination fee heads."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=150)
    academic_year = models.ForeignKey(AcademicYear, on_delete=models.PROTECT, related_name="fee_structures")
    semester = models.ForeignKey(Semester, on_delete=models.PROTECT, related_name="fee_structures")
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="fee_structures")
    course = models.ForeignKey(Course, on_delete=models.PROTECT, related_name="fee_structures")

    tuition_fee = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    hostel_fee = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    transport_fee = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    examination_fee = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    other_fee = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))

    due_date = models.DateField(db_index=True)
    allow_installments = models.BooleanField(default=True)
    installment_count = models.PositiveSmallIntegerField(default=2)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-due_date", "course__code"]
        constraints = [
            models.UniqueConstraint(fields=["course", "semester"], name="uniq_fee_struct_course_sem"),
            models.CheckConstraint(condition=Q(tuition_fee__gte=0), name="chk_fee_tuition_nonneg"),
            models.CheckConstraint(condition=Q(hostel_fee__gte=0), name="chk_fee_hostel_nonneg"),
            models.CheckConstraint(condition=Q(transport_fee__gte=0), name="chk_fee_transport_nonneg"),
            models.CheckConstraint(condition=Q(examination_fee__gte=0), name="chk_fee_exam_nonneg"),
            models.CheckConstraint(condition=Q(other_fee__gte=0), name="chk_fee_other_nonneg"),
        ]

    @property
    def gross_total(self) -> Decimal:
        return (
            self.tuition_fee + self.hostel_fee + self.transport_fee + self.examination_fee + self.other_fee
        ).quantize(Decimal("0.01"))

    def clean(self) -> None:
        if self.installment_count < 1 or self.installment_count > 6:
            raise ValidationError({"installment_count": "Installment count must be between 1 and 6."})
        for field_name in ["tuition_fee", "hostel_fee", "transport_fee", "examination_fee", "other_fee"]:
            val = getattr(self, field_name)
            if val is not None and val < 0:
                raise ValidationError({field_name: "Fee amounts cannot be negative."})

    def __str__(self) -> str:
        return f"{self.course.code} • Sem {self.semester.number} ({self.name})"


class StudentFeeAccount(models.Model):
    """Per-student itemized semester fee ledger with scholarship adjustment and due tracking."""

    class Status(models.TextChoices):
        UNPAID = "UNPAID", "Unpaid"
        PARTIAL = "PARTIAL", "Partially Paid"
        PAID = "PAID", "Paid in Full"
        OVERDUE = "OVERDUE", "Overdue"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    student = models.ForeignKey(StudentProfile, on_delete=models.CASCADE, related_name="fee_accounts")
    fee_structure = models.ForeignKey(FeeStructure, on_delete=models.PROTECT, related_name="student_accounts")

    tuition_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    hostel_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    transport_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    examination_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    other_amount = models.DecimalField(max_digits=10, decimal_places=2, default=Decimal("0.00"))
    scholarship_adjustment = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal("0.00"),
        help_text="Approved scholarship/merit waiver deducted from gross fee.",
    )
    scholarship_notes = models.CharField(max_length=200, blank=True)

    due_date = models.DateField(db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.UNPAID, db_index=True)
    last_reminded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-due_date", "student__register_number"]
        indexes = [
            models.Index(fields=["status", "due_date"], name="idx_fee_acct_status_due"),
        ]
        constraints = [
            models.UniqueConstraint(fields=["student", "fee_structure"], name="uniq_fee_acct_stu_struct"),
            models.CheckConstraint(condition=Q(scholarship_adjustment__gte=0), name="chk_fee_scholarship_nonneg"),
        ]

    @property
    def gross_fee(self) -> Decimal:
        return (
            self.tuition_amount
            + self.hostel_amount
            + self.transport_amount
            + self.examination_amount
            + self.other_amount
        ).quantize(Decimal("0.01"))

    @property
    def net_payable(self) -> Decimal:
        return max(Decimal("0.00"), (self.gross_fee - self.scholarship_adjustment)).quantize(Decimal("0.01"))

    def clean(self) -> None:
        if self.scholarship_adjustment is not None and self.scholarship_adjustment < 0:
            raise ValidationError({"scholarship_adjustment": "Scholarship adjustment cannot be negative."})
        if self.scholarship_adjustment is not None and self.scholarship_adjustment > self.gross_fee:
            raise ValidationError({"scholarship_adjustment": "Scholarship adjustment cannot exceed total gross fee."})

    def __str__(self) -> str:
        return f"{self.student.register_number} • {self.fee_structure.name} [{self.status}]"


class FeeInstallment(models.Model):
    """Scheduled installment milestone for a StudentFeeAccount."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    fee_account = models.ForeignKey(StudentFeeAccount, on_delete=models.CASCADE, related_name="installments")
    installment_number = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=100)
    amount_due = models.DecimalField(max_digits=10, decimal_places=2)
    due_date = models.DateField(db_index=True)

    class Meta:
        ordering = ["installment_number", "due_date"]
        constraints = [
            models.UniqueConstraint(fields=["fee_account", "installment_number"], name="uniq_fee_inst_acct_num"),
            models.CheckConstraint(condition=Q(amount_due__gt=0), name="chk_fee_inst_amt_pos"),
        ]

    def __str__(self) -> str:
        return f"{self.fee_account.student.register_number} • Inst #{self.installment_number}: {self.amount_due}"


class FeeTransaction(models.Model):
    """Immutable append-only ledger of payments, reversals, and authorized adjustments (NO card data)."""

    class TransactionType(models.TextChoices):
        PAYMENT = "PAYMENT", "Payment"
        REVERSAL = "REVERSAL", "Authorized Reversal"
        ADJUSTMENT = "ADJUSTMENT", "Authorized Correction"

    class PaymentMode(models.TextChoices):
        SIMULATED_UPI = "SIMULATED_UPI", "Simulated UPI Gateway"
        SIMULATED_NETBANKING = "SIMULATED_NETBANKING", "Simulated NetBanking"
        SIMULATED_CARD_TOKEN = "SIMULATED_CARD_TOKEN", "Simulated Card Token (No Card Stored)"
        CHALLAN = "CHALLAN", "Institutional Cash/Challan"
        BANK_TRANSFER = "BANK_TRANSFER", "Bank NEFT/RTGS"

    class LedgerStatus(models.TextChoices):
        COMPLETED = "COMPLETED", "Completed"
        REVERSED = "REVERSED", "Reversed"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    fee_account = models.ForeignKey(StudentFeeAccount, on_delete=models.CASCADE, related_name="transactions")
    receipt_number = models.CharField(max_length=32, unique=True, db_index=True)
    transaction_type = models.CharField(
        max_length=16,
        choices=TransactionType.choices,
        default=TransactionType.PAYMENT,
        db_index=True,
    )
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    payment_mode = models.CharField(max_length=24, choices=PaymentMode.choices, default=PaymentMode.SIMULATED_UPI)
    is_simulated = models.BooleanField(
        default=True,
        help_text="Explicitly labels payments executed via the demonstration simulated gateway.",
    )
    idempotency_key = models.CharField(
        max_length=80,
        unique=True,
        db_index=True,
        help_text="Prevents duplicate submission or double-charging.",
    )
    status = models.CharField(max_length=16, choices=LedgerStatus.choices, default=LedgerStatus.COMPLETED, db_index=True)

    reversed_transaction = models.OneToOneField(
        "self",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reversal_entry",
    )
    correction_reason = models.CharField(max_length=255, blank=True)
    reference_code = models.CharField(max_length=64, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        on_delete=models.SET_NULL,
        related_name="recorded_fee_transactions",
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        constraints = [
            models.CheckConstraint(condition=Q(amount__gt=0), name="chk_fee_txn_amount_pos"),
        ]

    def clean(self) -> None:
        if self.amount is not None and self.amount <= 0:
            raise ValidationError({"amount": "Transaction amount must be greater than zero."})

    def __str__(self) -> str:
        sim_tag = " [SIMULATED]" if self.is_simulated else ""
        return f"{self.receipt_number} • {self.transaction_type} {self.amount}{sim_tag}"
