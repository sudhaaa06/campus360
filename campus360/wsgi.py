"""WSGI config for Campus360 (includes safe serverless SQLite bootstrap on Vercel)."""
import logging
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "campus360.settings")
application = get_wsgi_application()

logger = logging.getLogger(__name__)


def _bootstrap_vercel_ephemeral_db() -> None:
    """Initialize SQLite tables in /tmp if no DATABASE_URL is configured on Vercel."""
    import io
    from django.conf import settings
    from django.core.management import call_command
    from django.db import connections

    if not getattr(settings, "IS_VERCEL", False) or getattr(settings, "DATABASE_URL", ""):
        return

    db_cfg = settings.DATABASES.get("default", {})
    if "sqlite3" not in db_cfg.get("ENGINE", ""):
        return

    try:
        conn = connections["default"]
        if "accounts_user" not in conn.introspection.table_names():
            call_command("migrate", interactive=False, verbosity=0, stdout=io.StringIO())
        from apps.accounts.models import User

        if not User.objects.filter(is_active=True).exists():
            # Avoid heavy PBKDF2 loops on serverless cold starts when login is bypassed.
            User.objects.get_or_create(
                email="admin@campus360.edu",
                defaults={
                    "full_name": "Campus360 Administrator",
                    "role": User.Role.SUPER_ADMIN,
                    "is_active": True,
                    "is_staff": True,
                    "is_superuser": True,
                },
            )
    except Exception as exc:
        logger.warning("Vercel SQLite cold-start bootstrap skipped: %s", exc)


_bootstrap_vercel_ephemeral_db()
app = application
