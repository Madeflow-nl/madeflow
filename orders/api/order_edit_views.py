"""DRF ViewSet voor klant-edit-acties op losse orders (COMMIT_15).

ViewSet houdt ruimte open voor `update_lines` (COMMIT_16) en
`update_location` (COMMIT_17) als extra `@action`-methodes.
"""

from __future__ import annotations

import logging
from typing import Any

from django.utils.translation import gettext
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.request import Request
from rest_framework.response import Response

from core.models import ActorType
from orders.api.order_edit_serializers import (
    LocationUpdateSerializer,
    OrderLineUpdateSerializer,
    PickupDateUpdateSerializer,
)
from orders.models import Order
from orders.permissions import IsOrderOwner
from orders.services.klant_deadline import ensure_klant_deadline
from orders.services.kleine_bestelling import normaliseer_klantregels
from orders.services.order_edit import (
    OrderEditNotAllowed,
    OrderEditService,
    update_pickup_date,
    update_pickup_location,
)
from orders.services.order_edit_revenue import revenue_follows_lines
from orders.services.prepaid_edit import (
    LOWER_REFUSED,
    ensure_prepaid_edit_allowed,
    is_online_prepaid,
)
from payments.helpers.payment_threshold import requires_online_payment
from payments.services_modification import create_modification_payment

logger = logging.getLogger(__name__)


def _enqueue_modified_mail(order: Any, action: str) -> None:
    """Stuur 'wijziging verwerkt'-mail (klant zelf gewijzigd, COMMIT_18).

    Idempotency-key bevat seconde-timestamp zodat dubbele save-calls binnen
    1s niet 2 mails opleveren, maar latere wijzigingen wel een nieuwe mail.

    Fail-soft: bij broker-connectie-fouten (Celery niet beschikbaar) wordt de
    fout gelogd maar de save blijft succesvol. Klant ziet 200, mail komt niet -
    beter dan een 500 bij een geslaagde DB-mutatie.
    """
    import time

    from notifications.email_queue import enqueue

    recipient = (order.customer.email if order.customer else "") or order.billing_email or ""
    if not recipient:
        return
    try:
        enqueue(
            tenant_id=order.tenant_id,
            mail_type="order_modified",
            recipient=recipient,
            context_ids={"order_id": order.id},
            idempotency_key=f"order-modified:{order.id}:{action}:{int(time.time())}",
        )
    except Exception:
        import logging

        logging.getLogger(__name__).warning(
            "order_modified_mail_enqueue_failed order_id=%s action=%s", order.id, action
        )


def _na_deadline(order: Order) -> Response | None:
    """De deur: na de wijzig-deadline (strengste van bakkerij en klant) een nette 409.

    Voor alle drie de acties, vóór er iets berekend of betaald wordt. De
    regels-service zelf toetst de klant-deadline niet: een Mollie-bijbetaling
    past de regels pas na betaling toe en mag dan niet alsnog weigeren.
    """
    try:
        ensure_klant_deadline(order)
    except OrderEditNotAllowed as exc:
        return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
    return None


