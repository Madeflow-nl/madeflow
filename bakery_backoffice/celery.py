"""Celery application skeleton.

Wordt geactiveerd door `bakery_backoffice/__init__.py` zodat `@shared_task`
overal werkt. Geen workers in dit commit; zie PLAN_EMAIL_QUEUE COMMIT_2.
"""

from __future__ import annotations

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "bakery_backoffice.settings.deploy")

app = Celery("bakery_backoffice")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
