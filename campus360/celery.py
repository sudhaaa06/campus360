"""Celery application configuration and scheduled task integration for Campus360."""
import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "campus360.settings")

app = Celery("campus360")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
