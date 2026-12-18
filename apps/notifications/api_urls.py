"""DRF API URL routes for Campus360 Announcements & Notifications."""
from django.urls import path

from . import api_views

app_name = "notifications_api"

urlpatterns = [
    path("", api_views.APINotificationListView.as_view(), name="list"),
    path("<uuid:pk>/read/", api_views.APINotificationMarkReadView.as_view(), name="mark_read"),
    path("mark-all-read/", api_views.APINotificationMarkAllReadView.as_view(), name="mark_all_read"),
    path("preferences/", api_views.APINotificationPreferenceView.as_view(), name="preferences"),
    path("delivery-logs/", api_views.APINotificationDeliveryLogListView.as_view(), name="delivery_logs"),
    path("announcements/", api_views.APIAnnouncementListCreateView.as_view(), name="announcement_list_create"),
    path("announcements/<uuid:pk>/", api_views.APIAnnouncementDetailView.as_view(), name="announcement_detail"),
]
