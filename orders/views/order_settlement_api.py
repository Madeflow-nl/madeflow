"""Afrekenkeuze vanuit de bestellijst: één bestelling afrekenen en afronden via JSON.

De bulkactie "Voltooien" slaat een niet-betaalde bestelling over en geeft hem terug
in ``needs_settlement``; de lijst toont die rijen met een keuzelijst. Elke rij
post hierheen. Zie docs/features/afrekenkeuze-bij-afronden.md.
"""

from __future__ import annotations

import json
from typing import Any

from django.http import HttpRequest, JsonResponse
from django.urls import reverse
from django.utils.translation import gettext
from django.views import View

from core.mixins import BackofficeLoginRequiredMixin, RoleRequiredMixin
from core.models import TenantStaff
from orders.forms_settlement import CHOICE_LABELS, OrderSettlementForm
from orders.models import Order
from orders.services import order_settlement as settlement
from orders.services.order_status import InvalidTransitionError, OrderStatusService
from orders.views.helpers import _get_order_customer_label

REASON_PREFIX = "reason:"


def settlement_options(tenant: Any) -> list[dict[str, str]]:
    """De keuzes voor de keuzelijst per rij: betaalwijzen en dan elke reden."""
    options = [
        {"value": value, "label": str(label)}
        for value, label in CHOICE_LABELS
        if value != settlement.CHOICE_NO_REVENUE
    ]
    options += [
        {
            "value": f"{REASON_PREFIX}{reason.pk}",
            "label": gettext("Geen omzet: %(reden)s") % {"reden": reason.name},
        }
        for reason in settlement.reasons_for(tenant)
    ]
    return options


def settlement_row(order: Order) -> dict[str, Any]:
    """Wat de lijst nodig heeft om één bestelling af te rekenen."""
    return {
        "id": order.pk,
        "order_number": order.order_number or str(order.pk),
        # Zelfde naam als in de rij van de bestellijst (ook zonder factuurnaam).
        "customer": _get_order_customer_label(order),
        "total": f"{order.total:.2f}",
        "url": reverse("orders:detail", kwargs={"order_id": order.pk}) + "?afrekenen=1",
    }


def _form_data(choice: str) -> dict[str, str]:
    if choice.startswith(REASON_PREFIX):
        return {
            "settlement_choice": settlement.CHOICE_NO_REVENUE,
            "settlement_reason": choice[len(REASON_PREFIX) :],
        }
    return {"settlement_choice": choice}


class SettleOrderView(BackofficeLoginRequiredMixin, RoleRequiredMixin, View):
    """POST ``{"order_id": 1, "choice": "contant" | "pin" | "on_account" | "reason:<id>"}``."""

    required_role = TenantStaff.ROLE_EMPLOYEE

    def post(self, request: HttpRequest) -> JsonResponse:
        tenant = getattr(request, "tenant", None)
        if not tenant:
            return JsonResponse({"error": gettext("Geen bakkerij gevonden.")}, status=400)
        try:
            body: dict[str, Any] = json.loads(request.body)
            order_id = int(body.get("order_id") or 0)
        except (json.JSONDecodeError, ValueError, TypeError, AttributeError):
            return JsonResponse({"error": gettext("Ongeldige JSON.")}, status=400)

        order = Order.objects.for_tenant(tenant).filter(pk=order_id).first()
        if order is None:
            return JsonResponse({"error": gettext("Bestelling niet gevonden.")}, status=404)

        form = OrderSettlementForm(_form_data(str(body.get("choice") or "")), tenant=tenant)
        if not form.is_valid():
            return JsonResponse(
                {"error": gettext("Kies hoe deze bestelling is afgerekend.")}, status=400
            )
        actor = request.user if request.user.is_authenticated else None
        try:
            settlement.settle(
                order,
                form.cleaned_data["settlement_choice"],
                actor=actor,
                reason=form.cleaned_data.get("settlement_reason"),
            )
            OrderStatusService().transition(order, "completed", actor=actor, via="backoffice")
        except (settlement.SettlementError, InvalidTransitionError) as e:
            return JsonResponse({"error": str(e)}, status=400)
        return JsonResponse({"ok": True, "order_id": order.pk})
