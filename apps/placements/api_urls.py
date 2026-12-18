"""DRF API URL routes for Campus360 Placements."""
from django.urls import path

from . import api_views

app_name = "placements_api"

urlpatterns = [
    path("drives/", api_views.APIPlacementDriveListView.as_view(), name="drive_list"),
    path("drives/<uuid:pk>/eligibility/", api_views.APIDriveEligibilityCheckView.as_view(), name="drive_eligibility"),
    path("analytics/", api_views.APIPlacementAnalyticsView.as_view(), name="analytics"),
]
