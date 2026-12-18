"""Forms for Campus360 Phase 6 Complaint Registration, Assignment, Resolution & Feedback."""
from django import forms
from django.core.exceptions import ValidationError

from apps.academics.models import Department
from apps.accounts.models import User
from apps.assignments.storage import validate_uploaded_academic_file
from apps.complaints.models import Complaint

ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg"}


class ComplaintCreateForm(forms.ModelForm):
    """Complaint registration form with strict private image attachment validation."""

    class Meta:
        model = Complaint
        fields = ["category", "priority", "department", "location_detail", "title", "description", "attachment"]
        widgets = {
            "description": forms.Textarea(attrs={"rows": 3, "placeholder": "Describe the issue clearly..."}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["department"].queryset = Department.objects.filter(is_archived=False, is_active=True)
        self.fields["department"].required = False
        self.fields["department"].empty_label = "Auto-route / Campus Administration"
        self.fields["attachment"].required = False
        self.fields["attachment"].help_text = "Optional evidence image (PNG or JPG/JPEG only, max 10 MB)."

    def clean_attachment(self):
        uploaded = self.cleaned_data.get("attachment")
        if not uploaded:
            self._att_meta = ("", 0, "")
            return uploaded
        self._att_meta = validate_uploaded_academic_file(
            uploaded,
            allowed_extensions=ALLOWED_IMAGE_EXTENSIONS,
        )
        return uploaded


class ComplaintAssignForm(forms.Form):
    """Assign complaint to a handling department and/or institutional staff user."""

    department = forms.ModelChoiceField(
        queryset=Department.objects.filter(is_archived=False, is_active=True),
        required=False,
    )
    assigned_to = forms.ModelChoiceField(
        queryset=User.objects.filter(
            is_active=True,
            role__in=[User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN, User.Role.HOD, User.Role.FACULTY],
        ).order_by("full_name"),
        required=False,
    )
    comment = forms.CharField(required=False, max_length=255)


class ComplaintFeedbackForm(forms.Form):
    """Submitter satisfaction rating (1-5) and feedback after complaint resolution."""

    student_rating = forms.IntegerField(min_value=1, max_value=5)
    student_feedback = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={"rows": 2, "placeholder": "Share your resolution feedback..."}),
    )

    def clean_student_rating(self):
        val = self.cleaned_data["student_rating"]
        if not (1 <= val <= 5):
            raise ValidationError("Rating must be between 1 and 5.")
        return val
