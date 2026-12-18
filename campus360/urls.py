"""Root URL configuration for Campus360."""
from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView
from drf_spectacular.views import SpectacularAPIView, SpectacularRedocView, SpectacularSwaggerView

from apps.accounts.views import custom_403_view, custom_404_view
from apps.notifications.pwa_views import service_worker_view
from campus360.health import health_check_view

urlpatterns = [
    path("health/", health_check_view, name="health_check"),
    path("sw.js", service_worker_view, name="pwa_sw"),
    path("admin/", admin.site.urls),
    path("", RedirectView.as_view(pattern_name="accounts:dashboard_redirect", permanent=False), name="home"),
    path("auth/", include("apps.accounts.urls")),
    path("academics/", include("apps.academics.urls")),
    path("students/", include("apps.students.urls")),
    path("faculty/", include("apps.faculty.urls")),
    path("attendance/", include("apps.attendance.urls")),
    path("examinations/", include("apps.examinations.urls")),
    path("assignments/", include("apps.assignments.urls")),
    path("notifications/", include("apps.notifications.urls")),
    path("placements/", include("apps.placements.urls")),
    path("fees/", include("apps.fees.urls")),
    path("complaints/", include("apps.complaints.urls")),
    path("analytics/", include("apps.analytics.urls")),
    path("ai/", include("apps.ai_assistant.urls")),
    # Versioned REST API
    path("api/v1/auth/", include("apps.accounts.api_urls")),
    path("api/v1/academics/", include("apps.academics.api_urls")),
    path("api/v1/students/", include("apps.students.api_urls")),
    path("api/v1/faculty/", include("apps.faculty.api_urls")),
    path("api/v1/attendance/", include("apps.attendance.api_urls")),
    path("api/v1/examinations/", include("apps.examinations.api_urls")),
    path("api/v1/assignments/", include("apps.assignments.api_urls")),
    path("api/v1/complaints/", include("apps.complaints.api_urls")),
    path("api/v1/fees/", include("apps.fees.api_urls")),
    path("api/v1/placements/", include("apps.placements.api_urls")),
    path("api/v1/notifications/", include("apps.notifications.api_urls")),
    path("api/v1/analytics/", include("apps.analytics.api_urls")),
    path("api/v1/ai/", include("apps.ai_assistant.api_urls")),
    # OpenAPI 3.0 Schema & Swagger / ReDoc Documentation
    path("api/schema/", SpectacularAPIView.as_view(), name="api_schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="api_schema"), name="api_swagger_ui"),
    path("api/redoc/", SpectacularRedocView.as_view(url_name="api_schema"), name="api_redoc"),
]

handler403 = custom_403_view
handler404 = custom_404_view

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
