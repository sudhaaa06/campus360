"""Forms for uploading institutional knowledge documents for RAG Q&A."""
from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError

from apps.ai_assistant.models import CollegeDocument
from apps.assignments.storage import validate_uploaded_academic_file


class CollegeDocumentForm(forms.ModelForm):
    """Validated upload form for regulations, academic calendars, circulars, notices, and placement guides."""

    file = forms.FileField(
        required=True,
        help_text="Upload PDF, TXT, or Markdown (.pdf, .txt, .md) up to 10 MB.",
    )

    class Meta:
        model = CollegeDocument
        fields = ["title", "category", "department", "description", "file", "is_published"]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        text_cls = (
            "w-full rounded-xl border border-slate-300 bg-slate-50 px-3 py-2 text-xs text-slate-900 "
            "focus:border-[#4F46E5] focus:bg-white focus:outline-none focus:ring-1 focus:ring-[#4F46E5] "
            "dark:border-slate-700 dark:bg-slate-800 dark:text-slate-100"
        )
        for fname, field in self.fields.items():
            if fname == "is_published":
                field.widget.attrs["class"] = "h-4 w-4 rounded border-slate-300 text-[#4F46E5] focus:ring-[#4F46E5]"
            else:
                field.widget.attrs["class"] = text_cls

    def clean_file(self):
        uploaded = self.cleaned_data.get("file")
        if not uploaded:
            raise ValidationError("Please select a PDF or text document to upload.")
        allowed = getattr(settings, "ALLOWED_AI_DOCUMENT_EXTENSIONS", {".pdf", ".txt", ".md"})
        orig_name, file_size, content_type = validate_uploaded_academic_file(
            uploaded,
            allowed_extensions=allowed,
        )
        self._validated_meta = {
            "original_filename": orig_name,
            "file_size_bytes": file_size,
            "content_type": content_type,
        }
        return uploaded
