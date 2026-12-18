"""Versioned REST API aliases for Campus360 AI Assistant."""
from django.urls import path

from . import views

urlpatterns = [
    path("history/", views.chat_history_api, name="api_v1_ai_history"),
    path("ask/", views.chat_ask_api, name="api_v1_ai_ask"),
    path("clear/", views.chat_clear_api, name="api_v1_ai_clear"),
    path("docs/ask/", views.doc_ask_api, name="api_v1_ai_docs_ask"),
]
