"""Campus360 Django project package exposing the Celery app cleanly."""
from campus360.celery import app as celery_app

__all__ = ("celery_app",)
