"""Mailtaal vóór verzenden duurzaam vastleggen (COMMIT_67, docs/features/meertaligheid.md).

`vastleg_mailcontext` maakt per tenant, bestaande logische event-ID en ontvanger één
`CommunicationContext` aan, of geeft de bestaande terug: een retry krijgt dezelfde rij en
een intussen gewijzigd profiel verandert die niet. De taal komt uit bekende objecten die
de aanroeper meegeeft, nooit uit het mailadres:

1. factuur, order of vaste bestelling: hun opgeslagen documenttaal;
2. medewerker: zijn werktaal (vrijgaveregel), anders de tenantstandaard;
3. klant zonder document: zijn voorkeur (vrijgaveregel), anders de tenantstandaard;
4. geen persoon: de meegegeven gasttaal van het verzoek (vrijgaveregel, COMMIT_77C002), anders
   de tenantstandaard (ook voor de gedeelde tenantmailbox); zonder vrijgave NL.

Fail-closed: een object van een andere tenant, objecten die niet bij elkaar horen, een
leeg adres of event-ID, of een bestaande rij met andere objecten weigert met `ValueError`.
Verstuurt niets.
"""

from __future__ import annotations

from contextlib import AbstractContextManager
from typing import Any

from django.db import IntegrityError, transaction

from core.language_policy import require_supported_language, resolve_interactive_language
from core.models import Tenant
from notifications.communication_models import CommunicationContext, normalize_recipient

_DOCUMENT_KEYS = (("invoice", "invoice_id"), ("order", "order_id"), ("schedule", "schedule_id"))


def _context_ids(tenant: Tenant, objects: dict[str, Any]) -> dict[str, int]:
    """IDs van de meegegeven objecten; elk moet van deze tenant zijn en bij de klant horen."""
    ids: dict[str, int] = {}
    for name, value in objects.items():
        if value is None:
            continue
        if getattr(value, "tenant_id", None) != tenant.pk or not value.pk:
            raise ValueError("context_wrong_tenant")
        ids[f"{name}_id"] = int(value.pk)
    customer_id = ids.get("customer_id")
    for name in ("invoice", "order", "schedule"):
        value = objects.get(name)
        owner = getattr(value, "customer_id", None)
        if value is not None and customer_id is not None and owner not in (None, customer_id):
            raise ValueError("context_mismatch")
    return ids


def _language(tenant: Tenant, objects: dict[str, Any], guest_language: str = "") -> str:
    for name, _ in _DOCUMENT_KEYS:
        value = objects.get(name)
        if value is not None:
            # Opgeslagen documenttaal; vrijgave telt niet (historische communicatie).
            return require_supported_language(value.language)
    for name in ("staff", "customer"):
        value = objects.get(name)
        if value is not None:
            return resolve_interactive_language(tenant, value.language_preference)
    return resolve_interactive_language(tenant, guest_language or None)


def vastleg_mailcontext(
    *,
    tenant: Tenant,
    event_key: str,
    recipient: str,
    order: Any = None,
    customer: Any = None,
    schedule: Any = None,
    invoice: Any = None,
    staff: Any = None,
    guest_language: str = "",
) -> CommunicationContext:
    """Geef de vaste context van deze mail voor deze ontvanger; maak hem zo nodig aan.

    Waarheids-contract: idempotent op (tenant, event_key, ontvanger); twee ontvangers van
    hetzelfde event krijgen elk een eigen rij; een bestaande rij wordt nooit herschreven.
    """
    # audit: geen gebruikersactie - legt alleen de context van een systeemmail vast.
    address = normalize_recipient(recipient)
    if not address or not (event_key or "").strip():
        raise ValueError("context_identity_missing")
    objects = {
        "order": order,
        "customer": customer,
        "schedule": schedule,
        "invoice": invoice,
        "staff": staff,
    }
    ids = _context_ids(tenant, objects)
    existing = CommunicationContext.objects.for_tenant(tenant).filter(
        event_key=event_key, recipient=address
    )
    found: Any = existing.first()
    if found is None:
        try:
            with transaction.atomic():
                return CommunicationContext.objects.create(
                    tenant=tenant,
                    event_key=event_key,
                    recipient=address,
                    language=_language(tenant, objects, guest_language),
                    context_ids=ids,
                )
        except IntegrityError:
            # Gelijktijdige poging won: lees haar rij en toets hem net zo.
            found = existing.get()
    if found.context_ids != ids:
        raise ValueError("context_conflict")
    context: CommunicationContext = found
    return context


def context_voor_queue(
    *,
    tenant: Tenant,
    event_key: str,
    recipient: str,
    order: Any = None,
    customer: Any = None,
    invoice: Any = None,
    schedule: Any = None,
    staff: Any = None,
    guest_language: str = "",
) -> CommunicationContext | None:
    """Leg de context vast en geef hem terug als de queue hem nu mag dragen (COMMIT_74).

    Voor aanroepers die een mail na commit enqueuen: een weigering daar zou de al
    vastgelegde order of betaling laten falen. Daarom fail-safe naar het oude pad: lukt
    vastleggen niet, of staat `MAIL_CONTEXT_EMISSION` uit bij een niet-NL-context, dan
    `None` en gaat de mail zoals vóór deze reeks (NL, zonder referentie). Elke terugval
    wordt gelogd.
    """
    from django.conf import settings

    from core.logging import get_logger
    from notifications.email_queue.render_language import LEGACY_LANGUAGE

    log = get_logger(__name__)
    try:
        context = vastleg_mailcontext(
            tenant=tenant,
            event_key=event_key,
            recipient=recipient,
            order=order,
            customer=customer,
            invoice=invoice,
            schedule=schedule,
            staff=staff,
            guest_language=guest_language,
        )
    except ValueError as exc:
        log.warning("mail_context_fallback_nl", event_key=event_key, reason=str(exc))
        return None
    if context.language != LEGACY_LANGUAGE and not getattr(
        settings, "MAIL_CONTEXT_EMISSION", False
    ):
        log.info("mail_context_waits_for_rollout", event_key=event_key)
        return None
    return context


def directe_ordermailcontext(order: Any, soort: str, recipient: str) -> CommunicationContext | None:
    """Vaste mailcontext in de taal van de bestelling voor een directe ordermail (74C001).

    De directe route kent geen retry: elke verzending is een eigen event, met een unieke ID
    zonder adres of token. `None` (uitrol uit of weigering) laat de mail NL zoals vroeger.
    """
    from uuid import uuid4

    return context_voor_queue(
        tenant=order.tenant,
        event_key=f"{soort}-direct:{order.pk}:{uuid4().hex}",
        recipient=recipient,
        order=order,
        customer=order.customer,
    )


def in_contexttaal(context: CommunicationContext | None) -> AbstractContextManager[Any]:
    """Presentatietaal van `context` voor het bouwen van de mailcontext; zonder context niets."""
    from contextlib import nullcontext

    from notifications.email_queue.render_language import presentatietaal

    return presentatietaal(str(context.language)) if context is not None else nullcontext()
