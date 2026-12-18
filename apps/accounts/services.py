"""Audit logging services for Campus360 institutional operations."""
from django.http import HttpRequest

from apps.accounts.models import AdminAuditLog, LoginActivity, User


def get_client_ip(request: HttpRequest) -> str | None:
    """Extract the client IP address from request headers safely."""
    forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded_for:
        first_ip = forwarded_for.split(",")[0].strip()
        if first_ip:
            return first_ip
    return request.META.get("REMOTE_ADDR")


def record_login_activity(
    request: HttpRequest,
    *,
    attempted_email: str,
    status: str,
    user: User | None = None,
    failure_reason: str = "",
) -> LoginActivity:
    """Persist an immutable activity audit record."""
    return LoginActivity.objects.create(
        user=user,
        attempted_email=attempted_email.strip().lower(),
        status=status,
        ip_address=get_client_ip(request),
        user_agent=request.META.get("HTTP_USER_AGENT", "")[:512],
        session_key=request.session.session_key or "",
        failure_reason=failure_reason[:255],
    )


def record_admin_audit(
    request: HttpRequest | None,
    *,
    actor: User | None,
    action: str,
    target_model: str,
    target_id: str = "",
    summary: str,
    details: dict | None = None,
) -> AdminAuditLog:
    """Persist an AdminAuditLog record for important institutional changes."""
    return AdminAuditLog.objects.create(
        actor=actor if (actor and actor.is_authenticated) else None,
        action=action,
        target_model=target_model,
        target_id=str(target_id)[:64],
        summary=summary[:255],
        details=details or {},
        ip_address=get_client_ip(request) if request is not None else None,
    )
