"""Forms for Campus360 authentication and institutional account management."""
from django import forms
from django.contrib.auth.forms import (
    PasswordChangeForm,
    PasswordResetForm,
    SetPasswordForm,
)
from django.contrib.auth.password_validation import validate_password

from apps.accounts.models import User


class EmailLoginForm(forms.Form):
    """Institutional email & password authentication form with Remember Me support."""

    email = forms.EmailField(
        label="Institutional Email",
        max_length=254,
        widget=forms.EmailInput(
            attrs={
                "autocomplete": "email",
                "placeholder": "name@campus360.edu",
                "required": True,
            }
        ),
    )
    password = forms.CharField(
        label="Password",
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "current-password",
                "placeholder": "Enter your password",
                "required": True,
            }
        ),
    )
    remember_me = forms.BooleanField(required=False, initial=True, label="Keep me signed in")


class CampusPasswordResetForm(PasswordResetForm):
    """Styled password reset request form."""

    email = forms.EmailField(
        label="Institutional Email",
        max_length=254,
        widget=forms.EmailInput(
            attrs={
                "autocomplete": "email",
                "placeholder": "name@campus360.edu",
                "required": True,
            }
        ),
    )


class CampusSetPasswordForm(SetPasswordForm):
    """Styled password reset confirmation form."""


class CampusPasswordChangeForm(PasswordChangeForm):
    """Styled in-app password change form."""


class InstitutionalUserCreateForm(forms.ModelForm):
    """Admin-only form to create institutional user accounts."""

    password = forms.CharField(
        label="Initial Password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
        help_text="Minimum 8 characters. Avoid common or numeric-only passwords.",
    )
    confirm_password = forms.CharField(
        label="Confirm Initial Password",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    class Meta:
        model = User
        fields = ["email", "full_name", "phone_number", "role", "is_active", "must_change_password"]

    def __init__(self, *args, actor: User | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.actor = actor
        if actor and not (actor.is_superuser or actor.role == User.Role.SUPER_ADMIN):
            self.fields["role"].choices = [
                (value, label)
                for value, label in User.Role.choices
                if value != User.Role.SUPER_ADMIN
            ]

    def clean_email(self) -> str:
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this institutional email already exists.")
        return email

    def clean_role(self) -> str:
        role = self.cleaned_data["role"]
        if (
            self.actor
            and not (self.actor.is_superuser or self.actor.role == User.Role.SUPER_ADMIN)
            and role == User.Role.SUPER_ADMIN
        ):
            raise forms.ValidationError("Only a Super Admin can create another Super Admin account.")
        return role

    def clean(self):
        cleaned = super().clean()
        password = cleaned.get("password")
        confirm = cleaned.get("confirm_password")
        if password and confirm and password != confirm:
            self.add_error("confirm_password", "Passwords do not match.")
        if password:
            temp_user = User(
                email=cleaned.get("email", ""),
                full_name=cleaned.get("full_name", ""),
            )
            validate_password(password, user=temp_user)
        return cleaned

    def save(self, commit: bool = True) -> User:
        user = super().save(commit=False)
        user.email = self.cleaned_data["email"]
        user.set_password(self.cleaned_data["password"])
        if user.role == User.Role.SUPER_ADMIN:
            user.is_staff = True
            user.is_superuser = True
        if commit:
            user.save()
        return user


class AccountProfileForm(forms.ModelForm):
    """Self-service account identity update form (read-only email and role)."""

    class Meta:
        model = User
        fields = ["full_name", "phone_number"]
        widgets = {
            "full_name": forms.TextInput(attrs={"placeholder": "Your full institutional name", "required": True}),
            "phone_number": forms.TextInput(attrs={"placeholder": "+91-9840000000"}),
        }


class StudentProfileEditForm(forms.ModelForm):
    """Editable personal metadata for StudentProfile (academic keys remain admin-managed)."""

    class Meta:
        from apps.students.models import StudentProfile

        model = StudentProfile
        fields = ["guardian_phone", "date_of_birth", "gender"]
        widgets = {
            "date_of_birth": forms.DateInput(attrs={"type": "date"}),
            "guardian_phone": forms.TextInput(attrs={"placeholder": "+91-9840000000"}),
            "gender": forms.TextInput(attrs={"placeholder": "Optional"}),
        }


class FacultyProfileEditForm(forms.ModelForm):
    """Editable academic profile details for Faculty / HOD users."""

    class Meta:
        from apps.faculty.models import FacultyProfile

        model = FacultyProfile
        fields = ["specialization", "qualification", "office_room"]
        widgets = {
            "specialization": forms.TextInput(attrs={"placeholder": "e.g., Distributed Systems"}),
            "qualification": forms.TextInput(attrs={"placeholder": "e.g., Ph.D., M.Tech"}),
            "office_room": forms.TextInput(attrs={"placeholder": "e.g., IT-204"}),
        }


class ParentProfileEditForm(forms.ModelForm):
    """Editable contact details for Parent / Guardian users."""

    class Meta:
        from apps.students.models import ParentProfile

        model = ParentProfile
        fields = ["relationship", "occupation", "emergency_contact", "address"]
        widgets = {
            "address": forms.Textarea(attrs={"rows": 3, "placeholder": "Residential address"}),
        }


class StudentRegisterForm(forms.Form):
    """Self-service registration form strictly creating Student accounts only."""

    full_name = forms.CharField(
        label="Full Name",
        max_length=150,
        widget=forms.TextInput(
            attrs={
                "autocomplete": "name",
                "placeholder": "Full name",
                "required": True,
            }
        ),
    )
    email = forms.EmailField(
        label="Institutional Email",
        max_length=254,
        widget=forms.EmailInput(
            attrs={
                "autocomplete": "email",
                "placeholder": "name@campus360.edu",
                "required": True,
            }
        ),
    )
    password = forms.CharField(
        label="Password",
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "new-password",
                "placeholder": "Create a strong password",
                "required": True,
            }
        ),
    )
    confirm_password = forms.CharField(
        label="Confirm Password",
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "autocomplete": "new-password",
                "placeholder": "Confirm password",
                "required": True,
            }
        ),
    )

    def clean_email(self) -> str:
        email = self.cleaned_data["email"].strip().lower()
        if User.objects.filter(email__iexact=email).exists():
            raise forms.ValidationError("An account with this email already exists. Please login instead.")
        return email

    def clean(self):
        cleaned = super().clean()
        password = cleaned.get("password")
        confirm = cleaned.get("confirm_password")
        if password and confirm and password != confirm:
            self.add_error("confirm_password", "Passwords do not match.")
        if password:
            validate_password(password)
        return cleaned
