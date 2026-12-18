"""Web URL routes for Campus360 Announcements & Notifications."""
from django.urls import path

from . import views

app_name = "notifications"

urlpatterns = [
    path("", views.NotificationHubView.as_view(), name="index"),
    path("announcements/create/", views.AnnouncementCreateView.as_view(), name="announcement_create"),
    path("announcements/<uuid:pk>/edit/", views.AnnouncementUpdateView.as_view(), name="announcement_edit"),
    path("announcements/<uuid:pk>/delete/", views.AnnouncementDeleteView.as_view(), name="announcement_delete"),
    path("<uuid:pk>/read/", views.NotificationMarkReadView.as_view(), name="mark_read"),
    path("mark-all-read/", views.NotificationMarkAllReadView.as_view(), name="mark_all_read"),
    path("preferences/", views.NotificationPreferencesView.as_view(), name="preferences"),
]
