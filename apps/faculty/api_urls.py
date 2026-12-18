"""DRF API URL routes for faculty."""
from django.urls import path

from . import api_views

app_name = "faculty_api"

urlpatterns = [
    path("", api_views.APIFacultyListView.as_view(), name="list"),
    path("assignments/", api_views.APIFacultyAssignmentListView.as_view(), name="assignment_list"),
    path("<uuid:pk>/", api_views.APIFacultyDetailView.as_view(), name="detail"),
    path("<uuid:pk>/archive/", api_views.APIFacultyArchiveToggleView.as_view(), name="archive"),
]
