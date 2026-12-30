"""Provider-agnostische tracking-webhook (Anymail) — Postmark-pad.

Anymail's `PostmarkTrackingWebhookView` normaliseert Postmark-events naar het
`tracking`-signaal. Wij hangen er één listener aan die het genormaliseerde event
naar `record_delivery_event` mapt — dezelfde log+alert/retry-kern als de
Mailgun-webhook. De Mailgun-functie-view blijft tijdens dual-provider naast deze
route bestaan; alleen Postmark vuurt dit signaal af (geen dubbele verwerking).

Beveiliging: Anymail's basisklasse is fail-OPEN bij een lege `WEBHOOK_SECRET`
(alleen een warning). `FailClosedPostmarkTrackingWebhookView` dwingt fail-closed
af: zonder geconfigureerde secret weigeren we de request (HTTP 400) i.p.v. 'm
open te zetten.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from anymail.exceptions import AnymailWebhookValidationFailure
from anymail.signals import tracking
from anymail.webhooks.postmark import PostmarkTrackingWebhookView
from django.apps import apps
from django.dispatch import receiver

from core.logging import get_logger

from .delivery_events import record_delivery_event
from .models import EmailDeliveryLog
from .provider_metadata import context_ref
from .webhook_service import resolve_tenant

if TYPE_CHECKING:
    from django.http import HttpRequest

logger = get_logger(__name__)


class FailClosedPostmarkTrackingWebhookView(PostmarkTrackingWebhookView):  # type: ignore[misc]
    """Postmark tracking-webhook die fail-closed weigert zonder WEBHOOK_SECRET.

    Anymail roept *alle* `validate_request`-definities in de MRO aan; wij voegen
    enkel de secret-aanwezigheidscheck toe (geen super-call nodig — de basic-auth
    vergelijking van de basisklasse draait apart wanneer er wél een secret staat).
    """

    warn_if_no_basic_auth = False  # wij weigeren zelf hard; losse warning overbodig

    def validate_request(self, request: HttpRequest) -> None:
        if not self.basic_auth:
            raise AnymailWebhookValidationFailure(
                "Anymail WEBHOOK_SECRET ontbreekt; tracking-webhook fail-closed geweigerd."
            )


# Genormaliseerd Anymail event_type -> onze EventType. `bounced` splitsen we nog
# op de ruwe Postmark `Type` (SoftBounce = tijdelijk). Niet-gemapte types
# (opened/clicked/queued/sent/unsubscribed/...) slaan we niet op.
_EVENT_TYPE_MAP = {
    "delivered": EmailDeliveryLog.EventType.DELIVERED,
    "complained": EmailDeliveryLog.EventType.COMPLAINED,
    "deferred": EmailDeliveryLog.EventType.TEMPORARY_FAIL,
    "rejected": EmailDeliveryLog.EventType.PERMANENT_FAIL,
    "failed": EmailDeliveryLog.EventType.PERMANENT_FAIL,
}


def _map_event_type(event_type: str, raw_type: str) -> str | None:
    """Map het genormaliseerde event_type naar onze EventType (of None = niet opslaan)."""
    if event_type == "bounced":
        # Hard- en SoftBounce komen beide als `bounced`; alleen de ruwe Type scheidt ze.
        if raw_type == "SoftBounce":
            return EmailDeliveryLog.EventType.TEMPORARY_FAIL
        return EmailDeliveryLog.EventType.PERMANENT_FAIL
    return _EVENT_TYPE_MAP.get(event_type)


def _int_or_none(value: object) -> int | None:
    """Parse een metadata-waarde naar int, of None bij leeg/ongeldig."""
    if value in (None, ""):
        return None
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def _dedup_id(event_id: object, record_type: str, message_id: str, recipient: str) -> str:
    """Stabiel dedup-id: Postmark's event-id, of een samengestelde fallback.

    Postmark levert alleen bij bounce-events een `ID`; voor delivery/complaint
    valt het terug op RecordType+MessageID+recipient (stabiel per event).
    """
    if event_id:
        return str(event_id)
    return f"{record_type}:{message_id}:{recipient}"


def _apply_platform_delivery(platform_message_id: str, our_event_type: str) -> None:
    """Map onze EventType naar de platform-mail afleverstatus en pas die toe.

    Hergebruikt ``apply_delivery_event`` (genormaliseerde vocab, idempotent). Een
    TEMPORARY_FAIL is niet definitief -> geen status-wijziging. Zonder de private app
    platform_mail is er geen postvak: dan niets doen.
    """
    if not apps.is_installed("platform_mail"):
        return
    from platform_mail.services import apply_delivery_event

    if our_event_type == EmailDeliveryLog.EventType.DELIVERED:
        apply_delivery_event(platform_message_id, "delivered")
    elif our_event_type == EmailDeliveryLog.EventType.COMPLAINED:
        apply_delivery_event(platform_message_id, "complained")
    elif our_event_type == EmailDeliveryLog.EventType.PERMANENT_FAIL:
        apply_delivery_event(platform_message_id, "failed", "permanent")


@receiver(tracking)
def handle_postmark_tracking(
    sender: object, event: object, esp_name: str = "", **kwargs: object
) -> None:
    """Verwerk een genormaliseerd Anymail tracking-event tot een EmailDeliveryLog."""
    if getattr(event, "event_type", "") == "unsubscribed":
        from notifications.services.newsletter_unsubscribe import apply_provider_unsubscribe

        apply_provider_unsubscribe(event, provider=esp_name)
        return
    esp_event = getattr(event, "esp_event", None) or {}
    raw_type = esp_event.get("Type", "") if isinstance(esp_event, dict) else ""

    our_event_type = _map_event_type(getattr(event, "event_type", "") or "", raw_type)
    if our_event_type is None:
        return  # open/click/queued/... -> niet opslaan (spiegelt de Mailgun-view)

    metadata = getattr(event, "metadata", None) or {}
    recipient = getattr(event, "recipient", "") or ""
    message_id = getattr(event, "message_id", "") or ""

    # Platform-mail (MadeFlow-postvak): geen tenant, eigen afleverstatus-pad
    # (spiegelt de Mailgun-view-aftak). Vóór de tenant-resolutie, want platform-
    # mail draagt geen tenant_id.
    platform_message_id = metadata.get("platform_message_id")
    if platform_message_id:
        _apply_platform_delivery(str(platform_message_id), our_event_type)
        return

    tenant = resolve_tenant(metadata, "")
    if tenant is None:
        logger.warning(
            "postmark_tracking_unknown_tenant",
            message_id=message_id,
            recipient=recipient,
        )
        return  # fail-closed: geen herleidbare tenant -> geen cross-tenant log

    record_type = esp_event.get("RecordType", "") if isinstance(esp_event, dict) else ""
    record_delivery_event(
        tenant=tenant,
        event_type=our_event_type,
        recipient_email=recipient,
        sender_domain=tenant.sender_domain or tenant.mailgun_domain,
        email_type=str(metadata.get("email_type", "")),
        order_id=_int_or_none(metadata.get("order_id")),
        invoice_id=_int_or_none(metadata.get("invoice_id")),
        provider_event_id=_dedup_id(
            getattr(event, "event_id", None), record_type, message_id, recipient
        ),
        # Per MAIL gelijk (anders dan provider_event_id, dat per EVENT verschilt),
        # zodat de bounce en de bezorging van dezelfde mail te koppelen zijn.
        provider_message_id=message_id,
        # Postmark's gestructureerde Type (HardBounce/SoftBounce/Blocked/...) in
        # error_code; classify_bounce mapt hierop (C8, structured-first).
        error_code=str(esp_event.get("Type", "") or "") if isinstance(esp_event, dict) else "",
        error_message=(
            (esp_event.get("Description", "") or "") if isinstance(esp_event, dict) else ""
        ),
        # De werkelijke SMTP-respons van de ontvangende server. error_message
        # draagt alleen de boilerplate die bij het bounce-type hoort ("mailbox
        # full, account disabled, ..."), voor elke SoftBounce identiek; de echte
        # reden (RBL-blokkade, onbekende gebruiker) staat uitsluitend hier.
        mta_response=str(getattr(event, "mta_response", "") or ""),
        communication_context_ref=context_ref(metadata),
        severity=(
            "permanent"
            if our_event_type == EmailDeliveryLog.EventType.PERMANENT_FAIL
            else "temporary" if our_event_type == EmailDeliveryLog.EventType.TEMPORARY_FAIL else ""
        ),
    )
