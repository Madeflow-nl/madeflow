"""Bulk status update API endpoint."""

from __future__ import annotations

import json
from typing import Any

from django.http import HttpRequest, JsonResponse
from django.utils.translation import gettext
from django.views import View

from core.mixins import BackofficeLoginRequiredMixin, RoleRequiredMixin
from core.models import TenantStaff
from orders.models import Order
from orders.services.ingepakt import markeer_ingepakt_reeks
from orders.services.order_settlement import needs_settlement
from orders.services.order_status import InvalidTransitionError, OrderStatusService
from orders.views.order_settlement_api import settlement_options, settlement_row

VALID_ACTIONS = ("klaar", "verzenden", "voltooien")


class BulkStatusView(BackofficeLoginRequiredMixin, RoleRequiredMixin, View):
    """Bulk update order statuses via JSON API.

    POST body::

        {"order_ids": [1, 2, 3], "action": "klaar"}
        {"order_ids": [4, 5], "action": "verzenden"}

    Actions:
        klaar: transition to ready_pickup (pickup/counter) or ready_shipping (delivery);
            een bestelling per post wordt als ingepakt gemeld (verzendkoppeling.md)
        verzenden: transition ready_shipping orders to completed
        voltooien: transition processing/ready_pickup/ready_shipping orders to completed
    """

    required_role = TenantStaff.ROLE_EMPLOYEE

    def post(self, request: HttpRequest) -> JsonResponse:
        tenant = getattr(request, "tenant", None)
        if not tenant:
            return JsonResponse({"error": gettext("Geen bakkerij gevonden.")}, status=400)

        try:
            body: dict[str, Any] = json.loads(request.body)
        except (json.JSONDecodeError, ValueError):
            return JsonResponse({"error": gettext("Ongeldige JSON.")}, status=400)

        action = body.get("action", "")
        if action not in VALID_ACTIONS:
            return JsonResponse(
                {
                    "error": gettext("Ongeldige actie: '%(actie)s'. Kies uit: %(acties)s.")
                    % {"actie": action, "acties": ", ".join(VALID_ACTIONS)}
                },
                status=400,
            )

        order_ids = body.get("order_ids", [])
        if not isinstance(order_ids, list) or not order_ids:
            return JsonResponse({"error": gettext("order_ids mag niet leeg zijn.")}, status=400)

        orders = list(
            Order.objects.for_tenant(tenant).filter(pk__in=order_ids).select_related("tenant")
        )

        post = [o for o in orders if action == "klaar" and o.shipping_method]
        gelukt, redenen = markeer_ingepakt_reeks(
            tenant=tenant,
            orders=post,
            actor=request.user if request.user.is_authenticated else None,
            request=request,
        )
        errors: list[dict[str, Any]] = [{"order_id": None, "error": r} for r in redenen]
        actor = request.user if request.user.is_authenticated else None
        outcome = _transition_orders([o for o in orders if o not in post], action, actor)
        updated = len(gelukt) + outcome["updated"]
        emails_sent = outcome["emails_sent"]
        errors += outcome["errors"]
        to_settle = outcome["to_settle"]

        return JsonResponse(
            {
                "updated": updated,
                "ingepakt": len(gelukt),
                "emails_sent": emails_sent,
                "errors": errors,
                "needs_settlement": to_settle,
                "settlement_options": settlement_options(tenant) if to_settle else [],
            }
        )


def _transition_orders(orders: list[Order], action: str, actor: Any) -> dict[str, Any]:
    """Zet elke bestelling door en houd bij wat lukte, wat niet, en wat eerst een keuze vraagt.

    Een niet-betaalde bestelling die afgerond zou worden is geen fout: hij komt in
    ``to_settle``, het lijstje dat de bestellijst direct toont
    (docs/features/afrekenkeuze-bij-afronden.md).
    """
    service = OrderStatusService()
    outcome: dict[str, Any] = {"updated": 0, "emails_sent": 0, "errors": [], "to_settle": []}
    for order in orders:
        target = _resolve_target_status(order, action)
        if target == "completed" and needs_settlement(order):
            outcome["to_settle"].append(settlement_row(order))
            continue
        if target is None:
            outcome["errors"].append(
                {"order_id": order.pk, "error": gettext("Actie niet van toepassing op deze order.")}
            )
            continue
        try:
            service.transition(order, target, actor=actor, via="backoffice")
        except InvalidTransitionError as exc:
            outcome["errors"].append({"order_id": order.pk, "error": str(exc)})
            continue
        outcome["updated"] += 1
        # OrderStatusService stuurt mail bij ready_pickup en ready_shipping, niet bij completed.
        if target in ("ready_pickup", "ready_shipping"):
            outcome["emails_sent"] += 1
    return outcome


def _resolve_target_status(order: Order, action: str) -> str | None:
    """Determine target status for an order given the bulk action.

    Returns None when the action does not apply to the order.
    """
    if action == "klaar":
        if order.is_digital:
            return None  # recepten gaan per mail; er is niets klaar te zetten
        if order.fulfilment_type in ("pickup", "counter"):
            return "ready_pickup"
        if order.fulfilment_type == "delivery":
            return "ready_shipping"
        return "ready_pickup"  # fallback

    if action == "verzenden":
        # Post: onderweg is niet afgerond; dat volgt uit de scan of uit Voltooien.
        if order.status != "ready_shipping" or order.shipping_method:
            return None
        return "completed"

    if action == "voltooien":
        if order.status not in ("processing", "ready_pickup", "ready_shipping"):
            return None
        return "completed"

    return None
