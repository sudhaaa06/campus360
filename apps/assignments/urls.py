"""Web URL routes for Campus360 Phase 5 Assignments & Study Materials."""
from django.urls import path

from . import views

app_name = "assignments"

urlpatterns = [
    path("", views.AssignmentIndexView.as_view(), name="index"),
    path("list/", views.AssignmentListView.as_view(), name="list"),
    path("create/", views.AssignmentCreateView.as_view(), name="create"),
    path("<uuid:pk>/", views.AssignmentDetailView.as_view(), name="detail"),
    path("<uuid:pk>/attachment/", views.AssignmentAttachmentDownloadView.as_view(), name="attachment_download"),
    path("submissions/<uuid:pk>/download/", views.SubmissionDownloadView.as_view(), name="submission_download"),
    path("submissions/<uuid:pk>/evaluate/", views.SubmissionEvaluateView.as_view(), name="submission_evaluate"),
    path("materials/", views.StudyMaterialListView.as_view(), name="materials"),
    path("materials/upload/", views.StudyMaterialUploadView.as_view(), name="material_upload"),
    path("materials/<uuid:pk>/download/", views.StudyMaterialDownloadView.as_view(), name="material_download"),
]
