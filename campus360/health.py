"""Health check endpoint verifying database, cache, and real-time channel readiness."""
import uuid

try:
    from channels.layers import get_channel_layer
except ImportError:
    get_channel_layer = None
from django.conf import settings
from django.core.cache import cache
from django.db import connections
from django.http import JsonResponse


def health_check_view(request):
    """Return HTTP 200 when core services respond cleanly, or 503 on database failure."""
    checks = {"database": "ok", "cache": "ok", "channels": "ok"}
    healthy = True

    try:
        with connections["default"].cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except Exception:
        checks["database"] = "unavailable"
        healthy = False

    probe_key = f"campus360:health:{uuid.uuid4().hex}"
    try:
        cache.set(probe_key, "1", timeout=5)
        if cache.get(probe_key) != "1":
            checks["cache"] = "degraded"
        cache.delete(probe_key)
    except Exception:
        checks["cache"] = "unavailable"

    if get_channel_layer is None:
        checks["channels"] = "wsgi-mode"
    else:
        try:
            layer = get_channel_layer()
            if layer is None:
                checks["channels"] = "unconfigured"
        except Exception:
            checks["channels"] = "unavailable"

    status_code = 200 if healthy else 503
    return JsonResponse(
        {
            "status": "ok" if healthy else "error",
            "checks": checks,
            "open_access": bool(getattr(settings, "OPEN_ACCESS_MODE", False)),
            "service": "campus360",
        },
        status=status_code,
    )
