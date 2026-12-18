"""DRF API URL routes for Campus360 Complaints."""
from django.urls import path

from . import api_views

app_name = "complaints_api"

urlpatterns = [
    path("tickets/", api_views.APIComplaintListView.as_view(), name="ticket_list"),
]
