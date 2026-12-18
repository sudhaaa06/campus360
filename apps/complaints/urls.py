"""Web URL routes for Campus360 Phase 6 Campus Complaint Management."""
from django.urls import path

from . import views

app_name = "complaints"

urlpatterns = [
    path("", views.ComplaintIndexView.as_view(), name="index"),
    path("list/", views.ComplaintListView.as_view(), name="list"),
    path("register/", views.ComplaintCreateView.as_view(), name="create"),
    path("<uuid:pk>/", views.ComplaintDetailView.as_view(), name="detail"),
    path("<uuid:pk>/attachment/", views.ComplaintAttachmentDownloadView.as_view(), name="attachment_download"),
]
