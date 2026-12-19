"""Web URL routes for Campus360 dashboards, user admin, and profiles (no login gate)."""
from django.urls import path

from . import views

app_name = "accounts"

urlpatterns = [
    path("login/", views.CampusLoginView.as_view(), name="login"),
    path("register/", views.CampusRegisterView.as_view(), name="register"),
    path("logout/", views.CampusLogoutView.as_view(), name="logout"),
    path("google-login/", views.GoogleFirebaseLoginView.as_view(), name="google_login"),
    path("dashboard/", views.DashboardRedirectView.as_view(), name="dashboard_redirect"),
    path("dashboard/<slug:role_slug>/", views.RoleDashboardView.as_view(), name="dashboard_role"),
    path("users/", views.UserManagementListView.as_view(), name="user_list"),
    path("users/create/", views.UserCreateView.as_view(), name="user_create"),
    path("users/<uuid:user_id>/toggle-active/", views.UserToggleActiveView.as_view(), name="user_toggle_active"),
    path("activity/", views.LoginActivityListView.as_view(), name="login_activity"),
    path("audit-logs/", views.AdminAuditLogListView.as_view(), name="audit_logs"),
    path("permissions/", views.PermissionsMatrixView.as_view(), name="permissions"),
    path("system-settings/", views.SystemSettingsView.as_view(), name="system_settings"),
    path("sessions/", views.SessionManagementView.as_view(), name="sessions"),
    path("profile/", views.ProfileManagementView.as_view(), name="profile"),
    path("search/", views.GlobalSearchView.as_view(), name="search"),
    path("password-change/", views.CampusPasswordChangeView.as_view(), name="password_change"),
    path("password-reset/", views.CampusPasswordResetView.as_view(), name="password_reset"),
    path("password-reset/done/", views.CampusPasswordResetDoneView.as_view(), name="password_reset_done"),
    path("password-reset/confirm/<uidb64>/<token>/", views.CampusPasswordResetConfirmView.as_view(), name="password_reset_confirm"),
    path("password-reset/complete/", views.CampusPasswordResetCompleteView.as_view(), name="password_reset_complete"),
]
