"""DRF API URL routes for Campus360 Smart Attendance."""
from django.urls import path

from . import api_views, leave_api

app_name = "attendance_api"

urlpatterns = [
    path("sessions/", api_views.APIAttendanceSessionListView.as_view(), name="session_list"),
    path("records/", api_views.APIAttendanceRecordListView.as_view(), name="record_list"),
    path("calculator/", api_views.APIAttendanceCalculatorView.as_view(), name="calculator"),
    path("summary/", api_views.APIStudentAttendanceSummaryView.as_view(), name="summary_self"),
    path("summary/<uuid:pk>/", api_views.APIStudentAttendanceSummaryView.as_view(), name="summary_student"),
    path("qr/checkin/", api_views.APIQRCheckinView.as_view(), name="qr_checkin"),
    path("corrections/", api_views.APIAttendanceCorrectionListView.as_view(), name="correction_list"),
    path("leaves/", leave_api.APILeaveListView.as_view(), name="leave_list"),
]
