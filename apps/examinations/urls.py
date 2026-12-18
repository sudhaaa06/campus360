"""Web URL routes for Campus360 Phase 5 Examinations & Grading."""
from django.urls import path

from . import views

app_name = "examinations"

urlpatterns = [
    path("", views.ExaminationIndexView.as_view(), name="index"),
    path("list/", views.ExaminationListView.as_view(), name="list"),
    path("create/", views.ExaminationCreateView.as_view(), name="create"),
    path("<uuid:pk>/", views.ExaminationDetailView.as_view(), name="detail"),
    path("<uuid:pk>/bulk-csv/", views.ExaminationBulkCSVView.as_view(), name="bulk_csv"),
    path("<uuid:pk>/workflow/", views.ExaminationWorkflowActionView.as_view(), name="workflow"),
    path("<uuid:pk>/export/csv/", views.ExaminationExportCSVView.as_view(), name="export_csv"),
    path("timetable/", views.ExaminationTimetableView.as_view(), name="timetable"),
    path("my-results/", views.StudentResultsView.as_view(), name="student_results"),
    path("student/<uuid:student_id>/results/", views.StudentResultsView.as_view(), name="student_detail_results"),
    path("gpa-calculator/", views.GPACalculatorView.as_view(), name="gpa_calculator"),
    path("marksheet/pdf/", views.StudentMarksheetPDFView.as_view(), name="marksheet_pdf"),
    path("marksheet/<uuid:student_id>/pdf/", views.StudentMarksheetPDFView.as_view(), name="student_marksheet_pdf"),
    path("hod/", views.HODExaminationDashboardView.as_view(), name="hod_dashboard"),
    path("hod/report/pdf/", views.HODPerformanceReportPDFView.as_view(), name="hod_report_pdf"),
    path("grading-schemes/", views.GradingSchemeConfigView.as_view(), name="grading_schemes"),
]
