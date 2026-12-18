"""Campus360 Django project package exposing the Celery app cleanly when available."""
try:
    from campus360.celery import app as celery_app
except ImportError:
    celery_app = None

__all__ = ("celery_app",)
