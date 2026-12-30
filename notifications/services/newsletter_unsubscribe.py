"""Alleen een geauthenticeerd provider-event met bekend verzendbewijs mag afmelden."""

from __future__ import annotations

from typing import Any

from django.core import signing
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from core.logging import get_logger
from customers.models import NewsletterConsent
from customers.services.newsletter_consent import (
    MAILBOX_PROOF_SALT,
    MailboxContext,
    unsubscribe_newsletter,
)
from notifications.models import BroadcastDelivery

logger = get_logger(__name__)


def _bound_receipt(event: Any, provider: str) -> tuple[BroadcastDelivery, dict[str, Any]] | None:
    raw = getattr(event, "esp_event", None)
    if (
        provider != "Postmark"
        or not isinstance(raw, dict)
        or raw.get("RecordType") != "SubscriptionChange"
        or raw.get("SuppressSending") is not True
        or raw.get("SuppressionReason") != "ManualSuppression"
        or type(raw.get("ServerID")) is not int
        or not isinstance(raw.get("MessageStream"), str)
        or not isinstance(raw.get("Recipient"), str)
    ):
        return None
    metadata = getattr(event, "metadata", None) or {}
    tenant_id = metadata.get("tenant_id") if isinstance(metadata, dict) else None
    if not isinstance(tenant_id, str) or not tenant_id.isdigit():
        logger.warning("newsletter_unsubscribe_unbound", reason="tenant")
        return None
    receipts = (
        BroadcastDelivery.objects.select_for_update()
        .filter(
            tenant_id=int(tenant_id),
            server_id=raw["ServerID"],
            stream=raw["MessageStream"],
            email=raw["Recipient"].strip().lower(),
        )
        .select_related("tenant")
    )
    message_id = raw.get("MessageID")
    if not isinstance(message_id, str) or not message_id:
        # Handmatige providerwijziging zonder bericht/metadata: niet gokken op alleen een mailbox.
        logger.warning("newsletter_unsubscribe_unbound", reason="message")
        return None
    receipt = receipts.filter(provider_message_id=message_id).first()
    if receipt is None:
        logger.warning("newsletter_unsubscribe_unbound", reason="receipt")
        return None
    return receipt, raw


@transaction.atomic
def apply_provider_unsubscribe(event: Any, *, provider: str) -> bool:
    # audit: geen gebruikersactie - centrale consentservice logt geverifieerde providerkeuze.
    bound = _bound_receipt(event, provider)
    if bound is None:
        return False
    receipt, raw = bound
    try:
        changed = parse_datetime(str(raw.get("ChangedAt", "")))
    except ValueError:
        return False
    if changed is None or timezone.is_naive(changed):
        logger.warning("newsletter_unsubscribe_unbound", reason="timestamp")
        return False
    if receipt.unsubscribed_at is not None and changed <= receipt.unsubscribed_at:
        return True
    consent = (
        NewsletterConsent.objects.select_for_update()
        .filter(tenant=receipt.tenant, email=receipt.email)
        .first()
    )
    if consent is not None and consent.confirmed_at is not None and changed < consent.confirmed_at:
        receipt.unsubscribed_at = changed
        receipt.save(update_fields=["unsubscribed_at"])
        return True
    proof = MailboxContext(
        signing.dumps(
            {
                "scope": "newsletter-unsubscribe",
                "tenant": receipt.tenant_id,
                "email": receipt.email,
            },
            salt=f"{MAILBOX_PROOF_SALT}.unsubscribe",
        )
    )
    unsubscribe_newsletter(receipt.tenant, proof, source="postmark-unsubscribe")
    receipt.unsubscribed_at = changed
    receipt.save(update_fields=["unsubscribed_at"])
    return True
