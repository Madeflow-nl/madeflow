"""Celery task discovery entrypoint voor de notifications-app.

Celery's `app.autodiscover_tasks()` scant `<app>.tasks` voor elke INSTALLED_APP.
Tasks die in sub-packages wonen (zoals `notifications.email_queue.healthcheck`)
worden NIET automatisch gevonden - daarom worden ze hier ge-re-exporteerd zodat
ze bij worker-startup registreren.

Bij uitbreiding met meer email-queue tasks (COMMIT_3 `send_email_task` etc.):
voeg de imports hier toe, niet ergens anders.
"""

from __future__ import annotations

from celery import shared_task

from core.logging import get_logger
from notifications.email_queue.healthcheck import healthcheck  # noqa: F401
from notifications.email_queue.tasks import send_email_task  # noqa: F401
from notifications.exceptions import MailTransient

__all__ = ("healthcheck", "send_email_task", "sync_broadcast_suppression")

logger = get_logger(__name__)


@shared_task(  # type: ignore[untyped-decorator]
    name="notifications.sync_broadcast_suppression",
    autoretry_for=(MailTransient,),
    retry_backoff=True,
    retry_backoff_max=3600,
    retry_jitter=True,
    max_retries=10,
)
def sync_broadcast_suppression(tenant_id: int, email: str, suppress: bool) -> bool:
    """Zet een afmelding (of herinschrijving) door naar Postmark; retry bij netwerkfouten.

    docs/features/afmelden-een-klik.md. De lokale keuze staat al vast; deze taak kan
    alleen de providerkant nog niet gelijk hebben, nooit de afmelding ongedaan maken.
    """
    from core.models import Tenant
    from notifications.services.broadcast_suppression import push_broadcast_suppression

    tenant = Tenant.objects.filter(pk=tenant_id).first()
    if tenant is None:
        logger.warning("newsletter_suppression_failed", tenant_id=tenant_id, reason="tenant")
        return False
    return push_broadcast_suppression(tenant, email, suppress=suppress)
