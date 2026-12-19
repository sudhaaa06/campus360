"""Authentication enforcement and open-access compatibility middleware for Campus360."""
from django.conf import settings
from django.contrib.auth.views import redirect_to_login
from django.middleware.csrf import get_token
from django.shortcuts import redirect
from django.urls import reverse

from apps.accounts.models import User


class OpenAccessMiddleware:
    """Enforce authenticated institutional login (or optional OPEN_ACCESS_MODE demo bypass) cleanly."""

    PUBLIC_EXACT_PATHS = {
        "/health/",
        "/sw.js",
        "/manifest.webmanifest",
        "/offline/",
        "/auth/login/",
        "/auth/register/",
        "/auth/logout/",
        "/auth/google-login/",
    }
    PUBLIC_PREFIXES = (
        "/static/",
        "/media/",
        "/auth/password-reset/",
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def _is_public_path(self, path: str) -> bool:
        if path in self.PUBLIC_EXACT_PATHS:
            return True
        return any(path.startswith(prefix) for prefix in self.PUBLIC_PREFIXES)

    def __call__(self, request):
        path = request.path_info or request.path or "/"
        raw_host = request.get_host() or ""
        host, _, port = raw_host.partition(":")
        if (
            getattr(settings, "DEBUG", False)
            and request.method == "GET"
            and host.lower() == "127.0.0.1"
            and "localhost" in getattr(settings, "ALLOWED_HOSTS", [])
            and not path.startswith(("/api/", "/static/", "/media/", "/health/", "/sw.js"))
        ):
            target_host = f"localhost:{port}" if port and port not in {"80", "443"} else "localhost"
            scheme = "https" if request.is_secure() else "http"
            return redirect(f"{scheme}://{target_host}{request.get_full_path()}")

        user = getattr(request, "user", None)
        is_authed = bool(user and getattr(user, "is_authenticated", False))

        if getattr(settings, "OPEN_ACCESS_MODE", False):
            if path in {"/auth/login/", "/auth/register/", "/auth/logout/", "/auth/google-login/"} or path.startswith("/auth/password-reset/"):
                return redirect("accounts:dashboard_redirect")
            if not is_authed:
                default_user = (
                    User.objects.filter(is_active=True, role=User.Role.SUPER_ADMIN).order_by("created_at").first()
                    or User.objects.filter(is_active=True, role=User.Role.COLLEGE_ADMIN).order_by("created_at").first()
                    or User.objects.filter(is_active=True).order_by("created_at").first()
                )
                if default_user is None:
                    default_user, _ = User.objects.get_or_create(
                        email="admin@campus360.edu",
                        defaults={
                            "full_name": "Campus360 Administrator",
                            "role": User.Role.SUPER_ADMIN,
                            "is_active": True,
                            "is_staff": True,
                            "is_superuser": True,
                        },
                    )
                request.user = default_user
        else:
            if not is_authed:
                if not self._is_public_path(path) and not path.startswith("/api/"):
                    return redirect_to_login(request.get_full_path(), login_url=reverse("accounts:login"))
            elif getattr(user, "must_change_password", False):
                pwd_change_url = reverse("accounts:password_change")
                logout_url = reverse("accounts:logout")
                if path not in {pwd_change_url, logout_url} and not self._is_public_path(path) and not path.startswith("/api/"):
                    return redirect("accounts:password_change")

        if request.method in ("GET", "HEAD"):
            get_token(request)
        return self.get_response(request)
