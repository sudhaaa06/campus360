"""DRF API URL routes for Campus360 Assignments & Study Materials."""
from django.urls import path

from . import api_views

app_name = "assignments_api"

urlpatterns = [
    path("assignments/", api_views.APIAssignmentListView.as_view(), name="assignment_list"),
    path("submissions/", api_views.APIAssignmentSubmissionListView.as_view(), name="submission_list"),
    path("materials/", api_views.APIStudyMaterialListView.as_view(), name="material_list"),
]
