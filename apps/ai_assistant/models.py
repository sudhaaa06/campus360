"""Models for Phase 8 College Knowledge Documents, Chunks, and AI Chat Sessions."""
import os
import uuid

from django.conf import settings
from django.db import models

from apps.assignments.storage import get_private_storage, sanitize_filename

private_ai_storage = get_private_storage()


def ai_document_upload_path(instance, filename: str) -> str:
    safe = sanitize_filename(filename)
    return f"ai_documents/{instance.category.lower()}/{uuid.uuid4().hex}_{safe}"


class CollegeDocument(models.Model):
    """Institutional document uploaded by authorized admins for source-grounded Q&A."""

    class Category(models.TextChoices):
        REGULATION = "REGULATION", "College Regulations"
        CALENDAR = "CALENDAR", "Academic Calendar"
        EXAM_CIRCULAR = "EXAM_CIRCULAR", "Examination Circular"
        DEPT_NOTICE = "DEPT_NOTICE", "Department Notice"
        PLACEMENT_GUIDE = "PLACEMENT_GUIDE", "Placement Guidelines"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=220)
    category = models.CharField(max_length=24, choices=Category.choices, default=Category.REGULATION, db_index=True)
    department = models.ForeignKey(
        "academics.Department",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="knowledge_documents",
        help_text="Leave blank for institution-wide documents.",
    )
    description = models.TextField(blank=True)
    file = models.FileField(
        upload_to=ai_document_upload_path,
        storage=private_ai_storage,
        blank=True,
    )
    original_filename = models.CharField(max_length=220, blank=True)
    file_size_bytes = models.PositiveBigIntegerField(default=0)
    content_type = models.CharField(max_length=120, blank=True)
    extracted_pages_count = models.PositiveIntegerField(default=0)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="uploaded_college_documents",
    )
    is_published = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [
            models.Index(fields=["category", "is_published"]),
        ]

    def __str__(self) -> str:
        return f"{self.title} ({self.get_category_display()})"

    @property
    def extension(self) -> str:
        return os.path.splitext(self.original_filename or getattr(self.file, "name", "") or "")[1].lower()


class DocumentChunk(models.Model):
    """Extracted text chunk from a CollegeDocument preserving source page provenance."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    document = models.ForeignKey(
        CollegeDocument,
        on_delete=models.CASCADE,
        related_name="chunks",
    )
    page_number = models.PositiveIntegerField(default=1, db_index=True)
    chunk_index = models.PositiveIntegerField(default=0)
    content = models.TextField()
    token_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["document", "page_number", "chunk_index"]
        unique_together = [("document", "page_number", "chunk_index")]
        indexes = [
            models.Index(fields=["document", "page_number"]),
        ]

    def __str__(self) -> str:
        return f"{self.document.title} (p.{self.page_number} #{self.chunk_index})"


class AIConversationSession(models.Model):
    """User-scoped chat conversation history for Campus360 Assistant."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="ai_sessions",
    )
    title = models.CharField(max_length=160, default="Campus360 Assistant")
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["user", "is_active", "-updated_at"]),
        ]

    def __str__(self) -> str:
        return f"{self.user.email} - {self.title}"


class AIChatMessage(models.Model):
    """Persisted message turn inside a user's AIConversationSession."""

    class Role(models.TextChoices):
        USER = "USER", "User"
        ASSISTANT = "ASSISTANT", "Assistant"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    session = models.ForeignKey(
        AIConversationSession,
        on_delete=models.CASCADE,
        related_name="messages",
    )
    role = models.CharField(max_length=16, choices=Role.choices, db_index=True)
    content = models.TextField()
    citations = models.JSONField(default=list, blank=True)
    intent = models.CharField(max_length=60, blank=True)
    used_gemini = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["session", "created_at"]),
        ]

    def __str__(self) -> str:
        return f"[{self.role}] {self.content[:50]}"
