"""Custom User and LoginActivity models for Campus360."""
import uuid

from django.conf import settings
from django.contrib.auth.base_user import BaseUserManager
from django.contrib.auth.models import AbstractBaseUser, PermissionsMixin
from django.db import models
from django.utils import timezone


class UserManager(BaseUserManager):
    """Manager for email-based Campus360 institutional User accounts."""

    use_in_migrations = True

    def _create_user(self, email: str, password: str | None, **extra_fields):
        if not email:
            raise ValueError("An institutional email address is required.")
        normalized_email = self.normalize_email(email).lower()
        extra_fields.setdefault("full_name", normalized_email.split("@")[0].title())
        user = self.model(email=normalized_email, **extra_fields)
        if password:
            user.set_password(password)
        else:
            user.set_unusable_password()
        user.save(using=self._db)
        return user

    def create_user(self, email: str, password: str | None = None, **extra_fields):
        """Create a regular institutional user account."""
        extra_fields.setdefault("is_staff", False)
        extra_fields.setdefault("is_superuser", False)
        extra_fields.setdefault("role", User.Role.STUDENT)
        return self._create_user(email, password, **extra_fields)

    def create_superuser(self, email: str, password: str, **extra_fields):
        """Create a Super Admin account with Django admin privileges."""
        extra_fields.setdefault("is_staff", True)
        extra_fields.setdefault("is_superuser", True)
        extra_fields.setdefault("is_active", True)
        extra_fields.setdefault("role", User.Role.SUPER_ADMIN)

        if extra_fields.get("is_staff") is not True:
            raise ValueError("Superuser must have is_staff=True.")
        if extra_fields.get("is_superuser") is not True:
            raise ValueError("Superuser must have is_superuser=True.")
        return self._create_user(email, password, **extra_fields)


class User(AbstractBaseUser, PermissionsMixin):
    """Custom institutional user model authenticating via email address."""

    class Role(models.TextChoices):
        SUPER_ADMIN = "SUPER_ADMIN", "Super Admin"
        COLLEGE_ADMIN = "COLLEGE_ADMIN", "College Admin"
        HOD = "HOD", "HOD"
        FACULTY = "FACULTY", "Faculty"
        STUDENT = "STUDENT", "Student"
        PARENT = "PARENT", "Parent"
        PLACEMENT_OFFICER = "PLACEMENT_OFFICER", "Placement Officer"

    DASHBOARD_SLUGS = {
        Role.SUPER_ADMIN: "super-admin",
        Role.COLLEGE_ADMIN: "college-admin",
        Role.HOD: "hod",
        Role.FACULTY: "faculty",
        Role.STUDENT: "student",
        Role.PARENT: "parent",
        Role.PLACEMENT_OFFICER: "placement",
    }

    ADMIN_ROLES = {Role.SUPER_ADMIN, Role.COLLEGE_ADMIN}

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    email = models.EmailField("email address", unique=True, db_index=True)
    full_name = models.CharField(max_length=150)
    phone_number = models.CharField(max_length=20, blank=True)
    role = models.CharField(
        max_length=32,
        choices=Role.choices,
        default=Role.STUDENT,
        db_index=True,
    )
    is_active = models.BooleanField(default=True, db_index=True)
    is_staff = models.BooleanField(default=False)
    must_change_password = models.BooleanField(default=False)
    last_login_ip = models.GenericIPAddressField(null=True, blank=True)
    date_joined = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = UserManager()

    USERNAME_FIELD = "email"
    REQUIRED_FIELDS = ["full_name"]

    class Meta:
        ordering = ["full_name", "email"]
        indexes = [
            models.Index(fields=["role", "is_active"], name="idx_user_role_active"),
            models.Index(fields=["created_at"], name="idx_user_created_at"),
        ]

    def __str__(self) -> str:
        return f"{self.full_name} ({self.get_role_display()})"

    @property
    def avatar_initials(self) -> str:
        """Return up to two uppercase initials for avatar badges."""
        parts = [part[0].upper() for part in self.full_name.split() if part]
        return "".join(parts[:2]) if parts else self.email[:2].upper()

    @property
    def dashboard_slug(self) -> str:
        """Return the URL slug corresponding to this user's role dashboard."""
        return self.DASHBOARD_SLUGS.get(self.role, "student")

    @property
    def is_institutional_admin(self) -> bool:
        """Return True if the user can manage institutional accounts."""
        return self.is_superuser or self.role in self.ADMIN_ROLES


class LoginActivity(models.Model):
    """Audit trail for authentication attempts, inactive blocks, and logouts."""

    class Status(models.TextChoices):
        SUCCESS = "SUCCESS", "Success"
        FAILED = "FAILED", "Failed"
        INACTIVE = "INACTIVE", "Inactive Account"
        LOCKED = "LOCKED", "Rate-Limited"
        LOGOUT = "LOGOUT", "Logout"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="login_activities",
    )
    attempted_email = models.EmailField(db_index=True)
    status = models.CharField(max_length=20, choices=Status.choices, db_index=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.TextField(blank=True)
    session_key = models.CharField(max_length=64, blank=True)
    failure_reason = models.CharField(max_length=255, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-timestamp"]
        verbose_name_plural = "Login activities"
        indexes = [
            models.Index(fields=["user", "-timestamp"], name="idx_login_user_ts"),
            models.Index(fields=["status", "-timestamp"], name="idx_login_status_ts"),
            models.Index(fields=["attempted_email", "-timestamp"], name="idx_login_email_ts"),
        ]

    def __str__(self) -> str:
        return f"{self.attempted_email} [{self.status}] @ {self.timestamp:%Y-%m-%d %H:%M}"


class AdminAuditLog(models.Model):
    """Audit trail for institutional administrative mutations, imports, and exports."""

    class Action(models.TextChoices):
        CREATE = "CREATE", "Create"
        UPDATE = "UPDATE", "Update"
        ARCHIVE = "ARCHIVE", "Archive"
        RESTORE = "RESTORE", "Restore"
        IMPORT = "IMPORT", "Bulk CSV Import"
        EXPORT = "EXPORT", "Data Export"
        ASSIGN = "ASSIGN", "Assignment / Enrollment"

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="admin_audit_logs",
    )
    action = models.CharField(max_length=24, choices=Action.choices, db_index=True)
    target_model = models.CharField(max_length=80, db_index=True)
    target_id = models.CharField(max_length=64, blank=True)
    summary = models.CharField(max_length=255)
    details = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-timestamp"]
        indexes = [
            models.Index(fields=["target_model", "-timestamp"], name="idx_audit_model_ts"),
            models.Index(fields=["action", "-timestamp"], name="idx_audit_action_ts"),
        ]

    def __str__(self) -> str:
        actor_label = self.actor.email if self.actor else "System"
        return f"[{self.action}] {self.target_model} by {actor_label}"
