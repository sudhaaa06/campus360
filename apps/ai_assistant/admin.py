from django.contrib import admin

from apps.ai_assistant.models import AIChatMessage, AIConversationSession, CollegeDocument, DocumentChunk


@admin.register(CollegeDocument)
class CollegeDocumentAdmin(admin.ModelAdmin):
    list_display = ("title", "category", "department", "extracted_pages_count", "is_published", "created_at")
    list_filter = ("category", "is_published", "department")
    search_fields = ("title", "description", "original_filename")


@admin.register(DocumentChunk)
class DocumentChunkAdmin(admin.ModelAdmin):
    list_display = ("document", "page_number", "chunk_index", "token_count")
    list_filter = ("document",)


@admin.register(AIConversationSession)
class AIConversationSessionAdmin(admin.ModelAdmin):
    list_display = ("user", "title", "is_active", "updated_at")
    list_filter = ("is_active",)


@admin.register(AIChatMessage)
class AIChatMessageAdmin(admin.ModelAdmin):
    list_display = ("session", "role", "intent", "used_gemini", "created_at")
    list_filter = ("role", "used_gemini")
