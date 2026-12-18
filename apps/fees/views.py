"""Role-scoped views for Fee Management, Simulated Payment Gateway, Receipts & Financial Reports."""
import uuid
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views import View
from django.views.generic import ListView, TemplateView

from apps.accounts.models import User
from apps.accounts.permissions import InstitutionalAdminRequiredMixin, RoleRequiredMixin
from apps.fees.forms import AssignStudentFeeForm, FeeStructureForm, RecordFeePaymentForm
from apps.fees.models import FeeStructure, FeeTransaction, StudentFeeAccount
from apps.fees.services import (
    assign_fee_account_to_student,
    build_fee_receipt_pdf_bytes,
    build_financial_csv_response,
    build_financial_report_pdf_bytes,
    compute_account_financials,
    process_simulated_payment,
    reverse_fee_transaction,
    scope_fee_accounts_queryset,
    send_due_date_reminders,
    sync_account_status,
)


class FeeIndexView(View):
    def get(self, request):
        if request.user.is_institutional_admin:
            return redirect("fees:admin_dashboard")
        return redirect("fees:accounts")


class FeeAccountListView(ListView):
    """Scoped Student/Parent/HOD/Admin fee ledger overview."""

    model = StudentFeeAccount
    template_name = "fees/account_list.html"
    context_object_name = "accounts"
    paginate_by = 15

    def get_queryset(self):
        qs = scope_fee_accounts_queryset(self.request.user)
        status_f = self.request.GET.get("status", "").strip()
        if status_f:
            qs = qs.filter(status=status_f)
        return qs

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        enriched = []
        for acct in ctx["accounts"]:
            sync_account_status(acct)
            enriched.append({"account": acct, "fin": compute_account_financials(acct)})
        ctx["enriched_accounts"] = enriched
        ctx["status_choices"] = StudentFeeAccount.Status.choices
        ctx["selected_status"] = self.request.GET.get("status", "")
        return ctx


class FeeAccountDetailView(View):
    """Detailed semester fee breakdown, installments, simulated gateway checkout & immutable ledger."""

    template_name = "fees/account_detail.html"

    def _get_scoped_account(self, user: User, pk) -> StudentFeeAccount:
        acct = scope_fee_accounts_queryset(user).filter(pk=pk).first()
        if acct is None:
            raise PermissionDenied("You are not authorized to view this student's fee account.")
        sync_account_status(acct)
        return acct

    def _context(self, request, acct: StudentFeeAccount, payment_form=None):
        fin = compute_account_financials(acct)
        if payment_form is None:
            payment_form = RecordFeePaymentForm(
                initial={
                    "amount": fin["outstanding"] if fin["outstanding"] > 0 else Decimal("0.01"),
                    "idempotency_key": uuid.uuid4().hex,
                }
            )
        can_record_payment = (
            fin["outstanding"] > Decimal("0.00")
            and request.user.is_authenticated
            and request.user.is_institutional_admin
        )
        return {
            "account": acct,
            "fin": fin,
            "installments": acct.installments.all(),
            "transactions": acct.transactions.select_related("recorded_by", "reversed_transaction").all(),
            "payment_form": payment_form,
            "can_pay": can_record_payment,
        }

    def get(self, request, pk):
        acct = self._get_scoped_account(request.user, pk)
        return render(request, self.template_name, self._context(request, acct))

    def post(self, request, pk):
        acct = self._get_scoped_account(request.user, pk)
        action_kind = request.POST.get("action_kind", "pay")

        if action_kind == "reverse":
            if not request.user.is_institutional_admin:
                raise PermissionDenied("Only Institutional Admins can reverse fee transactions.")
            txn = get_object_or_404(FeeTransaction, pk=request.POST.get("txn_id"), fee_account=acct)
            try:
                rev = reverse_fee_transaction(
                    original_txn=txn,
                    actor=request.user,
                    reason=request.POST.get("correction_reason", ""),
                    request=request,
                )
                messages.warning(request, f"Reversed receipt {txn.receipt_number} via {rev.receipt_number}.")
            except ValidationError as exc:
                messages.error(request, "; ".join(exc.messages))
            return redirect("fees:account_detail", pk=acct.pk)

        if not request.user.is_institutional_admin:
            raise PermissionDenied("Only authorized Institutional Admins can record fee payments.")

        form = RecordFeePaymentForm(request.POST)
        if not form.is_valid():
            return render(request, self.template_name, self._context(request, acct, form), status=400)

        try:
            txn = process_simulated_payment(
                account=acct,
                amount=form.cleaned_data["amount"],
                payment_mode=form.cleaned_data["payment_mode"],
                idempotency_key=form.cleaned_data["idempotency_key"],
                actor=request.user,
                payer_note=form.cleaned_data.get("payer_note", ""),
                raw_extra_keys=request.POST,
                request=request,
            )
            messages.success(
                request,
                f"Recorded INR {txn.amount} — Receipt {txn.receipt_number} issued.",
            )
            return redirect("fees:account_detail", pk=acct.pk)
        except ValidationError as exc:
            messages.error(request, "; ".join(exc.messages))
            return render(request, self.template_name, self._context(request, acct, form), status=400)


