"""DRF API URL routes for students."""
from django.urls import path

from . import api_views

app_name = "students_api"

urlpatterns = [
    path("", api_views.APIStudentListView.as_view(), name="list"),
    path("import/", api_views.APIStudentBulkImportView.as_view(), name="import"),
    path("export/<str:fmt>/", api_views.APIStudentExportView.as_view(), name="export"),
    path("enrollments/", api_views.APIEnrollmentListView.as_view(), name="enrollment_list"),
    path("<uuid:pk>/", api_views.APIStudentDetailView.as_view(), name="detail"),
    path("<uuid:pk>/archive/", api_views.APIStudentArchiveToggleView.as_view(), name="archive"),
]