class OrderEditViewSet(viewsets.GenericViewSet):  # type: ignore[misc]
    """Shop-API endpoints voor het wijzigen van een bestaande order."""

    permission_classes = [IsAuthenticated, IsOrderOwner]

    def get_queryset(self) -> Any:
        tenant = getattr(self.request, "tenant", None)
        if tenant is None:
            return Order.objects.none()
        return Order.objects.for_tenant(tenant).select_related("pickup_location")

    @action(detail=True, methods=["post"], url_path="pickup-date")  # type: ignore[untyped-decorator]
    def update_pickup_date(self, request: Request, pk: int | None = None) -> Response:
        order = self.get_object()
        if (geweigerd := _na_deadline(order)) is not None:
            return geweigerd
        tenant = request.tenant
        serializer = PickupDateUpdateSerializer(
            data=request.data, context={"order": order, "tenant": tenant}
        )
        serializer.is_valid(raise_exception=True)
        try:
            update_pickup_date(
                order=order,
                new_date=serializer.validated_data["pickup_date"],
                tenant=tenant,
                actor_user=request.user,
                actor_type=ActorType.CUSTOMER,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        order.refresh_from_db()
        # fulfilment_date: bezorg-orders krijgen hun nieuwe delivery_date terug
        # (pickup_date is daar None); de response-key blijft pickup_date voor
        # bestaande shop-JS.
        fulfilment_date = order.fulfilment_date
        return Response(
            {
                "status": "ok",
                "pickup_date": fulfilment_date.isoformat() if fulfilment_date else None,
            }
        )

    @action(detail=True, methods=["post"], url_path="lines")  # type: ignore[untyped-decorator]
    def update_lines(self, request: Request, pk: int | None = None) -> Response:
        """Vervang complete set order-regels.

        Routing:
        - on-account: direct via OrderEditService.update_order_lines_for_customer
        - mollie/bitcoin + diff < 0: weiger (klant moet annuleer-flow)
        - mollie/bitcoin + 0 < diff < min: direct, verschil contant bij ophalen
        - mollie + diff >= min: create_modification_payment
        - bitcoin + diff >= min: weiger (geen bijbetaling, contact met de bakker)
        """
        order = self.get_object()
        if (geweigerd := _na_deadline(order)) is not None:
            return geweigerd
        tenant = request.tenant
        serializer = OrderLineUpdateSerializer(
            data=request.data, context={"order": order, "tenant": tenant}
        )
        serializer.is_valid(raise_exception=True)
        # Verzendregels beheert de server: bezorgkosten blijven, de toeslag rekent opnieuw.
        new_lines = normaliseer_klantregels(
            order,
            [
                (int(line["product_id"]), int(line["quantity"]))
                for line in serializer.validated_data["lines"]
            ],
        )

        cash_due: str | None = None

        if is_online_prepaid(order):
            # Diff berekenen via dezelfde helper als Mollie-flow gebruikt
            from payments.services_modification import _calculate_diff

            diff = _calculate_diff(order, new_lines)
            if diff < 0:
                return Response(
                    {"detail": gettext(LOWER_REFUSED)}, status=status.HTTP_400_BAD_REQUEST
                )
            is_mollie = order.payment_method == "mollie"
            if not is_mollie:
                # Bitcoin kent geen bijbetaling: een groot verschil loopt via de bakker.
                try:
                    ensure_prepaid_edit_allowed(order, diff)
                except ValueError as exc:
                    return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            if is_mollie and diff > 0 and requires_online_payment(diff, tenant):
                # Mollie-pad: pending modification via COMMIT_13 service
                try:
                    _, redirect_url = create_modification_payment(
                        order, new_lines, actor_user=request.user
                    )
                except ValueError as exc:
                    return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
                except Exception:
                    # De oorzaak gaat met traceback naar de log (en Sentry); de klant
                    # krijgt alleen de nette zin, nooit de technische melding.
                    logger.exception("create_modification_payment_failed order_id=%s", order.id)
                    return Response(
                        {
                            "detail": gettext(
                                "Bijbetaling kan nu niet worden gestart. "
                                "Probeer het later opnieuw of neem contact op."
                            ),
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                return Response({"status": "pending", "redirect_url": redirect_url})

            if diff > 0:
                # Mollie-order, diff > 0 maar onder grens: direct doorvoeren,
                # klant betaalt verschil contant bij ophalen.
                cash_due = f"{diff:.2f}"

        # On-account OF Mollie met diff onder grens: direct
        try:
            with revenue_follows_lines(order):
                OrderEditService().update_order_lines_for_customer(
                    order=order,
                    new_lines=new_lines,
                    actor_user=request.user,
                    actor_type=ActorType.CUSTOMER,
                )
        except OrderEditNotAllowed as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        order.refresh_from_db()
        if serializer.validated_data.get("send_confirmation_mail", True):
            _enqueue_modified_mail(order, action="lines")
        response_data: dict[str, Any] = {
            "status": "ok",
            "order_total": str(order.total_incl_vat),
        }
        if cash_due is not None:
            response_data["cash_due"] = cash_due
        return Response(response_data)

    @action(detail=True, methods=["post"], url_path="location")  # type: ignore[untyped-decorator]
    def update_location(self, request: Request, pk: int | None = None) -> Response:
        """Wijzig pickup_location. Open-days + cap-check via serializer + service."""
        order = self.get_object()
        if (geweigerd := _na_deadline(order)) is not None:
            return geweigerd
        tenant = request.tenant
        serializer = LocationUpdateSerializer(
            data=request.data, context={"order": order, "tenant": tenant}
        )
        serializer.is_valid(raise_exception=True)
        new_location = serializer.validated_data["_location"]
        try:
            update_pickup_location(
                order=order,
                new_location=new_location,
                tenant=tenant,
                actor_user=request.user,
                actor_type=ActorType.CUSTOMER,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        order.refresh_from_db()
        if serializer.validated_data.get("send_confirmation_mail", True):
            _enqueue_modified_mail(order, action="location")
        return Response(
            {
                "status": "ok",
                "pickup_location_id": order.pickup_location_id,
                "pickup_location_name": (
                    order.pickup_location.name if order.pickup_location else None
                ),
            }
        )
