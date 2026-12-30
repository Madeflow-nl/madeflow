"""Healthcheck-task voor de email-queue worker.

Triviale task om worker-bereikbaarheid te bewijzen via Celery's autodiscover-
en eager-modus. Geen DB, geen externe calls; pure round-trip-test.
"""

from __future__ import annotations

from celery import shared_task


@shared_task(name="notifications.email_queue.healthcheck")  # type: ignore[untyped-decorator]
def healthcheck() -> str:
    return "ok"
