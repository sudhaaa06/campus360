"""Web URL routes for Faculty Management."""
from django.urls import path

from . import views

app_name = "faculty"

urlpatterns = [
    path("", views.FacultyListView.as_view(), name="list"),
    path("create/", views.FacultyCreateView.as_view(), name="create"),
    path("<uuid:pk>/", views.FacultyDetailView.as_view(), name="detail"),
    path("<uuid:pk>/edit/", views.FacultyUpdateView.as_view(), name="edit"),
    path("<uuid:pk>/archive/", views.FacultyArchiveToggleView.as_view(), name="archive"),
]
