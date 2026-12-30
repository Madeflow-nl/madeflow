"""Provider-agnostische kern: een genormaliseerd afleverevent verwerken.

Eén pad voor beide providers — de Mailgun-webhook (`views.mailgun_webhook_view`)
én de Postmark-tracking-listener (`webhook_tracking`) mappen hun provider-event
naar dezelfde genormaliseerde velden en roepen `record_delivery_event` aan. Die
slaat de `EmailDeliveryLog` op (idempotent) en voedt de bestaande alert- en
auto-retry-logica. Zo leeft de event->log+alert/retry-flow op één plek.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from django.db import IntegrityError, transaction

from core.logging import get_logger

from .communication_models import CommunicationContext, normalize_recipient
from .models import EmailDeliveryLog
from .services.bounce_retry import resolve_bounce_retry
from .services.pending_bounce_alerts import suppress_pending_alerts_for_delivery
from .webhook_service import create_bounce_alert, create_spam_complaint_alert

if TYPE_CHECKING:
    from core.models import Tenant

logger = get_logger(__name__)


def context_for_event(
    tenant: Tenant, ref: object, recipient_email: str
) -> CommunicationContext | None:
    """De mailcontext uit de providermetadata, alleen als hij bij tenant en ontvanger hoort.

    Fail-closed tegen spoofing: een referentie van een andere tenant of ontvanger, of geen
    geheel getal, wordt niet gekoppeld (wel gelogd). Oude events zonder referentie: None.
    """
    if ref in (None, ""):
        return None
    try:
        pk = int(str(ref))
    except ValueError:
        pk = 0
    context: CommunicationContext | None = (
        CommunicationContext.objects.for_tenant(tenant).filter(pk=pk).first() if pk > 0 else None
    )
    if context is None or context.recipient != normalize_recipient(recipient_email):
        logger.warning("delivery_context_mismatch", tenant_id=tenant.pk, ref=str(ref)[:32])
        return None
    return context


def record_delivery_event(
    *,
    tenant: Tenant,
    event_type: str,
    recipient_email: str,
    sender_domain: str,
    email_type: str = "",
    order_id: int | None = None,
    invoice_id: int | None = None,
    mailgun_event_id: str = "",
    provider_event_id: str = "",
    provider_message_id: str = "",
    error_code: str = "",
    error_message: str = "",
    mta_response: str = "",
    severity: str = "",
    communication_context_ref: object = None,
) -> EmailDeliveryLog | None:
    """Sla een genormaliseerd afleverevent op + voer alert/retry uit (idempotent).

    Dedup op het gevulde event-id: `provider_event_id` (Postmark) of
    `mailgun_event_id` (Mailgun). Een dubbel event levert geen tweede rij ->
    returnt dan ``None``. Anders de aangemaakte log. Alert/retry-dispatch volgt
    de EventType: bounce-alert bij (TEMPORARY/PERMANENT)_FAIL, spam-alert bij
    COMPLAINED, en een geslaagde DELIVERED lost een openstaande retry op.

    De ``.exists()``-checks zijn de snelle dedup voor sequentiële dubbels; de
    partial-unique-constraint + ``IntegrityError``-vangnet dekt de race waarin
    twee identieke events tegelijk binnenkomen (anders een transiente 500 +
    Sentry-ruis terwijl de provider toch herstuurt).
    """
    # Dedup op het gevulde event-id; globaal uniek, dus geen tenant-context nodig.
    if provider_event_id:
        # tenant-unscoped: globale idempotentie op een uniek provider-event-id.
        if EmailDeliveryLog.objects.filter(provider_event_id=provider_event_id).exists():
            return None
    if mailgun_event_id:
        # tenant-unscoped: globale idempotentie op een uniek mailgun-event-id.
        if EmailDeliveryLog.objects.filter(mailgun_event_id=mailgun_event_id).exists():
            return None

    try:
        # atomic zodat een race-IntegrityError de buiten-transactie niet vergiftigt.
        with transaction.atomic():
            log = EmailDeliveryLog.objects.create(
                tenant=tenant,
                event_type=event_type,
                recipient_email=recipient_email,
                sender_domain=sender_domain,
                email_type=email_type,
                order_id=order_id,
                invoice_id=invoice_id,
                mailgun_event_id=mailgun_event_id,
                provider_event_id=provider_event_id,
                provider_message_id=provider_message_id,
                error_code=error_code[:20],
                error_message=error_message,
                mta_response=mta_response,
                severity=severity,
                communication_context=context_for_event(
                    tenant, communication_context_ref, recipient_email
                ),
            )
    except IntegrityError:
        # Race: een gelijktijdig identiek event won de unique-constraint. Geen
        # tweede rij, geen alert/retry-dispatch -> behandel als duplicaat.
        return None

    if event_type in (
        EmailDeliveryLog.EventType.PERMANENT_FAIL,
        EmailDeliveryLog.EventType.TEMPORARY_FAIL,
    ):
        create_bounce_alert(log)
    elif event_type == EmailDeliveryLog.EventType.COMPLAINED:
        create_spam_complaint_alert(log)
    elif event_type == EmailDeliveryLog.EventType.DELIVERED:
        # Een geslaagde bezorging lost een openstaande bounce-retry op (sweep stopt).
        resolve_bounce_retry(
            tenant=tenant,
            mail_type=log.email_type,
            order_id=log.order_id,
            recipient=log.recipient_email,
            communication_context=log.communication_context,
        )
        # ... en trekt een wachtende bounce-melding van dezelfde mail in. Die
        # twee events komen bij een tijdelijke weigering seconden na elkaar en
        # in willekeurige volgorde binnen.
        suppress_pending_alerts_for_delivery(log)

    return log
