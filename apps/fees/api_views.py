"""DRF serializers & API views for Campus360 Phase 7 Fee Management."""
from rest_framework import generics, serializers, status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404

from apps.accounts.models import User
from apps.fees.models import FeeStructure, FeeTransaction, StudentFeeAccount
from apps.fees.services import (
    compute_account_financials,
    process_simulated_payment,
    scope_fee_accounts_queryset,
)


class FeeStructureSerializer(serializers.ModelSerializer):
    course_code = serializers.CharField(source="course.code", read_only=True)
    gross_total = serializers.DecimalField(max_digits=10, decimal_places=2, read_only=True)

    class Meta:
        model = FeeStructure
        fields = [
            "id",
            "name",
            "course_code",
            "semester",
            "tuition_fee",
            "hostel_fee",
            "transport_fee",
            "examination_fee",
            "other_fee",
            "gross_total",
            "due_date",
        ]


class StudentFeeAccountSerializer(serializers.ModelSerializer):
    register_number = serializers.CharField(source="student.register_number", read_only=True)
    fee_name = serializers.CharField(source="fee_structure.name", read_only=True)
    financials = serializers.SerializerMethodField()

    class Meta:
        model = StudentFeeAccount
        fields = [
            "id",
            "register_number",
            "fee_name",
            "due_date",
            "status",
            "financials",
        ]

    def get_financials(self, obj):
        fin = compute_account_financials(obj)
        return {k: (str(v) if hasattr(v, "quantize") else v) for k, v in fin.items()}


class APIFeeAccountListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = StudentFeeAccountSerializer

    def get_queryset(self):
        return scope_fee_accounts_queryset(self.request.user)


class APIRecordFeePaymentView(APIView):
    """Authorized admin fee payment recording endpoint with idempotency deduplication."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not request.user or not request.user.is_authenticated or not request.user.is_institutional_admin:
            raise PermissionDenied("Only Institutional Admins can record official fee payments.")
        acct = scope_fee_accounts_queryset(request.user).filter(pk=pk).first()
        if acct is None:
            raise PermissionDenied("Not authorized to access this fee account.")

        try:
            txn = process_simulated_payment(
                account=acct,
                amount=request.data.get("amount"),
                payment_mode=request.data.get("payment_mode", FeeTransaction.PaymentMode.BANK_TRANSFER),
                idempotency_key=request.data.get("idempotency_key", ""),
                actor=request.user,
                payer_note=request.data.get("payer_note", ""),
                raw_extra_keys=request.data,
                request=request,
            )
        except ValidationError as exc:
            detail = "; ".join(exc.messages)
            code = status.HTTP_409_CONFLICT if "duplicate" in detail.lower() else status.HTTP_400_BAD_REQUEST
            return Response({"detail": detail}, status=code)

        return Response(
            {
                "receipt_number": txn.receipt_number,
                "amount": str(txn.amount),
                "payment_mode": txn.payment_mode,
                "reference_code": txn.reference_code,
            },
            status=status.HTTP_201_CREATED,
        )
