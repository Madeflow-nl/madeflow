"""Serializer-laag voor de betaalwijze van een vaste bestelling.

Eigen module naast ``recurring_orders/serializers.py``: de incasso-regels horen
bij elkaar en dat bestand draagt al de hele schedule-CRUD.

De buitendeur (hier) en de service (``services/mandate.py``) weigeren allebei,
met exact dezelfde tekst: hier een nette 400, daar het fail-closed vangnet voor
aanroepen die de serializer overslaan (ADR-0002 regel 2).

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from typing import Any

from django.db import IntegrityError
from django.utils.translation import gettext, gettext_noop
from rest_framework import serializers

from recurring_orders.models import OrderSchedule
from recurring_orders.models.template import PAYMENT_METHOD_CHOICES
from recurring_orders.permissions import is_medewerker
from recurring_orders.serializers import OrderScheduleSerializer
from recurring_orders.services.access import REASON_PAYMENT_STAFF_ONLY
from recurring_orders.services.betaalwijze_afspraak import BAKKER_KEUZES
from recurring_orders.services.create import ScheduleValidationError
from recurring_orders.services.mandate import (
    PAYMENT_METHOD_DIRECT_DEBIT,
    REASON_MANDATE_EXISTS,
    direct_debit_refusal_reason,
    request_mandate,
)

#: Een klant mag zichzelf machtigen, maar alleen voor zijn eigen vaste
#: bestelling. De beveiliging zit in de flow zelf: er ontstaat pas een
#: machtiging als de eerste bestelling via iDEAL betaald is.
REASON_OWN_ONLY = gettext_noop(
    "Je kunt automatische incasso alleen voor je eigen vaste bestelling aanzetten."
)

#: Een lopende herhaling omzetten naar incasso blijft bij de bakkerij: daar
#: hangt al brood aan, en de klant heeft er zijn eigen aanmaakpad voor.
REASON_STAFF_ONLY = gettext_noop("Automatische incasso wordt door de bakkerij ingesteld.")


class OrderScheduleWithPaymentMethodSerializer(OrderScheduleSerializer):
    """Schedule-CRUD plus de betaalwijze van de herhaling.

    ``payment_method`` is optioneel; zonder waarde volgt de herhaling de
    betaalwijze van de bron-order, precies zoals voorheen. Met de waarde
    ``direct_debit`` loopt het aanmaken via ``request_mandate``: de herhaling
    ontstaat inactief en wacht op de bevestiging van de klant.
    """

    payment_method = serializers.ChoiceField(
        choices=PAYMENT_METHOD_CHOICES,
        required=False,
        write_only=True,
        error_messages={"invalid_choice": "Onbekende betaalwijze."},
    )

    class Meta(OrderScheduleSerializer.Meta):
        fields = [*OrderScheduleSerializer.Meta.fields, "payment_method"]

    def _is_staff(self) -> bool:
        request = self.context.get("request")
        return request is not None and is_medewerker(request)

    def _is_own_customer(self, customer: Any) -> bool:
        """Hoort dit klant-record bij de ingelogde gebruiker zelf?

        Waarheids-contract: ``True`` alleen als er een CustomerAccount aan deze
        request hangt en dat account precies deze customer is. Geen account, een
        andere klant of geen request: ``False``. Zo kan een klant wel zichzelf
        machtigen, maar nooit een ander.
        """
        from accounts.utils import get_customer_account

        request = self.context.get("request")
        if request is None or customer is None:
            return False
        account = get_customer_account(request)
        return account is not None and account.customer_id == customer.id

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        attrs = super().validate(attrs)
        if attrs.get("payment_method") != PAYMENT_METHOD_DIRECT_DEBIT:
            return attrs

        request = self.context.get("request")
        tenant = getattr(request, "tenant", None) if request is not None else None
        customer = attrs.get("customer")
        if tenant is None or customer is None:
            raise serializers.ValidationError(
                {"payment_method": "Geen geldige context voor automatische incasso."}
            )
        if not self._is_staff() and not self._is_own_customer(customer):
            raise serializers.ValidationError({"payment_method": gettext(REASON_OWN_ONLY)})

        reason = direct_debit_refusal_reason(tenant, customer)
        if reason is not None:
            raise serializers.ValidationError({"payment_method": gettext(reason)})
        # Buitendeur naast request_mandate: op een bestelling van nul (ook bezorgen) kan
        # geen eerste betaling, dus geen machtiging die daarna stil vervalt.
        from payments.services_direct_debit import open_mandate_for
        from recurring_orders.services.self_start import (
            REASON_NUL_GEEN_INCASSO,
            bestelling_kost_niets,
        )

        if open_mandate_for(customer) is None and bestelling_kost_niets(
            attrs.get("template_order")
        ):
            raise serializers.ValidationError({"payment_method": gettext(REASON_NUL_GEEN_INCASSO)})
        return attrs

    def create(self, validated_data: dict[str, Any]) -> OrderSchedule:
        payment_method = validated_data.pop("payment_method", None)
        request = self.context["request"]

        if payment_method != PAYMENT_METHOD_DIRECT_DEBIT:
            schedule = super().create(validated_data)
            self._apply_payment_method(schedule, payment_method, door_bakker=self._is_staff())
            return schedule

        try:
            schedule, _mandate = request_mandate(
                tenant=request.tenant,
                customer=validated_data["customer"],
                template_order=validated_data["template_order"],
                frequency=validated_data["frequency"],
                weekday_mask=validated_data.get("weekday_mask", []),
                interval_days=validated_data.get("interval_days"),
                start_date=validated_data["start_date"],
                actor=request.user,
                created_by_tenant=self._is_staff(),
                language=self._start_language(),
            )
        except ScheduleValidationError as exc:
            raise serializers.ValidationError({"non_field_errors": [gettext(str(exc))]}) from exc
        except IntegrityError as exc:
            # Race op de partial unique; nette 400 in plaats van een 500.
            raise serializers.ValidationError(
                {"non_field_errors": [gettext(REASON_MANDATE_EXISTS)]}
            ) from exc
        return schedule

    @staticmethod
    def _apply_payment_method(
        schedule: OrderSchedule, payment_method: str | None, *, door_bakker: bool
    ) -> None:
        """Zet een expliciet gekozen betaalwijze op de template van de herhaling.

        Zonder keuze blijft de betaalwijze staan die ``create_schedule`` koos. De keuze
        gaat door ``betaalwijze_voor_afspraak``: een klant komt altijd op rekening, de
        bakker nooit op een betaalwijze waarbij de order blijft hangen (19 nov 2026).
        ``direct_debit`` komt hier nooit binnen; die loopt via ``request_mandate``.
        """
        from recurring_orders.services.betaalwijze_afspraak import betaalwijze_voor_afspraak

        if not payment_method or schedule.template is None:
            return
        payment_method = betaalwijze_voor_afspraak(
            payment_method, door_bakker=door_bakker, tenant=schedule.tenant
        )
        if schedule.template.payment_method == payment_method:
            return
        schedule.template.payment_method = payment_method
        schedule.template.save(update_fields=["payment_method"])
        from recurring_orders.services.create import kenmerk_na_betaalwijze

        kenmerk_na_betaalwijze(schedule)


class TemplatePaymentMethodSerializer(serializers.Serializer):  # type: ignore[misc]
    """Input voor ``OrderScheduleViewSet.update_payment_method``.

    De weigeringen staan hier én in de service (ADR-0002 regel 2). Alleen de
    bakker mag incasso instellen; een klant-account krijgt dezelfde 400 als bij
    het aanmaken.
    """

    payment_method = serializers.ChoiceField(
        choices=BAKKER_KEUZES,
        error_messages={"invalid_choice": "Onbekende betaalwijze."},
    )

    def validate_payment_method(self, value: str) -> str:
        request = self.context.get("request")
        schedule = self.context.get("schedule")
        if request is None or schedule is None:
            raise serializers.ValidationError("Geen geldige context voor automatische incasso.")

        tenant = getattr(request, "tenant", None)
        if tenant is None or schedule.tenant_id != tenant.pk or not _request_is_staff(request):
            staff_reason = (
                REASON_STAFF_ONLY
                if value == PAYMENT_METHOD_DIRECT_DEBIT
                else REASON_PAYMENT_STAFF_ONLY
            )
            raise serializers.ValidationError(gettext(staff_reason))
        if value != PAYMENT_METHOD_DIRECT_DEBIT:
            return value

        reason = direct_debit_refusal_reason(tenant, schedule.customer)
        if reason is not None:
            raise serializers.ValidationError(gettext(reason))
        # Buitendeur naast start_mandate_for_schedule: een afspraak die de klant niets
        # kost, kan geen eerste betaling krijgen en dus geen machtiging.
        from accounts.utils import account_for_customer
        from recurring_orders.services.self_start import (
            REASON_NIETS_TE_BETALEN,
            nulpad_voor_afspraak,
        )

        if nulpad_voor_afspraak(account_for_customer(schedule.customer), schedule):
            raise serializers.ValidationError(gettext(REASON_NIETS_TE_BETALEN))
        from payments.services_direct_debit import open_mandate_for
        from recurring_orders.services.self_start import (
            REASON_NUL_GEEN_INCASSO,
            afspraak_kost_niets,
        )

        if open_mandate_for(schedule.customer) is None and afspraak_kost_niets(schedule):
            raise serializers.ValidationError(gettext(REASON_NUL_GEEN_INCASSO))
        return value


def _request_is_staff(request: Any) -> bool:
    """Mag deze gebruiker als medewerker van deze bakkerij handelen?"""
    return is_medewerker(request)
