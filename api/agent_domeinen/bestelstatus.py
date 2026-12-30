"""Domein bestelstatus van de brede agent-sleutel (ADR-0019, COMMIT_13).

``status_zetten`` is oranje-plus: altijd eerst een voorstel dat de mens bevestigt, via de bestaande
``OrderStatusService.transition`` (zelfde overgangen en sloten als de backoffice). De klant krijgt
standaard geen mail; alleen met ``klant_mailen`` en dan volgt ook een alarmmail aan de eigenaar.
Geen ``refunded``, ``failed`` of ``pending``: die raken geld. Annuleren van een betaalde bestelling
start geen terugbetaling; het voorstel zegt dat die met de hand moet. Geen "Zet terug": een
statusovergang heeft bijwerkingen (factuur, dagomzet) die niet zuiver terug te draaien zijn.
"""

from __future__ import annotations

from typing import Any

from rest_framework import serializers

from api.services import agent_actie, agent_alarm
from api.services.agent_actie import ActieFout, Handler, Kleur, Voorbereid
from core.constants import (
    ORDER_STATUS_CANCELLED,
    ORDER_STATUS_COMPLETED,
    ORDER_STATUS_PROCESSING,
    ORDER_STATUS_READY_PICKUP,
    ORDER_STATUS_READY_SHIPPING,
)
from core.models import Tenant
from orders.models import Order
from orders.services.order_status import InvalidTransitionError, OrderStatusService

TOEGESTAAN = {
    ORDER_STATUS_PROCESSING: "in behandeling",
    ORDER_STATUS_READY_PICKUP: "klaar om af te halen",
    ORDER_STATUS_READY_SHIPPING: "klaar voor verzending",
    ORDER_STATUS_COMPLETED: "voltooid",
    ORDER_STATUS_CANCELLED: "geannuleerd",
}


class StatusParams(serializers.Serializer):  # type: ignore[misc]
    bestelnummer = serializers.CharField(max_length=40)
    status = serializers.ChoiceField(choices=sorted(TOEGESTAAN))
    klant_mailen = serializers.BooleanField(required=False, default=False)
    reden = serializers.CharField(required=False, allow_blank=True, max_length=200, default="")


def bereid_status(tenant: Tenant, params: dict[str, Any]) -> Voorbereid:
    s = StatusParams(data=params)
    if not s.is_valid():
        raise ActieFout(f"Ongeldige invoer: {s.errors}", 400)
    data = s.validated_data
    order: Order | None = Order.objects.filter(
        tenant=tenant, order_number=data["bestelnummer"]
    ).first()
    if order is None:
        raise ActieFout("Bestelling niet gevonden.", 404)
    nieuw = data["status"]
    if order.status == nieuw:
        raise ActieFout("De bestelling heeft die status al.", 409)
    mailen = data["klant_mailen"]

    def uitvoer() -> None:
        try:
            OrderStatusService().transition(
                order, nieuw, actor=None, reason=data["reden"], via="agent", notify_customer=mailen
            )
        except InvalidTransitionError as exc:
            raise ActieFout(str(exc), 409) from exc
        if mailen:
            agent_alarm.alarm(tenant, "mail_klant", {"bestelling": order.order_number})

    zin = f"Bestelling {order.order_number}: {order.status} wordt {TOEGESTAAN[nieuw]}"
    zin += ", klant krijgt een mail" if mailen else ", zonder mail aan de klant"
    if nieuw == ORDER_STATUS_CANCELLED and order.is_paid:
        zin += "; let op: al betaald, terugbetalen moet met de hand"
    return Voorbereid(
        "orders.Order",
        str(order.pk),
        {"status": order.status},
        {"status": nieuw, "klant_mailen": mailen},
        uitvoer,
        zin,
    )


agent_actie.registreer("status_zetten", Handler("bestellingen", Kleur.ORANJE_PLUS, bereid_status))
