"""Afrekenkeuze in de backoffice: de HTTP-kant van ``orders/services/order_settlement.py``."""

from __future__ import annotations

from typing import Any

from django.contrib import messages
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext as _

from core.constants import (
    ORDER_STATUS_COMPLETED,
    PAY_AT_PICKUP_METHOD,
    UNSETTLED_PAYMENT_METHODS,
)
from orders.forms_settlement import CHOICE_LABELS, OrderSettlementForm
from orders.models import Order
from orders.services import order_settlement as settlement

# Opent het venster met de afrekenkeuze op de orderdetail.
OPEN_PARAM = "afrekenen"


def settlement_context(request: HttpRequest, order: Order) -> dict[str, Any]:
    """Wat de orderdetail nodig heeft om de afrekenkeuze te tonen."""
    # Alleen een niet-betaalde bestelling (of "afrekenen bij afhalen") kan een keuze
    # nodig hebben of een reden dragen; voor alle andere kost dit geen enkele query.
    unsettled = order.payment_method in (*UNSETTLED_PAYMENT_METHODS, PAY_AT_PICKUP_METHOD)
    needed = unsettled and settlement.needs_settlement(order)
    return {
        "settlement_needed": needed,
        "settlement_open": needed and OPEN_PARAM in request.GET,
        "settlement_choices": CHOICE_LABELS,
        "settlement_no_revenue": settlement.CHOICE_NO_REVENUE,
        "settlement_reasons": list(settlement.reasons_for(order.tenant)) if needed else [],
        # Ook een bestelling op rekening kan "geen omzet" zijn (gift aan een vaste klant).
        "no_revenue": (
            getattr(order, "no_revenue", None)
            if unsettled or order.payment_method == "on_account"
            else None
        ),
    }


def _back_to_choice(order: Order) -> HttpResponse:
    return redirect(f"{reverse('orders:detail', kwargs={'order_id': order.pk})}?{OPEN_PARAM}=1")


def settle_before_completion(request: HttpRequest, order: Order) -> HttpResponse | None:
    """Leg de afrekenkeuze uit de POST vast, vlak vóór het afronden.

    Geeft ``None`` als de bestelling daarna afgerond mag worden. Zonder keuze, of
    met een ongeldige, gaat de medewerker terug naar de bestelling met het venster
    open; er wordt dan niets afgerond.
    """
    if not settlement.needs_settlement(order):
        return None
    if "settlement_choice" not in request.POST:
        return _back_to_choice(order)
    form = OrderSettlementForm(request.POST, tenant=order.tenant)
    if not form.is_valid():
        messages.error(request, _("Kies hoe deze bestelling is afgerekend."))
        return _back_to_choice(order)
    data = form.cleaned_data
    try:
        settlement.settle(
            order,
            data["settlement_choice"],
            actor=request.user if request.user.is_authenticated else None,
            reason=data.get("settlement_reason"),
            note=data.get("settlement_note", ""),
        )
    except settlement.SettlementError as e:
        messages.error(request, str(e))
        return _back_to_choice(order)
    return None


def settle_completed_order(request: HttpRequest, order: Order) -> HttpResponse | None:
    """Afrekenkeuze achteraf, op een bestelling die al afgerond is.

    Oude bestellingen zijn afgerond voordat de keuze verplicht werd; de lijst
    "zonder boeking" stuurt de eigenaar hierheen. Geeft ``None`` als er voor deze
    bestelling niets te kiezen valt.
    """
    if order.status != ORDER_STATUS_COMPLETED or not settlement.needs_settlement(order):
        return None
    terug = settle_before_completion(request, order)
    if terug is not None:
        return terug
    messages.success(request, _("De afrekening is vastgelegd."))
    return redirect("orders:detail", order_id=order.pk)


def settlement_gate(request: HttpRequest, order: Order, new_status: str) -> HttpResponse | None:
    """De afrekenkeuze rond het afronden; ``None`` als de statuswijziging door mag."""
    if new_status != ORDER_STATUS_COMPLETED:
        return None
    if order.status == ORDER_STATUS_COMPLETED:
        return settle_completed_order(request, order)
    return settle_before_completion(request, order)
