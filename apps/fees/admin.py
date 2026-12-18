"""Django admin registrations for Campus360 Phase 7 Fee Management."""
from django.contrib import admin

from apps.fees.models import FeeInstallment, FeeStructure, FeeTransaction, StudentFeeAccount


class FeeInstallmentInline(admin.TabularInline):
    model = FeeInstallment
    extra = 0


@admin.register(FeeStructure)
class FeeStructureAdmin(admin.ModelAdmin):
    list_display = ("name", "course", "semester", "tuition_fee", "hostel_fee", "transport_fee", "examination_fee", "due_date", "is_active")
    list_filter = ("department", "semester", "is_active")


@admin.register(StudentFeeAccount)
class StudentFeeAccountAdmin(admin.ModelAdmin):
    list_display = ("student", "fee_structure", "scholarship_adjustment", "due_date", "status")
    list_filter = ("status", "fee_structure")
    search_fields = ("student__register_number", "student__user__full_name")
    inlines = [FeeInstallmentInline]


@admin.register(FeeTransaction)
class FeeTransactionAdmin(admin.ModelAdmin):
    list_display = ("receipt_number", "fee_account", "transaction_type", "amount", "payment_mode", "is_simulated", "status", "created_at")
    list_filter = ("transaction_type", "payment_mode", "is_simulated", "status")
    readonly_fields = [f.name for f in FeeTransaction._meta.fields]
