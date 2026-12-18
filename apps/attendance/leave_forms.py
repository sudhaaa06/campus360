"""Forms for Campus360 Phase 6 Digital Leave Management."""
from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError

from apps.assignments.storage import validate_uploaded_academic_file
from apps.attendance.leave_models import LeaveApplication


class LeaveApplicationForm(forms.ModelForm):
    """Student leave application form with date validation and private supporting doc check."""

    class Meta:
        model = LeaveApplication
        fields = ["leave_type", "start_date", "end_date", "reason", "document"]
        widgets = {
            "start_date": forms.DateInput(attrs={"type": "date"}),
            "end_date": forms.DateInput(attrs={"type": "date"}),
            "reason": forms.Textarea(attrs={"rows": 3, "placeholder": "Describe reason for leave and supporting context..."}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["document"].required = False

    def clean_document(self):
        uploaded = self.cleaned_data.get("document")
        if not uploaded:
            self._doc_meta = ("", 0, "")
            return uploaded
        self._doc_meta = validate_uploaded_academic_file(
            uploaded,
            allowed_extensions=settings.ALLOWED_SUBMISSION_EXTENSIONS,
        )
        return uploaded

    def clean(self):
        cleaned = super().clean()
        s = cleaned.get("start_date")
        e = cleaned.get("end_date")
        if s and e and e < s:
            raise ValidationError({"end_date": "End date cannot be earlier than start date."})
        return cleaned
