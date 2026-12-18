"""DRF API URL routes for analytics."""
from django.urls import path

from . import api_views

app_name = "analytics_api"

urlpatterns = [
    path("summary/", api_views.APIAnalyticsSummaryView.as_view(), name="summary"),
]
