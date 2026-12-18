"""Forms for Fee Structure Setup, Student Account Assignment & Authorized Fee Payment Recording."""
from decimal import Decimal

from django import forms
from django.core.exceptions import ValidationError

from apps.academics.models import AcademicYear, Course, Department, Semester
from apps.fees.models import FeeStructure, FeeTransaction
from apps.students.models import StudentProfile


class FeeStructureForm(forms.ModelForm):
    class Meta:
        model = FeeStructure
        fields = [
            "name",
            "academic_year",
            "semester",
            "department",
            "course",
            "tuition_fee",
            "hostel_fee",
            "transport_fee",
            "examination_fee",
            "other_fee",
            "due_date",
            "allow_installments",
            "installment_count",
            "is_active",
        ]
        widgets = {"due_date": forms.DateInput(attrs={"type": "date"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["academic_year"].queryset = AcademicYear.objects.filter(is_archived=False)
        self.fields["semester"].queryset = Semester.objects.filter(is_archived=False)
        self.fields["department"].queryset = Department.objects.filter(is_archived=False, is_active=True)
        self.fields["course"].queryset = Course.objects.filter(is_archived=False, is_active=True)


class AssignStudentFeeForm(forms.Form):
    """Assign a semester FeeStructure to a student with optional hostel/transport & scholarship waiver."""

    student = forms.ModelChoiceField(queryset=StudentProfile.objects.filter(is_archived=False).select_related("user"))
    fee_structure = forms.ModelChoiceField(queryset=FeeStructure.objects.filter(is_active=True))
    include_hostel = forms.BooleanField(required=False, initial=False)
    include_transport = forms.BooleanField(required=False, initial=False)
    scholarship_adjustment = forms.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.00"), initial=Decimal("0.00"))
    scholarship_notes = forms.CharField(max_length=200, required=False)


class RecordFeePaymentForm(forms.Form):
    """Authorized institutional fee payment recording form — never collects or stores card numbers."""

    amount = forms.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal("0.01"))
    payment_mode = forms.ChoiceField(
        choices=[
            (FeeTransaction.PaymentMode.BANK_TRANSFER, "Bank Transfer / NEFT / RTGS"),
            (FeeTransaction.PaymentMode.CHALLAN, "Institutional Cash / Challan"),
        ]
    )
    idempotency_key = forms.CharField(max_length=80, widget=forms.HiddenInput())
    payer_note = forms.CharField(max_length=64, required=False, label="Reference / Receipt Note (Optional)")

    def clean_payer_note(self):
        note = (self.cleaned_data.get("payer_note") or "").strip()
        digits_only = "".join(ch for ch in note if ch.isdigit())
        if len(digits_only) >= 12:
            raise ValidationError("Do not enter raw card or bank account numbers.")
        return note
