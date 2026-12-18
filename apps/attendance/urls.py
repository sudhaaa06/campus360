"""Web URL routes for Campus360 Phase 4 Smart Attendance Management."""
from django.urls import path

from . import leave_views, views

app_name = "attendance"

urlpatterns = [
    path("", views.AttendanceIndexView.as_view(), name="index"),
    # Faculty & Staff Register / History / QR / Exports
    path("take/", views.TakeAttendanceView.as_view(), name="take"),
    path("history/", views.AttendanceHistoryView.as_view(), name="history"),
    path("sessions/<uuid:pk>/edit/", views.SessionEditView.as_view(), name="session_edit"),
    path("qr/start/", views.QRSessionStartView.as_view(), name="qr_start"),
    path("qr/<uuid:pk>/", views.QRSessionLiveView.as_view(), name="qr_live"),
    path("export/<str:fmt>/", views.AttendanceExportView.as_view(), name="export"),
    # Student & Parent Features
    path("my/", views.StudentAttendanceDashboardView.as_view(), name="student_dashboard"),
    path("student/<uuid:student_id>/", views.StudentAttendanceDashboardView.as_view(), name="student_detail_dashboard"),
    path("calculator/", views.SmartAttendanceCalculatorView.as_view(), name="calculator"),
    path("qr/scan/", views.StudentQRScanView.as_view(), name="qr_scan"),
    # Admin & HOD Analytics / Shortage / Corrections / Settings
    path("admin/", views.AdminAttendanceDashboardView.as_view(), name="admin_dashboard"),
    path("shortage/", views.ShortageReportView.as_view(), name="shortage"),
    path("corrections/", views.CorrectionRequestsView.as_view(), name="corrections"),
    path("records/<uuid:pk>/request-correction/", views.CreateCorrectionRequestView.as_view(), name="request_correction"),
    path("corrections/<uuid:pk>/review/", views.CorrectionReviewActionView.as_view(), name="review_correction"),
    path("settings/", views.AttendanceSettingsView.as_view(), name="settings"),
    # Phase 6 Digital Leave Management
    path("leaves/", leave_views.LeaveListView.as_view(), name="leave_list"),
    path("leaves/apply/", leave_views.LeaveApplyView.as_view(), name="leave_apply"),
    path("leaves/<uuid:pk>/", leave_views.LeaveDetailView.as_view(), name="leave_detail"),
    path("leaves/<uuid:pk>/document/", leave_views.LeaveDocumentDownloadView.as_view(), name="leave_document"),
]
