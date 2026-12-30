"""Uitgestelde meldingen over tijdelijke bounces.

Een tijdelijke weigering is geen uitslag. Outlook weigert een mail regelmatig op
de ene inkomende server en accepteert 'm seconden later op de volgende; Postmark
meldt dan zowel een SoftBounce als een Delivery voor hetzelfde bericht. Meteen
alarm slaan levert dan een melding over post die gewoon is aangekomen. Bij
bestelling 20942 gebeurde dat vier keer op rij bij dezelfde klant.

Daarom wacht een tijdelijke bounce op ``alert_state = PENDING``, waarna een van
twee dingen gebeurt:

- er komt alsnog een bezorging van dezelfde mail binnen -> ``SUPPRESSED``, er
  wordt niets gemeld (``suppress_pending_alerts_for_delivery``);
- die komt niet binnen het venster -> alsnog melden (``confirm_due_alerts``,
  gedraaid door de ``*/15``-sweep).

Koppelen gebeurt op ``provider_message_id``: per event verschillend, maar per
mail gelijk. Ontbreekt dat id (het oude Mailgun-pad vulde het niet), dan valt de
koppeling terug op tenant + adres + mailtype + subject.
"""

from __future__ import annotations

from datetime import timedelta

from django.db.models import Q, QuerySet
from django.utils import timezone

from core.logging import get_logger
from notifications.models import EmailDeliveryLog

logger = get_logger(__name__)

# Hoe lang een tijdelijke bounce mag wachten op een alsnog geslaagde bezorging.
# De waargenomen inhaalslag lag tussen 2 en 23 seconden; tien minuten is daar
# ruim boven en houdt de melding nog steeds dezelfde werkdag.
CONFIRM_AFTER = timedelta(minutes=10)


def _same_mail_filter(log: EmailDeliveryLog) -> Q:
    """Welke rijen horen bij dezelfde verstuurde mail als ``log``."""
    if log.provider_message_id:
        return Q(provider_message_id=log.provider_message_id)
    # Mailgun-pad en oudere rijen dragen geen bericht-id. Dan is de combinatie
    # van ontvanger, mailtype en subject de beste beschikbare koppeling.
    return Q(
        recipient_email__iexact=log.recipient_email,
        email_type=log.email_type,
        order_id=log.order_id,
        invoice_id=log.invoice_id,
    )


def already_delivered(log: EmailDeliveryLog) -> bool:
    """Is dezelfde mail al eens als bezorgd gemeld?

    De twee events komen in willekeurige volgorde binnen. Bij bestelling 20942
    kwam de bezorging drie van de vier keer eerder dan de weigering, met een
    tussenpoos van een tot vier seconden. Zonder deze check zou zo'n bounce als
    PENDING blijven staan en tien minuten later alsnog gemeld worden, terwijl de
    mail gewoon is aangekomen.
    """
    return (
        EmailDeliveryLog.objects.filter(
            _same_mail_filter(log),
            tenant=log.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
        )
        .exclude(pk=log.pk)
        .exists()
    )


def suppress_pending_alerts_for_delivery(log: EmailDeliveryLog) -> int:
    """Trek wachtende meldingen in zodra dezelfde mail alsnog is bezorgd.

    Returnt het aantal onderdrukte rijen. Idempotent: een tweede bezorging van
    dezelfde mail raakt geen rijen meer.
    """
    pending = EmailDeliveryLog.objects.filter(
        _same_mail_filter(log),
        tenant=log.tenant,
        alert_state=EmailDeliveryLog.AlertState.PENDING,
    )
    count = pending.update(alert_state=EmailDeliveryLog.AlertState.SUPPRESSED)
    if count:
        logger.info(
            "bounce_alert_suppressed_after_delivery",
            tenant_id=log.tenant_id,
            recipient=log.recipient_email,
            email_type=log.email_type,
            suppressed=count,
        )
    return count


def due_pending_alerts() -> QuerySet[EmailDeliveryLog]:
    """Wachtende bounces waarvan het venster verstreken is."""
    # Elke melding wordt daarna per log-rij afgehandeld met de tenant die eraan hangt.
    # tenant-unscoped: cron-sweep over alle tenants.
    return EmailDeliveryLog.objects.filter(
        alert_state=EmailDeliveryLog.AlertState.PENDING,
        created_at__lte=timezone.now() - CONFIRM_AFTER,
    ).select_related("tenant")


def confirm_due_alerts(*, dry_run: bool = False) -> int:
    """Meld alsnog wat binnen het venster niet is ingehaald door een bezorging.

    Returnt het aantal gemelde bounces. Een fout op een enkele rij laat de rest
    doorlopen: een kapotte melding mag de sweep niet stilzetten.
    """
    from notifications.webhook_service import emit_bounce_alert

    # audit: geen gebruikersactie - cron-sweep die een eerder ontvangen
    # provider-event alsnog meldt; de melding zelf is het spoor.
    confirmed = 0
    for log in due_pending_alerts():
        # Vangnet: mocht de bezorging de onderdrukking gemist hebben (webhook
        # verloren, race), dan nog steeds niet melden over post die aankwam.
        if already_delivered(log):
            if not dry_run:
                log.alert_state = EmailDeliveryLog.AlertState.SUPPRESSED
                log.save(update_fields=["alert_state"])
            continue
        if dry_run:
            confirmed += 1
            continue
        try:
            emit_bounce_alert(log)
        except Exception:
            logger.exception(
                "bounce_alert_confirm_failed",
                log_id=log.pk,
                tenant_id=log.tenant_id,
            )
            continue
        confirmed += 1
    return confirmed
