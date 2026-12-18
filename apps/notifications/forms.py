"""Forms for creating and updating Campus360 announcements."""
from django import forms

from apps.accounts.models import User
from apps.notifications.models import Announcement, Notification, NotificationPreference
from apps.notifications.services import get_allowed_announcement_departments


class AnnouncementForm(forms.ModelForm):
    """Role-validated institutional or departmental announcement form."""

    class Meta:
        model = Announcement
        fields = [
            "title",
            "category",
            "priority",
            "department",
            "target_role",
            "content",
            "is_pinned",
            "is_published",
            "expires_at",
        ]
        widgets = {
            "content": forms.Textarea(attrs={"rows": 4, "placeholder": "Write clear notice details..."}),
            "expires_at": forms.DateTimeInput(attrs={"type": "datetime-local"}),
        }

    def __init__(self, *args, actor: User | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.actor = actor
        allowed_depts = get_allowed_announcement_departments(actor) if actor else self.fields["department"].queryset.none()
        self.fields["department"].queryset = allowed_depts

        if actor and (actor.is_institutional_admin or actor.role == User.Role.PLACEMENT_OFFICER):
            self.fields["department"].required = False
            self.fields["department"].empty_label = "All Departments (Institution-wide)"
        else:
            # HOD and Faculty scope announcements to their own department by default
            self.fields["department"].empty_label = None
            if allowed_depts.exists():
                self.fields["department"].initial = allowed_depts.first()
                self.fields["department"].required = True

    def clean_department(self):
        dept = self.cleaned_data.get("department")
        if self.actor and not (self.actor.is_institutional_admin or self.actor.role == User.Role.PLACEMENT_OFFICER):
            allowed_ids = set(get_allowed_announcement_departments(self.actor).values_list("id", flat=True))
            if not dept or dept.id not in allowed_ids:
                raise forms.ValidationError("You can only publish announcements for your own department.")
        return dept


class NotificationPreferenceForm(forms.ModelForm):
    """Form allowing users to toggle In-App & Email delivery and mute specific event categories."""

    muted_events = forms.MultipleChoiceField(
        choices=Notification.EventType.choices,
        required=False,
        widget=forms.CheckboxSelectMultiple(),
        label="Muted Event Categories",
        help_text="Checked event types will be muted across notification channels.",
    )

    class Meta:
        model = NotificationPreference
        fields = [
            "in_app_enabled",
            "websocket_enabled",
            "email_enabled",
            "muted_events",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields["muted_events"].initial = self.instance.muted_events or []
        cb_cls = "h-4 w-4 rounded border-slate-300 text-[#4F46E5] focus:ring-[#4F46E5]"
        for fname in ("in_app_enabled", "websocket_enabled", "email_enabled"):
            self.fields[fname].widget.attrs["class"] = cb_cls

    def clean_muted_events(self):
        return list(self.cleaned_data.get("muted_events") or [])

