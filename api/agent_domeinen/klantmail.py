"""Domein klantmail van de brede agent-sleutel (ADR-0019, COMMIT_14, besluit 11).

``klant_mailen`` is oranje-plus: altijd eerst een voorstel met het volledige onderwerp en de
volledige tekst; de mens bevestigt. Precies één ontvanger: de klant van een bestelling van deze
bakkerij. De AI-assistent typt nooit zelf een adres, zodat er niets naar buiten kan lekken. Het
adres komt niet in het logboek. Hooguit 10 mails per dag per sleutel. Na verzenden volgt het
alarm ``mail_klant``. De mail sluit af met ``AgentInstelling.mail_groet``.
"""

from __future__ import annotations

from typing import Any

from django.utils import timezone
from rest_framework import serializers

from api.models import AgentInstelling, AgentLogboek
from api.services import agent_actie, agent_alarm
from api.services.agent_actie import ActieFout, Handler, Kleur, Voorbereid
from core.models import Tenant
from orders.models import Order

PER_DAG = 10


class KlantmailParams(serializers.Serializer):  # type: ignore[misc]
    bestelnummer = serializers.CharField(max_length=40)
    onderwerp = serializers.CharField(max_length=120)
    tekst = serializers.CharField(max_length=4000)


def groet(tenant: Tenant) -> str:
    eigen = (
        AgentInstelling.objects.filter(tenant=tenant).values_list("mail_groet", flat=True).first()
    )
    return eigen or f"Groet,\n{tenant.name}"


def _verzonden_vandaag(tenant: Tenant) -> int:
    begin = timezone.localtime().replace(hour=0, minute=0, second=0, microsecond=0)
    return AgentLogboek.objects.filter(
        tenant=tenant, tool="klant_mailen", uitkomst=AgentLogboek.Uitkomst.GELUKT, tijd__gte=begin
    ).count()


def _verstuur(tenant: Tenant, order: Order, onderwerp: str, tekst: str) -> None:
    from branding.models import BrandKit
    from notifications.context import _build_brand_context
    from notifications.services import send_email

    context = _build_brand_context(tenant, BrandKit.load(tenant))
    context.update(
        {
            "subject": onderwerp,
            "preheader": tekst[:90],
            "alineas": [a.strip() for a in tekst.split("\n\n") if a.strip()],
            "groet": groet(tenant).splitlines(),
        }
    )
    verstuurd = send_email(
        template_name="emails/agent_klantmail.html",
        context=context,
        recipient_email=order.customer.email,
        subject=onderwerp,
        tenant=tenant,
        order=order,
        email_type="agent_klantmail",
    )
    if not verstuurd:
        raise ActieFout("De mail kon niet worden verstuurd.", 502)


def bereid(tenant: Tenant, params: dict[str, Any]) -> Voorbereid:
    s = KlantmailParams(data=params)
    if not s.is_valid():
        raise ActieFout(f"Ongeldige invoer: {s.errors}", 400)
    data = s.validated_data
    order: Order | None = (
        Order.objects.filter(tenant=tenant, order_number=data["bestelnummer"])
        .select_related("customer")
        .first()
    )
    if order is None:
        raise ActieFout("Bestelling niet gevonden.", 404)
    if not order.customer or not order.customer.email:
        raise ActieFout("Deze klant heeft geen mailadres.", 409)
    if _verzonden_vandaag(tenant) >= PER_DAG:
        raise ActieFout(f"Vandaag zijn al {PER_DAG} mails via een AI-assistent verstuurd.", 429)

    def uitvoer() -> None:
        _verstuur(tenant, order, data["onderwerp"], data["tekst"])
        agent_alarm.alarm(tenant, "mail_klant", {"bestelling": order.order_number})

    return Voorbereid(
        "orders.Order",
        str(order.pk),
        {},
        {"onderwerp": data["onderwerp"], "tekst": data["tekst"], "klant": order.customer_id},
        uitvoer,
        f"Mail aan de klant van {order.order_number}: {data['onderwerp']}",
    )


agent_actie.registreer("klant_mailen", Handler("klantmail", Kleur.ORANJE_PLUS, bereid))
