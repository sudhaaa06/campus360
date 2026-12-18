"""Web & AJAX URL routes for Campus360 Phase 8 AI Assistant."""
from django.urls import path

from . import views

app_name = "ai_assistant"

urlpatterns = [
    path("", views.AIWorkspaceView.as_view(), name="workspace"),
    path("documents/", views.DocumentQAListUploadView.as_view(), name="documents"),
    path("documents/<uuid:pk>/download/", views.DocumentDownloadView.as_view(), name="document_download"),
    path("documents/<uuid:pk>/toggle/", views.DocumentTogglePublishView.as_view(), name="document_toggle"),
    path("support-analytics/", views.SupportAnalyticsView.as_view(), name="support_analytics"),
    path("api/history/", views.chat_history_api, name="api_history"),
    path("api/ask/", views.chat_ask_api, name="api_ask"),
    path("api/clear/", views.chat_clear_api, name="api_clear"),
    path("api/docs/ask/", views.doc_ask_api, name="api_docs_ask"),
]
