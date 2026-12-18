"""Fee financial calculations, simulated gateway, duplicate prevention, reversals & PDF receipts."""
import csv
import secrets
from decimal import Decimal, ROUND_HALF_UP

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.db.models import QuerySet
from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone
from fpdf import FPDF

from apps.accounts.models import AdminAuditLog, User
from apps.accounts.services import record_admin_audit
from apps.fees.models import FeeInstallment, FeeStructure, FeeTransaction, StudentFeeAccount
from apps.notifications.models import Notification
from apps.notifications.services import create_user_notification

FORBIDDEN_CARD_FIELDS = {"card_number", "pan", "cvv", "cvc", "expiry", "exp_month", "exp_year"}


def _safe_pdf(value) -> str:
    return ("" if value is None else str(value)).encode("latin-1", "replace").decode("latin-1")


def _generate_receipt_number() -> str:
    year = timezone.localdate().year
    prefix = f"RCPT-{year}-"
    seq = FeeTransaction.objects.filter(receipt_number__startswith=prefix).count() + 1
    while FeeTransaction.objects.filter(receipt_number=f"{prefix}{seq:04d}").exists():
        seq += 1
    return f"{prefix}{seq:04d}"


def scope_fee_accounts_queryset(user: User) -> QuerySet[StudentFeeAccount]:
    """Strictly scope StudentFeeAccount records to Admins, HOD (dept), Student owner, or Parent."""
    base = StudentFeeAccount.objects.select_related(
        "student",
        "student__user",
        "student__department",
        "student__course",
        "fee_structure",
        "fee_structure__semester",
    ).prefetch_related("installments", "transactions")
    if not user.is_authenticated:
        return base.none()
    if user.is_institutional_admin:
        return base
    if user.role == User.Role.HOD:
        return base.filter(student__department__hod=user)
    if user.role == User.Role.STUDENT:
        return base.filter(student__user=user)
    if user.role == User.Role.PARENT:
        return base.filter(student__parents__user=user).distinct()
    return base.none()


def compute_account_financials(account: StudentFeeAccount) -> dict:
    """Derive exact Decimal payment totals and outstanding balance directly from ledger entries."""
    txns = list(account.transactions.all())
    paid_sum = sum(
        (t.amount for t in txns if t.transaction_type == FeeTransaction.TransactionType.PAYMENT),
        Decimal("0.00"),
    )
    adj_sum = sum(
        (t.amount for t in txns if t.transaction_type == FeeTransaction.TransactionType.ADJUSTMENT),
        Decimal("0.00"),
    )
    rev_sum = sum(
        (t.amount for t in txns if t.transaction_type == FeeTransaction.TransactionType.REVERSAL),
        Decimal("0.00"),
    )

    net_paid = max(Decimal("0.00"), (paid_sum + adj_sum - rev_sum)).quantize(Decimal("0.01"))
    net_payable = account.net_payable
    outstanding = max(Decimal("0.00"), (net_payable - net_paid)).quantize(Decimal("0.01"))
    is_overdue = outstanding > Decimal("0.00") and timezone.localdate() > account.due_date

    return {
        "gross_fee": account.gross_fee,
        "scholarship": account.scholarship_adjustment,
        "net_payable": net_payable,
        "net_paid": net_paid,
        "outstanding": outstanding,
        "is_overdue": is_overdue,
    }


def sync_account_status(account: StudentFeeAccount) -> StudentFeeAccount:
    fin = compute_account_financials(account)
    if fin["outstanding"] <= Decimal("0.00"):
        new_status = StudentFeeAccount.Status.PAID
    elif fin["is_overdue"]:
        new_status = StudentFeeAccount.Status.OVERDUE
    elif fin["net_paid"] > Decimal("0.00"):
        new_status = StudentFeeAccount.Status.PARTIAL
    else:
        new_status = StudentFeeAccount.Status.UNPAID
    if account.status != new_status:
        account.status = new_status
        account.save(update_fields=["status", "updated_at"])
    return account


