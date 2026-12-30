"""Provider-alerts voor de email-queue.

Verstuurt platform-admin een mail bij Mailgun-config of -server-issues
(auth, billing, domein, 5xx). NIET bij tenant-data-issues (400 bad
address, 422 content rejected): die zijn de verantwoordelijkheid
van de tenant zelf.

Throttle via Redis: max 1 alert per uur per HTTP-status. Voorkomt dat
een 30-minuten Mailgun-outage 100 admin-mails veroorzaakt.
"""

from __future__ import annotations

from django.conf import settings

from core.logging import get_logger
from notifications.email_queue._redis import get_redis

logger = get_logger(__name__)

# HTTP statuses die platform-admin aandacht vereisen (config/account/server).
# NIET 400/422: dat zijn data-issues van de tenant (slecht adres, content reject).
_PROVIDER_ALERT_STATUSES = frozenset({401, 402, 403, 404, 413})
_ALERT_THROTTLE_TTL_SEC = 3600  # 1u tussen alerts van dezelfde status
_ALERT_THROTTLE_PREFIX = "emqueue:alert:"


def is_provider_alert_worthy(status_code: int | None) -> bool:
    """True als deze Mailgun HTTP-status om platform-admin aandacht vraagt."""
    if status_code is None:
        return False
    if status_code in _PROVIDER_ALERT_STATUSES:
        return True
    return 500 <= status_code < 600  # alle 5xx (throttle dempt storm)


def send_provider_alert(
    status_code: int, tenant_id: int, mail_type: str, recipient: str, message: str
) -> bool:
    """Stuur 1 admin-mail bij eerste optreden van deze status in laatste uur.

    Returns True als de mail is verstuurd, False als geskipt vanwege throttle
    of ontbrekende admin-recipient.
    """
    throttle_key = f"{_ALERT_THROTTLE_PREFIX}{status_code}"
    if not get_redis().set(throttle_key, "1", ex=_ALERT_THROTTLE_TTL_SEC, nx=True):
        logger.info("email_queue_alert_throttled", status_code=status_code)
        return False

    admin_email: str = getattr(settings, "LANDING_NOTIFY_EMAIL", "") or ""
    if not admin_email:
        logger.warning("email_queue_alert_no_admin_email", status_code=status_code)
        return False

    # Synchroon via services-laag - NIET via queue zelf (recursie-risico bij
    # queue-uitval).
    from notifications.services import send_email

    return send_email(
        template_name="emails/queue_provider_alert.html",
        context={
            "subject": f"[MadeFlow] Email-queue alert: HTTP {status_code} van Mailgun",
            "status_code": status_code,
            "tenant_id": tenant_id,
            "mail_type": mail_type,
            "recipient": recipient,
            "error_message": message,
        },
        recipient_email=admin_email,
        email_type="queue_provider_alert",
    )


_DEAD_LETTER_ALERT_THROTTLE_TTL_SEC = 3600  # 1u tussen drempel-alerts per tenant
_DEAD_LETTER_ALERT_PREFIX = "emqueue:dlalert:"


def send_dead_letter_threshold_alert(tenant_id: int, count: int) -> bool:
    """Stuur 1 admin-mail als de open dead-letter-backlog de drempel haalt (COMMIT_6).

    Boven ``MAIL_DEAD_LETTER_ALERT_THRESHOLD`` (een echte storing, geen losse hik):
    een DIRECTE melding aan de operator, per tenant gethrottled op 1/uur zodat 50
    gefaalde mails niet 50 mails veroorzaken. Onder de drempel blijft het stil
    (in-app Alert + dagelijkse digest, keuze 3a). Synchroon via de services-laag,
    NIET via de queue (recursie-risico bij queue-uitval).

    Returns True als de mail is verstuurd, False bij throttle of ontbrekende
    admin-recipient (fail-closed: geen mail liever dan een crash in de handler).
    """
    throttle_key = f"{_DEAD_LETTER_ALERT_PREFIX}{tenant_id}"
    if not get_redis().set(throttle_key, "1", ex=_DEAD_LETTER_ALERT_THROTTLE_TTL_SEC, nx=True):
        logger.info("email_queue_dead_letter_alert_throttled", tenant_id=tenant_id)
        return False

    admin_email: str = getattr(settings, "LANDING_NOTIFY_EMAIL", "") or ""
    if not admin_email:
        logger.warning("email_queue_dead_letter_alert_no_admin_email", tenant_id=tenant_id)
        return False

    from notifications.services import send_email

    return send_email(
        template_name="emails/queue_dead_letter_alert.html",
        context={
            "subject": f"[MadeFlow] {count} mails niet verstuurd (tenant {tenant_id})",
            "tenant_id": tenant_id,
            "count": count,
        },
        recipient_email=admin_email,
        email_type="queue_dead_letter_alert",
    )