class FeeReceiptPDFView(View):
    """Download simulated/official PDF fee receipt gated by account authorization."""

    def get(self, request, pk):
        txn = get_object_or_404(FeeTransaction.objects.select_related("fee_account", "fee_account__student"), pk=pk)
        if not scope_fee_accounts_queryset(request.user).filter(pk=txn.fee_account_id).exists():
            raise PermissionDenied("You are not authorized to download this fee receipt.")
        pdf_bytes = build_fee_receipt_pdf_bytes(txn)
        response = HttpResponse(pdf_bytes, content_type="application/pdf")
        response["Content-Disposition"] = f'attachment; filename="receipt_{txn.receipt_number}.pdf"'
        return response


class FeeAdminDashboardView(RoleRequiredMixin, TemplateView):
    """Institutional Financial Dashboard, Fee Assignment, Reminders & Report Exports."""

    allowed_roles = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD)
    template_name = "fees/admin_dashboard.html"

    def get_context_data(self, **kwargs):
        ctx = super().get_context_data(**kwargs)
        accounts = list(scope_fee_accounts_queryset(self.request.user))
        total_expected = Decimal("0.00")
        total_collected = Decimal("0.00")
        total_scholarship = Decimal("0.00")
        overdue_count = 0

        enriched = []
        status_counts = {k: 0 for k, _ in StudentFeeAccount.Status.choices}
        for acct in accounts:
            sync_account_status(acct)
            fin = compute_account_financials(acct)
            total_expected += fin["net_payable"]
            total_collected += fin["net_paid"]
            total_scholarship += fin["scholarship"]
            if fin["is_overdue"]:
                overdue_count += 1
            status_counts[acct.status] = status_counts.get(acct.status, 0) + 1
            enriched.append({"account": acct, "fin": fin})

        ctx["enriched_accounts"] = enriched
        ctx["total_expected"] = total_expected
        ctx["total_collected"] = total_collected
        ctx["total_outstanding"] = max(Decimal("0.00"), total_expected - total_collected)
        ctx["total_scholarship"] = total_scholarship
        ctx["overdue_count"] = overdue_count
        ctx["assign_form"] = AssignStudentFeeForm()
        ctx["status_chart"] = {
            "type": "doughnut",
            "labels": [StudentFeeAccount.Status(k).label for k in status_counts],
            "datasets": [{"label": "Accounts", "data": list(status_counts.values())}],
        }
        return ctx

    def post(self, request):
        action = request.POST.get("action")
        if action == "send_reminders":
            if not request.user.is_institutional_admin:
                raise PermissionDenied("Only Institutional Admins can dispatch batch due-date reminders.")
            cnt = send_due_date_reminders(actor=request.user)
            messages.success(request, f"Dispatched fee due reminders for {cnt} student account(s).")
            return redirect("fees:admin_dashboard")

        if action == "assign_fee":
            if not request.user.is_institutional_admin:
                raise PermissionDenied("Only Institutional Admins can assign fee structures.")
            form = AssignStudentFeeForm(request.POST)
            if form.is_valid():
                try:
                    acct = assign_fee_account_to_student(
                        student=form.cleaned_data["student"],
                        fee_structure=form.cleaned_data["fee_structure"],
                        include_hostel=form.cleaned_data["include_hostel"],
                        include_transport=form.cleaned_data["include_transport"],
                        scholarship_adjustment=form.cleaned_data["scholarship_adjustment"],
                        scholarship_notes=form.cleaned_data.get("scholarship_notes", ""),
                        actor=request.user,
                        request=request,
                    )
                    messages.success(request, f"Assigned fee account for {acct.student.register_number}.")
                except ValidationError as exc:
                    messages.error(request, "; ".join(exc.messages))
            else:
                messages.error(request, f"Invalid assignment: {form.errors.as_text()}")
        return redirect("fees:admin_dashboard")


class FeeStructureManageView(InstitutionalAdminRequiredMixin, View):
    """Create and inspect semester FeeStructures."""

    template_name = "fees/structures.html"

    def get(self, request):
        return render(
            request,
            self.template_name,
            {
                "structures": FeeStructure.objects.select_related("course", "semester", "department").all(),
                "form": FeeStructureForm(),
            },
        )

    def post(self, request):
        form = FeeStructureForm(request.POST)
        if form.is_valid():
            fs = form.save()
            messages.success(request, f"Saved semester fee structure '{fs.name}'.")
            return redirect("fees:structures")
        return render(
            request,
            self.template_name,
            {
                "structures": FeeStructure.objects.select_related("course", "semester", "department").all(),
                "form": form,
            },
            status=400,
        )


class FeeFinancialExportView(RoleRequiredMixin, View):
    """Download scoped financial report as PDF or CSV."""

    allowed_roles = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD)

    def get(self, request, fmt: str):
        accounts = list(scope_fee_accounts_queryset(request.user))
        if fmt == "csv":
            return build_financial_csv_response(accounts)
        pdf_bytes = build_financial_report_pdf_bytes(accounts)
        resp = HttpResponse(pdf_bytes, content_type="application/pdf")
        resp["Content-Disposition"] = 'attachment; filename="campus360_financial_report.pdf"'
        return resp
