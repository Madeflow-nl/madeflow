"""Backoffice-acties rond de betaalwijze van een vaste bestelling.

Een mixin die in ``OrderScheduleViewSet`` wordt gemengd, in de stijl van de
bestaande ``template-location``- en ``frequency``-acties. Alleen HTTP: input via
een Serializer, de beslissingen leven in ``recurring_orders/services/``.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from typing import Any

from django.db import IntegrityError
from django.utils.translation import gettext, gettext_lazy
from rest_framework import status
from rest_framework.decorators import action
from rest_framework.request import Request
from rest_framework.response import Response

from core.logging import get_logger
from payments.models import DirectDebitMandate
from recurring_orders.serializers_mandate import TemplatePaymentMethodSerializer
from recurring_orders.services.create import ScheduleValidationError
from recurring_orders.services.mandate import REASON_MANDATE_EXISTS
from recurring_orders.services.mandate_switch import (
    RESEND_NOT_PENDING,
    RESEND_SENT,
    RESEND_THROTTLED,
    resend_mandate_invite,
    set_schedule_payment_method,
)

logger = get_logger(__name__)

RESEND_MESSAGES = {
    RESEND_SENT: gettext_lazy("De bevestigmail is opnieuw verstuurd."),
    RESEND_THROTTLED: gettext_lazy(
        "Er is net een mail verstuurd. Probeer het over een uur nog eens."
    ),
    RESEND_NOT_PENDING: gettext_lazy("Deze machtiging wacht niet meer op bevestiging."),
}


class MandateActionsMixin:
    """Betaalwijze wisselen en de bevestigmail opnieuw sturen."""

    @action(detail=True, methods=["post"], url_path="template-payment-method")  # type: ignore[untyped-decorator]
    def update_payment_method(self, request: Request, pk: int | None = None) -> Response:
        """Wissel de betaalwijze van deze herhaling.

        Naar automatische incasso zonder geldige machtiging start een aanvraag;
        de klant krijgt dan de bevestigmail. Weg van incasso laat het mandaat
        staan, maar het wordt niet meer gebruikt.
        """
        schedule = self.get_object()  # type: ignore[attr-defined]
        serializer = TemplatePaymentMethodSerializer(
            data=request.data, context={"request": request, "schedule": schedule}
        )
        serializer.is_valid(raise_exception=True)

        try:
            mandate = set_schedule_payment_method(
                schedule,
                serializer.validated_data["payment_method"],
                actor=request.user,
            )
        except ScheduleValidationError as exc:
            return Response(
                {"payment_method": [gettext(str(exc))]}, status=status.HTTP_400_BAD_REQUEST
            )
        except IntegrityError:
            # Race tussen twee gelijktijdige verzoeken: de partial unique weigert
            # de tweede machtiging. Een nette 400 in plaats van een 500.
            logger.warning("mandate_switch_integrity", extra={"schedule_id": schedule.pk})
            return Response(
                {"payment_method": [gettext(REASON_MANDATE_EXISTS)]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            {
                "payment_method": serializer.validated_data["payment_method"],
                "mandate_requested": mandate is not None,
            }
        )

    @action(detail=True, methods=["post"], url_path="mandate-invite")  # type: ignore[untyped-decorator]
    def resend_invite(self, request: Request, pk: int | None = None) -> Response:
        """Stuur de bevestigmail opnieuw; de vorige link vervalt daarmee."""
        schedule = self.get_object()  # type: ignore[attr-defined]
        mandate = (
            DirectDebitMandate.objects.for_tenant(schedule.tenant)
            .filter(schedule=schedule, status=DirectDebitMandate.STATUS_PENDING)
            .select_related("customer", "tenant")
            .first()
        )
        if mandate is None:
            return Response(
                {"non_field_errors": [RESEND_MESSAGES[RESEND_NOT_PENDING]]},
                status=status.HTTP_400_BAD_REQUEST,
            )

        uitkomst = resend_mandate_invite(mandate, actor=request.user)
        payload: dict[str, Any] = {
            "result": uitkomst,
            "message": RESEND_MESSAGES.get(uitkomst, ""),
        }
        if uitkomst != RESEND_SENT:
            return Response(payload, status=status.HTTP_400_BAD_REQUEST)
        return Response(payload)
