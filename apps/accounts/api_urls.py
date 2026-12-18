"""DRF API URL routes for accounts and user directory (open access)."""
from django.urls import path

from . import api_views

app_name = "accounts_api"

urlpatterns = [
    path("me/", api_views.APICurrentUserView.as_view(), name="me"),
    path("users/", api_views.APIUserListCreateView.as_view(), name="user_list_create"),
    path("users/<uuid:pk>/", api_views.APIUserDetailView.as_view(), name="user_detail"),
    path("users/<uuid:pk>/toggle-active/", api_views.APIUserToggleActiveView.as_view(), name="user_toggle_active"),
    path("activity/", api_views.APILoginActivityListView.as_view(), name="login_activity"),
    path("search/", api_views.APIGlobalSearchView.as_view(), name="search"),
]
