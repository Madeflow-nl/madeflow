"""Alarmmail van de agent-ingang (ADR-0019, besluit 7: alleen mail, vaste onderwerpregel).

Gaat naar ``AgentInstelling.anker_ontvanger``; is die leeg, dan naar alle actieve eigenaren,
zodat een alarm nooit in het niets verdwijnt. Elk alarm is ook een regel in het logboek. De mail
bevat alleen de soort en korte, vaste details; nooit klanttekst, geheimen of mailadressen.
"""

from __future__ import annotations

from typing import Any

from django.utils import timezone

from api.models import AgentLogboek, anker_ontvanger
from api.services import agent_logboek
from core.models import Tenant, TenantStaff

ONDERWERP_PREFIX = "[MadeFlow-alarm]"

SOORTEN = {
    "keten_breuk": "Het logboek van de AI-assistenten is beschadigd",
    "rode_lijst": "Een AI-assistent probeerde iets van de rode lijst",
    "nieuw_ip": "Sleutel ontgrendeld vanaf een nieuw adres",
    "ontgrendel_mislukt": "Te veel foute ontgrendelcodes; de sleutel staat op pauze",
    "veel_wijzigingen": "Een AI-assistent deed meer dan 30 wijzigingen in een uur",
    "mail_klant": "Een AI-assistent heeft een klant gemaild",
}


def ontvangers(tenant: Tenant) -> list[str]:
    ingesteld = anker_ontvanger(tenant.pk)
    if ingesteld:
        return [ingesteld]
    return [
        staff.user.email
        for staff in TenantStaff.objects.for_tenant(tenant)
        .filter(is_active=True, role=TenantStaff.ROLE_OWNER, user__is_active=True)
        .select_related("user")
        if staff.user.email
    ]


def alarm(
    tenant: Tenant,
    soort: str,
    details: dict[str, Any] | None = None,
    *,
    sleutel_id: int | None = None,
    sleutel_label: str = "",
) -> None:
    """Schrijf een logboekregel en mail het alarm."""
    # audit: geen gebruikersactie - systeemmelding; de logboekregel hieronder is het spoor
    if soort not in SOORTEN:
        raise ValueError(f"Onbekende alarmsoort: {soort}")
    details = details or {}
    agent_logboek.schrijf(
        tenant,
        agent_logboek.Regel(
            tool="alarm",
            domein="beveiliging",
            uitkomst=AgentLogboek.Uitkomst.INFO,
            sleutel_id=sleutel_id,
            sleutel_label=sleutel_label,
            na={"soort": soort, **details},
        ),
    )
    _mail(tenant, soort, details, sleutel_label)


def _mail(tenant: Tenant, soort: str, details: dict[str, Any], sleutel_label: str) -> None:
    from branding.models import BrandKit
    from notifications.context import _build_brand_context
    from notifications.services import send_email

    titel = SOORTEN[soort]
    onderwerp = f"{ONDERWERP_PREFIX} {titel} ({tenant.name})"
    context = _build_brand_context(tenant, BrandKit.load(tenant))
    context.update(
        {
            "subject": onderwerp,
            "preheader": titel,
            "titel": titel,
            "soort": soort,
            "details": sorted((str(k), str(v)) for k, v in details.items()),
            "sleutel_label": sleutel_label,
            "wanneer": timezone.localtime(),
        }
    )
    for adres in ontvangers(tenant):
        send_email(
            template_name="emails/agent_alarm.html",
            context=context,
            recipient_email=adres,
            subject=onderwerp,
            tenant=tenant,
            email_type="agent_alarm",
        )
