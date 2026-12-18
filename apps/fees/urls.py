"""Web URL routes for Campus360 Phase 7 Fee Management."""
from django.urls import path

from . import views

app_name = "fees"

urlpatterns = [
    path("", views.FeeIndexView.as_view(), name="index"),
    path("accounts/", views.FeeAccountListView.as_view(), name="accounts"),
    path("accounts/<uuid:pk>/", views.FeeAccountDetailView.as_view(), name="account_detail"),
    path("receipts/<uuid:pk>/pdf/", views.FeeReceiptPDFView.as_view(), name="receipt_pdf"),
    path("admin/", views.FeeAdminDashboardView.as_view(), name="admin_dashboard"),
    path("structures/", views.FeeStructureManageView.as_view(), name="structures"),
    path("reports/<str:fmt>/", views.FeeFinancialExportView.as_view(), name="export_report"),
]
