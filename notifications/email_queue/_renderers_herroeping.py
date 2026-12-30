"""Mails rond de herroeping (docs/features/herroeping.md, Mails)."""

from __future__ import annotations

from typing import Any

from django.utils import timezone

from core.logging import get_logger
from core.services.host_urls import host_url

logger = get_logger(__name__)


def _herroeping(tenant_id: int, context_ids: dict[str, Any], mail_type: str) -> Any:
    """Herroeping van deze tenant; niet gevonden = dead-letter, nooit een mail."""
    from notifications.exceptions import MailgunPermanent
    from orders.models import Herroeping

    herroeping_id = context_ids.get("herroeping_id")
    herroeping = (
        Herroeping.objects.filter(pk=herroeping_id, tenant_id=tenant_id)
        .select_related("tenant", "order__customer", "retour")
        .first()
        if herroeping_id is not None
        else None
    )
    if herroeping is None:
        raise MailgunPermanent(
            f"{mail_type}: herroeping {herroeping_id} niet gevonden voor tenant {tenant_id}"
        )
    return herroeping


def herroeping_regels(herroeping: Any) -> list[str]:
    """Wat herroepen is, als "2x Koffie"."""
    from orders.services.herroeping_verwerken import regel_naam

    return [
        f"{regel.aantal}x {regel_naam(regel)}"
        for regel in herroeping.regels.select_related("orderregel__product").order_by("pk")
    ]


def render_herroeping_ontvangen(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str]:
    """Ontvangstbevestiging: wat herroepen is, datum en tijd van ontvangst, de volgende stap."""
    from django.template.loader import render_to_string

    from notifications.context.herroeping_mail import build_herroeping_ontvangen_context
    from notifications.services import _get_from_email, html_to_plain_text

    herroeping = _herroeping(tenant_id, context_ids, "herroeping_ontvangen")
    context = build_herroeping_ontvangen_context(herroeping)
    html_body = render_to_string("emails/herroeping_ontvangen.html", context)
    return (
        str(context["subject"]),
        html_body,
        html_to_plain_text(html_body),
        _get_from_email(herroeping.tenant),
    )


def bewaar_bevestiging_verstuurd(
    tenant_id: int, context_ids: dict[str, Any], message_id: str
) -> None:
    """Na verzenden: het moment en het message-id als bewijs op de herroeping (idempotent)."""
    # audit: geen gebruikersactie - bewijs van een verstuurde mail, door de mailtaak
    from orders.models import Herroeping

    herroeping_id = context_ids.get("herroeping_id")
    if herroeping_id is None:
        return
    bijgewerkt = Herroeping.objects.filter(
        pk=herroeping_id,
        tenant_id=tenant_id,
        bevestiging_verstuurd_op__isnull=True,
    ).update(bevestiging_verstuurd_op=timezone.now(), bevestiging_message_id=message_id[:255])
    if not bijgewerkt:
        logger.info("herroeping_bevestiging_al_vastgelegd", extra={"context_ids": context_ids})


def _bakker_stap(herroeping: Any) -> str:
    """Wat de bakker nu moet doen, als hele zin."""
    from orders.services.herroeping_verwerken import geld_binnen

    if herroeping.voor_verzending and not geld_binnen(herroeping.order):
        return (
            "Verstuur deze producten niet. Er is nog niets betaald, dus er hoeft niets terug."
            " Pas de bestelling aan en zet de herroeping daarna op verwerkt."
        )
    if herroeping.voor_verzending and herroeping.hele_bestelling:
        return "Verstuur deze bestelling niet. Open de bestelling en kies Niet versturen en terugbetalen."
    if herroeping.voor_verzending:
        return (
            "Haal deze producten uit de bestelling (verlaag het aantal of verwijder de regel) en"
            " betaal ze terug. Zet de herroeping daarna op verwerkt bij de bestelling."
        )
    if herroeping.retour is not None:
        return (
            "De klant stuurt de producten terug met een retourlabel. Je ziet de retour bij de"
            " bestelling."
        )
    return "Neem contact op met de klant over het terugsturen."


def render_herroeping_bakker(
    tenant_id: int, context_ids: dict[str, int]
) -> tuple[str, str, str, str]:
    """Seintje aan de bakker: wie, wat, wanneer ontvangen en wat er nu moet gebeuren."""
    from django.conf import settings
    from django.template.loader import render_to_string
    from django.urls import reverse

    from notifications.services import _get_from_email, html_to_plain_text
    from orders.services.herroeping import ontvangen_tekst

    herroeping = _herroeping(tenant_id, context_ids, "herroeping_bakker")
    order = herroeping.order
    nummer = order.order_number or ""
    subject = (
        f"Herroeping vóór verzending: {nummer} niet versturen"
        if herroeping.voor_verzending
        else f"Herroeping ontvangen: {nummer}"
    )
    pad = reverse("orders:detail", kwargs={"order_id": order.pk}, urlconf=settings.ROOT_URLCONF)
    context = {
        "subject": subject,
        "order_number": nummer,
        "naam": herroeping.naam,
        "email": herroeping.email,
        "ontvangen_op": ontvangen_tekst(herroeping),
        "regels": herroeping_regels(herroeping),
        "toelichting": herroeping.toelichting,
        "stap": _bakker_stap(herroeping),
        "order_url": f"{host_url(herroeping.tenant.get_backoffice_domain())}{pad}",
    }
    html_body = render_to_string("emails/herroeping_bakker.html", context)
    return subject, html_body, html_to_plain_text(html_body), _get_from_email(herroeping.tenant)


def bewaar_bakker_gemeld(tenant_id: int, context_ids: dict[str, Any], message_id: str) -> None:
    """Na verzenden: het moment waarop de bakker is gemeld (idempotent)."""
    # audit: geen gebruikersactie - verzendmoment van een melding, door de mailtaak
    from orders.models import Herroeping

    herroeping_id = context_ids.get("herroeping_id")
    if herroeping_id is None:
        return
    Herroeping.objects.filter(
        pk=herroeping_id, tenant_id=tenant_id, bakker_gemeld_op__isnull=True
    ).update(bakker_gemeld_op=timezone.now())