@transaction.atomic
def assign_fee_account_to_student(
    *,
    student,
    fee_structure: FeeStructure,
    include_hostel: bool = False,
    include_transport: bool = False,
    scholarship_adjustment: Decimal = Decimal("0.00"),
    scholarship_notes: str = "",
    actor: User | None = None,
    request=None,
) -> StudentFeeAccount:
    """Create or update a StudentFeeAccount with automatic installment breakdown."""
    tuition = fee_structure.tuition_fee
    hostel = fee_structure.hostel_fee if include_hostel else Decimal("0.00")
    transport = fee_structure.transport_fee if include_transport else Decimal("0.00")
    exam = fee_structure.examination_fee
    other = fee_structure.other_fee
    gross = tuition + hostel + transport + exam + other

    if scholarship_adjustment < 0 or scholarship_adjustment > gross:
        raise ValidationError("Scholarship adjustment must be between 0.00 and gross semester fee.")

    acct, created = StudentFeeAccount.objects.update_or_create(
        student=student,
        fee_structure=fee_structure,
        defaults={
            "tuition_amount": tuition,
            "hostel_amount": hostel,
            "transport_amount": transport,
            "examination_amount": exam,
            "other_amount": other,
            "scholarship_adjustment": scholarship_adjustment,
            "scholarship_notes": scholarship_notes.strip(),
            "due_date": fee_structure.due_date,
        },
    )

    if created or not acct.installments.exists():
        acct.installments.all().delete()
        count = fee_structure.installment_count if fee_structure.allow_installments else 1
        net = acct.net_payable
        if net > Decimal("0.00"):
            per_inst = (net / Decimal(count)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            remainder = net - (per_inst * Decimal(count))
            for idx in range(1, count + 1):
                amt = per_inst + (remainder if idx == count else Decimal("0.00"))
                if amt > 0:
                    FeeInstallment.objects.create(
                        fee_account=acct,
                        installment_number=idx,
                        title=f"Installment {idx} of {count}",
                        amount_due=amt,
                        due_date=fee_structure.due_date,
                    )

    sync_account_status(acct)
    if actor is not None:
        record_admin_audit(
            request,
            actor=actor,
            action=AdminAuditLog.Action.CREATE if created else AdminAuditLog.Action.UPDATE,
            target_model="StudentFeeAccount",
            target_id=str(acct.pk),
            summary=f"Assigned {fee_structure.name} to {student.register_number} (Net: {acct.net_payable})",
        )
    return acct


@transaction.atomic
def process_simulated_payment(
    *,
    account: StudentFeeAccount,
    amount: Decimal,
    payment_mode: str,
    idempotency_key: str,
    actor: User,
    payer_note: str = "",
    raw_extra_keys: dict | None = None,
    request=None,
) -> FeeTransaction:
    """Record a simulated payment atomically, rejecting card details, overpayments, and duplicates."""
    if raw_extra_keys:
        found_card_keys = FORBIDDEN_CARD_FIELDS.intersection({str(k).lower() for k in raw_extra_keys.keys()})
        if found_card_keys:
            raise ValidationError("Raw card details are strictly forbidden and never accepted or stored.")

    clean_key = (idempotency_key or "").strip()
    if not clean_key:
        raise ValidationError("Missing idempotency token for payment deduplication.")

    if FeeTransaction.objects.filter(idempotency_key=clean_key).exists():
        raise ValidationError("Duplicate payment detected and blocked (this payment request was already processed).")

    if amount is None or Decimal(amount) <= Decimal("0.00"):
        raise ValidationError("Payment amount must be greater than zero.")
    amount_dec = Decimal(amount).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    locked_acct = StudentFeeAccount.objects.select_for_update().get(pk=account.pk)
    fin = compute_account_financials(locked_acct)
    if fin["outstanding"] <= Decimal("0.00"):
        raise ValidationError("This fee account is already paid in full.")
    if amount_dec > fin["outstanding"]:
        raise ValidationError(f"Payment amount ({amount_dec}) exceeds outstanding balance ({fin['outstanding']}).")

    is_sim = payment_mode in {
        FeeTransaction.PaymentMode.SIMULATED_UPI,
        FeeTransaction.PaymentMode.SIMULATED_NETBANKING,
        FeeTransaction.PaymentMode.SIMULATED_CARD_TOKEN,
    }
    ref_code = f"SIM-{secrets.token_hex(4).upper()}" if is_sim else f"TXN-{secrets.token_hex(4).upper()}"
    reason_note = payer_note.strip()[:200] if payer_note else "Simulated Demonstration Gateway Payment"

    try:
        txn = FeeTransaction.objects.create(
            fee_account=locked_acct,
            receipt_number=_generate_receipt_number(),
            transaction_type=FeeTransaction.TransactionType.PAYMENT,
            amount=amount_dec,
            payment_mode=payment_mode,
            is_simulated=is_sim,
            idempotency_key=clean_key,
            status=FeeTransaction.LedgerStatus.COMPLETED,
            correction_reason=reason_note,
            reference_code=ref_code,
            recorded_by=actor,
        )
    except IntegrityError:
        raise ValidationError("Duplicate payment request blocked by ledger uniqueness check.")

    sync_account_status(locked_acct)

    receipt_url = reverse("fees:account_detail", kwargs={"pk": locked_acct.pk})
    create_user_notification(
        recipient=locked_acct.student.user,
        title=f"{'[SIMULATED] ' if is_sim else ''}Fee Receipt {txn.receipt_number}",
        message=f"Recorded {txn.amount} towards {locked_acct.fee_structure.name}.",
        notification_type=Notification.NotificationType.SYSTEM,
        event_type=Notification.EventType.PAYMENT_CONFIRMATION,
        event_key=f"payment_conf:{txn.pk}",
        link_url=receipt_url,
    )
    record_admin_audit(
        request,
        actor=actor,
        action=AdminAuditLog.Action.CREATE,
        target_model="FeeTransaction",
        target_id=str(txn.pk),
        summary=f"{'Simulated ' if is_sim else ''}Payment {txn.receipt_number}: {txn.amount} ({locked_acct.student.register_number})",
    )
    return txn


@transaction.atomic
def reverse_fee_transaction(
    *,
    original_txn: FeeTransaction,
    actor: User,
    reason: str,
    request=None,
) -> FeeTransaction:
    """Authorized institutional Admin reversal appending an immutable REVERSAL ledger row."""
    if not actor.is_institutional_admin:
        raise PermissionDenied("Only Institutional Admins can authorize fee transaction reversals.")
    if original_txn.transaction_type != FeeTransaction.TransactionType.PAYMENT:
        raise ValidationError("Only payment entries can be reversed.")
    if original_txn.status == FeeTransaction.LedgerStatus.REVERSED or hasattr(original_txn, "reversal_entry"):
        raise ValidationError("This transaction has already been reversed.")
    clean_reason = (reason or "").strip()
    if not clean_reason:
        raise ValidationError("An audit reason is required to reverse a financial transaction.")

    reversal = FeeTransaction.objects.create(
        fee_account=original_txn.fee_account,
        receipt_number=_generate_receipt_number(),
        transaction_type=FeeTransaction.TransactionType.REVERSAL,
        amount=original_txn.amount,
        payment_mode=original_txn.payment_mode,
        is_simulated=original_txn.is_simulated,
        idempotency_key=f"REV-{original_txn.pk}",
        status=FeeTransaction.LedgerStatus.COMPLETED,
        reversed_transaction=original_txn,
        correction_reason=f"Reversal of {original_txn.receipt_number}: {clean_reason}"[:255],
        reference_code=f"REV-{original_txn.reference_code}"[:64],
        recorded_by=actor,
    )
    original_txn.status = FeeTransaction.LedgerStatus.REVERSED
    original_txn.save(update_fields=["status"])

    sync_account_status(original_txn.fee_account)

    record_admin_audit(
        request,
        actor=actor,
        action=AdminAuditLog.Action.UPDATE,
        target_model="FeeTransaction",
        target_id=str(original_txn.pk),
        summary=f"Reversed receipt {original_txn.receipt_number} via {reversal.receipt_number}: {clean_reason}",
    )
    return reversal


def send_due_date_reminders(*, actor: User) -> int:
    """Send automated due/overdue notifications for unpaid/partial fee accounts."""
    today = timezone.localdate()
    accounts = StudentFeeAccount.objects.select_related(
        "student__user", "fee_structure"
    ).prefetch_related("student__parents__user", "transactions")

    sent = 0
    for acct in accounts:
        sync_account_status(acct)
        fin = compute_account_financials(acct)
        if fin["outstanding"] <= Decimal("0.00"):
            continue
        days_left = (acct.due_date - today).days
        if days_left > 7:
            continue
        if acct.last_reminded_at and acct.last_reminded_at.date() == today:
            continue

        link = reverse("fees:account_detail", kwargs={"pk": acct.pk})
        urgency = "OVERDUE" if days_left < 0 else f"Due in {days_left} day(s)"
        create_user_notification(
            recipient=acct.student.user,
            title=f"Fee Payment Reminder ({urgency})",
            message=f"Outstanding balance of INR {fin['outstanding']} for {acct.fee_structure.name} (Due {acct.due_date}).",
            notification_type=Notification.NotificationType.SYSTEM,
            event_type=Notification.EventType.FEE_DUE,
            event_key=f"fee_due:{acct.pk}:{today.isoformat()}",
            link_url=link,
        )
        for parent in acct.student.parents.all():
            create_user_notification(
                recipient=parent.user,
                title=f"[Ward Fee Reminder] {acct.student.register_number} ({urgency})",
                message=f"Outstanding balance: INR {fin['outstanding']} for {acct.fee_structure.name}.",
                notification_type=Notification.NotificationType.SYSTEM,
                event_type=Notification.EventType.FEE_DUE,
                event_key=f"fee_due:{acct.pk}:{today.isoformat()}:parent:{parent.pk}",
                link_url=link,
            )
        acct.last_reminded_at = timezone.now()
        acct.save(update_fields=["last_reminded_at", "updated_at"])
        sent += 1
    return sent


def build_fee_receipt_pdf_bytes(txn: FeeTransaction) -> bytes:
    """Generate downloadable PDF fee receipt explicitly labeled when simulated."""
    acct = txn.fee_account
    fin = compute_account_financials(acct)

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=14)
    pdf.add_page()

    pdf.set_fill_color(15, 23, 42)
    pdf.rect(0, 0, 210, 28, style="F")
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 14)
    pdf.set_xy(12, 6)
    title_txt = "CAMPUS360 FEE RECEIPT (SIMULATED DEMO PAYMENT)" if txn.is_simulated else "CAMPUS360 OFFICIAL FEE RECEIPT"
    pdf.cell(0, 7, title_txt, new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_x(12)
    pdf.cell(0, 5, _safe_pdf(f"Receipt No: {txn.receipt_number} | Ref: {txn.reference_code} | Date: {txn.created_at:%Y-%m-%d %H:%M}"))

    pdf.set_y(34)
    pdf.set_text_color(15, 23, 42)
    if txn.is_simulated:
        pdf.set_fill_color(254, 243, 199)
        pdf.set_font("Helvetica", "B", 9)
        pdf.cell(0, 8, "SIMULATED GATEWAY TRANSACTION - FOR ACADEMIC DEMONSTRATION ONLY (NO REAL FUNDS CHARGED)", border=1, fill=True, align="C", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(95, 6, _safe_pdf(f"Student: {acct.student.user.full_name}"))
    pdf.cell(95, 6, _safe_pdf(f"Register No: {acct.student.register_number}"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(95, 6, _safe_pdf(f"Fee Schedule: {acct.fee_structure.name}"))
    pdf.cell(95, 6, _safe_pdf(f"Payment Mode: {txn.get_payment_mode_display()}"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)

    rows = [
        ("Tuition Fee", acct.tuition_amount),
        ("Hostel Fee", acct.hostel_amount),
        ("Transport Fee", acct.transport_amount),
        ("Examination Fee", acct.examination_amount),
        ("Other Fee", acct.other_amount),
        ("Scholarship Adjustment (-)", -acct.scholarship_adjustment),
        ("Net Payable", fin["net_payable"]),
        (f"Transaction ({txn.get_transaction_type_display()}) [{txn.status}]", txn.amount),
        ("Remaining Balance", fin["outstanding"]),
    ]
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_fill_color(79, 70, 229)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(135, 7, "Description", border=1, fill=True)
    pdf.cell(55, 7, "Amount (INR)", border=1, fill=True, align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.set_text_color(15, 23, 42)
    pdf.set_font("Helvetica", "", 9)
    for label, val in rows:
        pdf.cell(135, 6.5, _safe_pdf(label), border=1)
        pdf.cell(55, 6.5, f"{val:.2f}", border=1, align="R", new_x="LMARGIN", new_y="NEXT")

    return bytes(pdf.output())


def build_financial_report_pdf_bytes(accounts) -> bytes:
    """Export scoped semester fee collection and outstanding balance PDF report."""
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()

    pdf.set_fill_color(15, 23, 42)
    pdf.rect(0, 0, 297, 22, style="F")
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 13)
    pdf.set_xy(10, 6)
    pdf.cell(0, 6, "CAMPUS360 FINANCIAL COLLECTION & OUTSTANDING REPORT", new_x="LMARGIN", new_y="NEXT")

    pdf.set_y(28)
    pdf.set_fill_color(79, 70, 229)
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", "B", 8)
    cols = [("Reg No", 26), ("Student", 54), ("Fee Schedule", 62), ("Gross", 26), ("Scholarship", 26), ("Paid", 26), ("Balance", 26), ("Status", 28)]
    for h, w in cols:
        pdf.cell(w, 7, h, border=1, fill=True)
    pdf.ln()

    pdf.set_text_color(15, 23, 42)
    pdf.set_font("Helvetica", "", 8)
    for acct in accounts:
        fin = compute_account_financials(acct)
        pdf.cell(26, 6, _safe_pdf(acct.student.register_number), border=1)
        pdf.cell(54, 6, _safe_pdf(acct.student.user.full_name[:28]), border=1)
        pdf.cell(62, 6, _safe_pdf(acct.fee_structure.name[:32]), border=1)
        pdf.cell(26, 6, f"{fin['gross_fee']:.2f}", border=1)
        pdf.cell(26, 6, f"{fin['scholarship']:.2f}", border=1)
        pdf.cell(26, 6, f"{fin['net_paid']:.2f}", border=1)
        pdf.cell(26, 6, f"{fin['outstanding']:.2f}", border=1)
        pdf.cell(28, 6, _safe_pdf(acct.get_status_display()), border=1, new_x="LMARGIN", new_y="NEXT")

    return bytes(pdf.output())


def build_financial_csv_response(accounts) -> HttpResponse:
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = 'attachment; filename="campus360_fee_report.csv"'
    writer = csv.writer(resp)
    writer.writerow(["Register Number", "Student Name", "Fee Structure", "Gross Fee", "Scholarship", "Net Payable", "Paid", "Outstanding", "Due Date", "Status"])
    for acct in accounts:
        fin = compute_account_financials(acct)
        writer.writerow([
            acct.student.register_number,
            acct.student.user.full_name,
            acct.fee_structure.name,
            f"{fin['gross_fee']:.2f}",
            f"{fin['scholarship']:.2f}",
            f"{fin['net_payable']:.2f}",
            f"{fin['net_paid']:.2f}",
            f"{fin['outstanding']:.2f}",
            acct.due_date.isoformat(),
            acct.status,
        ])
    return resp
