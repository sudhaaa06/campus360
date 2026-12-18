"""DRF serializers for Campus360 accounts and login audit endpoints."""
from django.contrib.auth.password_validation import validate_password
from rest_framework import serializers

from apps.accounts.models import LoginActivity, User


class UserSerializer(serializers.ModelSerializer):
    """Read serializer for institutional User records."""

    role_display = serializers.CharField(source="get_role_display", read_only=True)
    avatar_initials = serializers.CharField(read_only=True)

    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "full_name",
            "phone_number",
            "role",
            "role_display",
            "avatar_initials",
            "is_active",
            "must_change_password",
            "last_login",
            "last_login_ip",
            "created_at",
        ]
        read_only_fields = ["id", "last_login", "last_login_ip", "created_at"]


class InstitutionalUserCreateSerializer(serializers.ModelSerializer):
    """Admin-only serializer for creating institutional user accounts."""

    password = serializers.CharField(write_only=True, min_length=8)

    class Meta:
        model = User
        fields = [
            "id",
            "email",
            "full_name",
            "phone_number",
            "role",
            "is_active",
            "must_change_password",
            "password",
        ]
        read_only_fields = ["id"]

    def validate_email(self, value: str) -> str:
        normalized = value.strip().lower()
        if User.objects.filter(email__iexact=normalized).exists():
            raise serializers.ValidationError("An account with this email already exists.")
        return normalized

    def validate_role(self, value: str) -> str:
        request = self.context.get("request")
        actor = getattr(request, "user", None)
        if actor and not (actor.is_superuser or actor.role == User.Role.SUPER_ADMIN):
            if value == User.Role.SUPER_ADMIN:
                raise serializers.ValidationError("Only a Super Admin can create Super Admin accounts.")
        return value

    def validate_password(self, value: str) -> str:
        validate_password(value)
        return value

    def create(self, validated_data: dict) -> User:
        password = validated_data.pop("password")
        role = validated_data.get("role", User.Role.STUDENT)
        if role == User.Role.SUPER_ADMIN:
            validated_data["is_staff"] = True
            validated_data["is_superuser"] = True
        user = User(**validated_data)
        user.set_password(password)
        user.save()
        return user


class LoginActivitySerializer(serializers.ModelSerializer):
    """Read-only serializer for LoginActivity audit entries."""

    user_name = serializers.CharField(source="user.full_name", read_only=True, default="")
    status_display = serializers.CharField(source="get_status_display", read_only=True)

    class Meta:
        model = LoginActivity
        fields = [
            "id",
            "user",
            "user_name",
            "attempted_email",
            "status",
            "status_display",
            "ip_address",
            "failure_reason",
            "timestamp",
        ]
