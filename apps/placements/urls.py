"""Web URL routes for Campus360 Phase 7 Placement Management."""
from django.urls import path

from . import views

app_name = "placements"

urlpatterns = [
    path("", views.PlacementIndexView.as_view(), name="index"),
    path("officer/", views.PlacementOfficerDashboardView.as_view(), name="officer_dashboard"),
    path("companies/", views.CompanyManageView.as_view(), name="companies"),
    path("drives/create/", views.DriveCreateView.as_view(), name="drive_create"),
    path("drives/<uuid:pk>/", views.DriveDetailView.as_view(), name="drive_detail"),
    path("student/", views.StudentPlacementPortalView.as_view(), name="student_portal"),
    path("profile/", views.StudentPlacementProfileEditView.as_view(), name="profile_edit"),
    path("resumes/<uuid:student_id>/download/", views.ResumeDownloadView.as_view(), name="resume_download"),
    path("reports/<str:fmt>/", views.PlacementReportExportView.as_view(), name="export_report"),
]
