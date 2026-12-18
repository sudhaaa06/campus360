"""Role-based permissions for Campus360 Django views and DRF APIs."""
from functools import wraps

from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import BasePermission, SAFE_METHODS

from apps.accounts.models import User
from apps.accounts.scoping import can_manage_user


class OpenAccessSessionAuthentication(SessionAuthentication):
    """Session auth supporting optional OPEN_ACCESS_MODE when explicitly enabled."""

    def authenticate(self, request):
        res = super().authenticate(request)
        if res is not None:
            return res
        if getattr(settings, "OPEN_ACCESS_MODE", False):
            mw_user = getattr(request._request, "user", None)
            if mw_user is not None and getattr(mw_user, "is_authenticated", False):
                return (mw_user, None)
        return None


class RoleRequiredMixin:
    """Enforce authentication and allowed Campus360 institutional roles."""

    allowed_roles: tuple[str, ...] = ()

    def dispatch(self, request, *args, **kwargs):
        user = getattr(request, "user", None)
        if not user or not getattr(user, "is_authenticated", False):
            if not getattr(settings, "OPEN_ACCESS_MODE", False):
                return redirect_to_login(request.get_full_path(), login_url=reverse("accounts:login"))
        else:
            if self.allowed_roles and not (user.is_superuser or user.role in self.allowed_roles):
                raise PermissionDenied("You do not have permission to access this Campus360 resource.")
        return super().dispatch(request, *args, **kwargs)


class InstitutionalAdminRequiredMixin(RoleRequiredMixin):
    """Restrict access strictly to Super Admin and College Admin users."""

    allowed_roles = (User.Role.SUPER_ADMIN, User.Role.COLLEGE_ADMIN)


def role_required(*roles: str):
    """Decorator enforcing authentication and role membership for function-based views."""

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            user = getattr(request, "user", None)
            if not user or not getattr(user, "is_authenticated", False):
                if not getattr(settings, "OPEN_ACCESS_MODE", False):
                    return redirect_to_login(request.get_full_path(), login_url=reverse("accounts:login"))
            elif roles and not (user.is_superuser or user.role in roles):
                raise PermissionDenied("You do not have permission to access this resource.")
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator


class IsInstitutionalAdmin(BasePermission):
    """Allow access strictly to authenticated Super Admin or College Admin users."""

    def has_permission(self, request, view) -> bool:
        user = getattr(request, "user", None)
        if not user or not getattr(user, "is_authenticated", False):
            return False
        return bool(user.is_institutional_admin)


class ReadOnlyOrInstitutionalAdmin(BasePermission):
    """Allow authenticated read access and admin-level writes."""

    def has_permission(self, request, view) -> bool:
        user = getattr(request, "user", None)
        if not user or not getattr(user, "is_authenticated", False):
            return False
        if request.method in SAFE_METHODS:
            return True
        return user.is_institutional_admin


class CanManageUserAccount(BasePermission):
    """Object-level permission checking hierarchical account management rules."""

    def has_permission(self, request, view) -> bool:
        user = getattr(request, "user", None)
        if not user or not getattr(user, "is_authenticated", False):
            return False
        return bool(user.is_institutional_admin)

    def has_object_permission(self, request, view, obj: User) -> bool:
        user = getattr(request, "user", None)
        if not user or not getattr(user, "is_authenticated", False):
            return False
        if request.method in SAFE_METHODS:
            return user.is_institutional_admin or obj.pk == user.pk
        return can_manage_user(user, obj)
